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


def git(args, cwd=None):
    """The one way the guards of a push ask git; None when it did not answer. Names come unquoted, and a byte that is
    no UTF-8 (#1139) is replaced: the guards look for ASCII patterns only. A commit without a parent is the edge of a
    shallow clone; it brings nothing, although git would list the whole repository for it."""
    try:
        return subprocess.run(["git", "-c", "core.quotePath=false", "-c", "log.showRoot=false"] + args, cwd=cwd, capture_output=True,
                              text=True, errors="replace", timeout=10)
    except (OSError, subprocess.SubprocessError):
        return None


_git = git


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
    if not r or r.returncode != 0:
        r = _git(["diff", "--name-only", "%s~1" % head], cwd=cwd)
    if not r or r.returncode != 0:
        return []
    return [ln for ln in (r.stdout or "").splitlines() if ln]


# A guard asks git once for everything a push brings, never once per file or commit: with hundreds of files or
# thousands of commits that took 10 to 78 s, and a guard without an answer refuses the push (#1591).
_FILES_AT_ONCE = 1000                    # names on one command line
_SECTION_RE = re.compile(r"(?m)^diff --git ")
_HUNK_RE = re.compile(r"(?m)^@@.*@@.*$")


def added_lines(base_ref, files, cwd=None, head="HEAD"):
    """``{file: [the added lines of one hunk, ...]}`` of ``base_ref...head`` for ``files``. A diff git cannot make
    (no such base) is empty, as in ``changed_files``; one it does not deliver in time is an error, no all-clear."""
    out = {}
    for i in range(0, len(files), _FILES_AT_ONCE):
        r = git(["diff", "-U0", "--no-color", "--no-ext-diff", "--src-prefix=a/", "--dst-prefix=b/",
                 "%s...%s" % (base_ref, head), "--"] + files[i:i + _FILES_AT_ONCE], cwd)
        if r is None:
            raise RuntimeError("git did not deliver the diff of %d files" % len(files))
        # -U0: every line of content starts with + or -, so only a header starts with `diff --git`
        for section in _SECTION_RE.split(r.stdout or "")[1:]:
            header, *hunks = _HUNK_RE.split(section)
            name = next((ln[6:].rstrip("\t") for ln in header.splitlines() if ln.startswith("+++ b/")), "")
            if name:                         # a deleted file has none
                out.setdefault(name, []).extend([ln[1:] for ln in h.splitlines() if ln.startswith("+")] for h in hunks)
    return out


def commits(base_ref, stdout_fn):
    """``[(sha, subject, body, files), ...]`` of ``base_ref..HEAD``, oldest first, from one ``git log``."""
    raw = stdout_fn(["log", "--reverse", "--name-only", "--no-renames", "--pretty=format:%x00%H%x1f%s%x1f%b%x1f",
                     "%s..HEAD" % base_ref])
    out = []
    for rec in raw.split("\0")[1:]:
        sha, subject, rest = rec.split("\x1f", 2)
        body, _, names = rest.rpartition("\x1f")
        out.append((sha, subject, body, [ln for ln in names.splitlines() if ln]))
    return out
