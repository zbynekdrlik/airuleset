"""gates.pushscope -- ONE resolver for "what lines does this push introduce to
the destination?" (#1020).

Before this module, block-test-skips.sh, pre-push-test-check.sh and
block-sensitive-staging.sh each resolved the diff BASE in their own dialect. The
#847/#909/#951/#1003 lessons are all patches to those divergent copies. This
module holds the ONE BASE_REF resolver (the PR-target case-block + the #909
fallbacks) that block-test-skips and pre-push-test-check share, plus the two
push-shape helpers and the changed-files diff that were byte-identical between
them.

The ONE deliberate divergence stays a PARAMETER, not a fork: block-test-skips
(per-added-line semantics) applies an ``origin/<branch>`` RANGE override and
captures the pre-override DEST_REF for merge-in exclusion; pre-push-test-check
(PR-scoped gates) must NOT narrow the range that way (#909 F1). So
``resolve(apply_branch_override=...)`` returns BOTH the range base and the
destination ref; each caller passes the flag its doctrine requires. All git
calls run in the process cwd (the hook's inherited session cwd), exactly as the
bash originals did.
"""
import re
import subprocess
import tempfile
import threading

from gates.shellcmd import strip_quoted

# A real ``git push`` command (block-test-skips' precise shape): git, optional
# flags, then ``push`` at a word boundary. Applied to the QUOTE-STRIPPED command
# so "git push" inside a quoted message/echo/path does not trigger.
_PUSH_RE = re.compile(r"git(\s+-[Cc]\s+\S+|\s+-(?![Cc]\s)\S+)*\s+push(\s|$)")  # #1312
# The looser shape pre-push-test-check historically used (raw, no quote-strip).
_PUSH_LOOSE_RE = re.compile(r"git\s+push")
# #503 -- a durability BACKUP push to refs/autopilot-wip/* triggers no CI, so
# the CI-protecting gates must skip it. Anchored on the DESTINATION refspec.
_WIP_BACKUP_RE = re.compile(
    r":refs/autopilot-wip/|(?:--delete|\s-d)\s+refs/autopilot-wip/")


def is_push_command(cmd, *, quote_strip=True):
    """True iff ``cmd`` is a real ``git push`` command. With ``quote_strip``
    (block-test-skips' shape) the check runs on the quote-stripped command with
    the precise ``git [flags] push`` pattern; without it (pre-push-test-check's
    historical shape) a raw ``git\\s+push`` substring match."""
    if quote_strip:
        return bool(_PUSH_RE.search(strip_quoted(cmd or "")))
    return bool(_PUSH_LOOSE_RE.search(cmd or ""))


def is_wip_backup_push(cmd):
    """True iff ``cmd`` pushes (or deletes) a refs/autopilot-wip/* backup ref."""
    return bool(_WIP_BACKUP_RE.search(cmd or ""))


# What a person set for reading in their own git config does not change what a guard reads. A commit without a parent
# is the edge of a shallow clone: it brings nothing, although git would list the whole repository for it.
_GIT = ["git", "--literal-pathspecs", "-c", "core.quotePath=false", "-c", "diff.relative=false",
        "-c", "log.showRoot=false", "-c", "log.showSignature=false"]
_PATCH = ["-p", "-U0", "--no-renames", "--no-color", "--no-ext-diff", "--no-textconv", "--src-prefix=a/", "--dst-prefix=b/"]
READ_S = 15                              # for one reading of everything a push brings; the guards have 20 s


class NoAnswer(RuntimeError):
    """git did not say what the push brings. That is no all-clear: the guard refuses and says so."""


def git(args, cwd=None):
    """A short question to git; None when it did not answer in 10 s. A byte that is no UTF-8 (#1139) is replaced:
    the guards look for ASCII patterns only."""
    try:
        return subprocess.run(_GIT + args, cwd=cwd, capture_output=True, text=True, errors="replace", timeout=10)
    except (OSError, subprocess.SubprocessError):
        return None


_git = git


def _raw(args, cwd=None, feed=""):
    """The lines of git's answer one by one, as bytes, so a push of any size is read without holding it. ``NoAnswer``
    unless git ends well and in time; ``feed`` is its stdin."""
    with tempfile.TemporaryFile() as stdin, tempfile.TemporaryFile() as said:
        stdin.write(feed.encode("utf-8", "surrogateescape"))
        stdin.seek(0)
        try:
            p = subprocess.Popen(_GIT + args, cwd=cwd, stdin=stdin, stdout=subprocess.PIPE, stderr=said)
        except OSError as exc:
            raise NoAnswer("git %s: %s" % (args[0], exc)) from exc
        late = threading.Event()
        timer = threading.Timer(READ_S, lambda: (late.set(), p.kill()))
        timer.start()
        try:
            for raw in p.stdout:
                yield raw[:-1] if raw.endswith(b"\n") else raw
            rc = p.wait()
        finally:                             # also when the reader has seen enough
            timer.cancel()
            p.kill()
            p.stdout.close()
            p.wait()
        if rc:
            said.seek(0)
            why = said.read().decode("utf-8", "replace").strip().splitlines()[-1:]
            raise NoAnswer("git %s: %s" % (args[0], "no answer in %d s" % READ_S if late.is_set() else (why or ["exit code %d" % rc])[0]))


def read(args, cwd=None, feed=""):
    """``_raw`` as text. Only a line feed ends a line, as in git itself."""
    for raw in _raw(args, cwd, feed):
        yield raw.decode("utf-8", "replace")


def refuse(guard, exc, way_out):
    """What a guard says when git left it without an answer."""
    return ("%s: git did not say what this push brings (%s), so nobody checked it. Run the push again. Twice in a row: "
            "report it to airuleset with the command; until then %s lets it through.\n" % (guard, exc, way_out))


def is_inside_work_tree(cwd=None):
    r = _git(["rev-parse", "--is-inside-work-tree"], cwd=cwd)
    return bool(r) and r.returncode == 0


def _ref_exists(ref, cwd=None):
    r = _git(["rev-parse", "-q", "--verify", ref], cwd=cwd)
    return bool(r) and r.returncode == 0


def default_branch(cwd=None):
    """The remote default branch (``git symbolic-ref refs/remotes/origin/HEAD``
    stripped of its prefix), or "main" when unresolved -- matching the bash
    ``... | sed ... || echo main`` under ``pipefail``."""
    r = _git(["symbolic-ref", "refs/remotes/origin/HEAD"], cwd=cwd)
    if r and r.returncode == 0:
        val = (r.stdout or "").strip()
        if val.startswith("refs/remotes/origin/"):
            val = val[len("refs/remotes/origin/"):]
        if val:
            return val
    return "main"


def current_branch(cwd=None):
    r = _git(["rev-parse", "--abbrev-ref", "HEAD"], cwd=cwd)
    if r and r.returncode == 0 and (r.stdout or "").strip():
        return r.stdout.strip()
    return "HEAD"


def resolve(cwd=None, *, apply_branch_override=False, cur=None):  # #1312: cur = pushed branch
    """Resolve the diff refs for a push, returning
    ``(base_ref, dest_ref, cur_branch, default_branch)``.

    ``base_ref`` -- the RANGE base for ``base_ref...HEAD`` diffs. ``dest_ref`` --
    the DESTINATION integration branch (the PR target), captured BEFORE the
    per-branch override so a line already on the destination (rode in via
    ``git merge origin/develop``) can be excluded. When ``apply_branch_override``
    (block-test-skips only), ``base_ref`` is narrowed to ``origin/<branch>`` for
    a re-push when that ref exists; ``dest_ref`` is never narrowed. A two-branch
    ``dev`` (no ``origin/develop``) resolves to ``origin/<default>``, its PR
    target (#1162). The whole case-block + #909 fallbacks are the SHARED logic
    the two push hooks used to keep byte-identical."""
    default = default_branch(cwd)
    cur = cur or current_branch(cwd)
    base_ref = "origin/%s" % default
    case_resolved = False

    if cur in ("HEAD", default, "staging"):
        pass
    elif cur == "dev" and not _ref_exists("origin/develop", cwd):
        # #1162 -- never the tracking origin/dev (it hid a pushed RED commit).
        case_resolved = _ref_exists(base_ref, cwd)
    elif cur == "develop":
        if _ref_exists("origin/staging", cwd):
            base_ref = "origin/staging"
            case_resolved = True
    else:
        for cand in ("develop", "dev"):
            if cand != cur:
                if _ref_exists("upstream/%s" % cand, cwd) and _ref_exists("origin/%s" % cand, cwd):
                    base_ref = "upstream/%s" % cand
                    case_resolved = True
                    break
                if _ref_exists("origin/%s" % cand, cwd):
                    base_ref = "origin/%s" % cand
                    case_resolved = True
                    break

    # #909 -- fallbacks ONLY when the case block found nothing.
    if not case_resolved:
        tr = _git(["rev-parse", "--abbrev-ref", "--symbolic-full-name", ("" if cur == "HEAD" else cur) + "@{upstream}"], cwd=cwd)
        tracking = (tr.stdout or "").strip() if (tr and tr.returncode == 0) else ""
        if tracking and _ref_exists(tracking, cwd):
            base_ref = tracking
        else:
            for local in ("develop", "dev"):
                if local != cur and _ref_exists(local, cwd):
                    base_ref = local
                    break

    dest_ref = base_ref
    if apply_branch_override and cur != "HEAD" and _ref_exists("origin/%s" % cur, cwd):
        base_ref = "origin/%s" % cur
    return base_ref, dest_ref, cur, default


def changed_files(base_ref, cwd=None, head="HEAD"):
    """The list of files changed in ``base_ref...HEAD`` (fallback ``HEAD~1``),
    matching the bash ``git diff --name-only ... || git diff --name-only HEAD~1``.
    Empty list when neither range resolves."""
    r = _git(["diff", "--name-only", "%s...%s" % (base_ref, head)], cwd=cwd)
    if r is None:
        raise NoAnswer("git diff: no answer in 10 s")
    if r.returncode != 0:
        if _fork_point(base_ref, head, cwd):     # there is something to compare with, so git itself failed
            raise NoAnswer("git diff: %s" % ((r.stderr or "").strip().splitlines() or ["exit code %d" % r.returncode])[-1])
        r = _git(["diff", "--name-only", "%s~1" % head], cwd=cwd)
    if not r or r.returncode != 0:
        return []
    return [ln for ln in (r.stdout or "").splitlines() if ln]


# A guard asks git once for everything a push brings, never once per file or commit: with hundreds of files or
# thousands of commits that took 10 to 78 s, and a guard without an answer refuses the push (#1591).
_FILES_AT_ONCE = 1000                    # names on one command line


def _fork_point(base_ref, head, cwd):
    r = git(["merge-base", base_ref, head], cwd)
    if r is None:
        raise NoAnswer("git merge-base: no answer in 10 s")
    return r.stdout.strip() if r.returncode == 0 else ""


def adds(pattern, base_ref, cwd=None, head="HEAD"):
    """Does ``base_ref...head`` add a line with ``pattern``, in any file?"""
    base = _fork_point(base_ref, head, cwd)
    return bool(base) and any(ln.startswith("+") and pattern.search(ln) for ln in read(["diff"] + _PATCH + [base, head], cwd))


def added_lines(base_ref, files, cwd=None, head="HEAD"):
    """``(file, [the added lines of one hunk, ...])`` for each of ``files`` (names from the top folder) that
    ``base_ref...head`` adds lines to. Nothing without a common ancestor."""
    base = _fork_point(base_ref, head, cwd)
    if not base:
        return
    top = git(["rev-parse", "--show-toplevel"], cwd)
    if top and top.returncode == 0:
        cwd = top.stdout.rstrip("\n")
    for i in range(0, len(files), _FILES_AT_ONCE):
        name, hunks, header = "", [], False
        for ln in read(["diff"] + _PATCH + [base, head, "--"] + files[i:i + _FILES_AT_ONCE], cwd):
            if ln.startswith("diff --git "):   # -U0: every line of content starts with + or -
                if hunks:
                    yield name, hunks
                name, hunks, header = "", [], True
            elif ln.startswith("@@"):
                hunks.append([])
                header = False
            elif header:
                if ln.startswith("+++ b/"):
                    name = ln[6:].rstrip("\t")
            elif ln.startswith("+"):
                hunks[-1].append(ln[1:].rstrip("\r"))
        if hunks:
            yield name, hunks


def lines_at(ref, files, cwd=None):
    """For each of ``files`` in turn the set of its lines in ``ref``, stripped; empty when it is not there."""
    out = _raw(["cat-file", "--batch=%(objectsize) here"], cwd, "".join("%s:%s\n" % (ref, f) for f in files))
    for _f in files:
        size, _, state = next(out).partition(b" ")
        found, left = set(), int(size) + 1 if state == b"here" else 0      # git ends each text with a line feed
        while left > 0:
            raw = next(out)
            left -= len(raw) + 1
            found.add(raw.decode("utf-8", "replace").strip())
        yield found - {""}


def commits(base_ref, cwd=None):
    """``[(sha, subject, body, files), ...]`` of ``base_ref..HEAD``, oldest first, from one ``git log``."""
    if not _ref_exists(base_ref, cwd):
        return []
    text = "\n".join(read(["log", "--reverse", "--name-only", "--no-renames", "--pretty=format:%x00%H%x00%s%x00%b%x00",
                           "%s..HEAD" % base_ref], cwd)).split("\0")[1:]
    return [(text[i], text[i + 1], text[i + 2], [ln for ln in text[i + 3].split("\n") if ln]) for i in range(0, len(text) - 3, 4)]


def first_adding(pattern, shas, cwd=None):
    """The first of the commits ``shas`` that adds a line with ``pattern``; None when none does."""
    sha = None
    for ln in read(["log", "--no-walk=unsorted", "--stdin", "--pretty=format:commit %H"] + _PATCH, cwd, "\n".join(shas) + "\n"):
        if ln.startswith("commit "):         # no line of a patch starts so
            sha = ln[7:]
        elif ln.startswith("+") and pattern.search(ln):
            return sha
    return None
