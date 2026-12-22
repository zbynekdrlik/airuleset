"""gates.designbypost -- the `Design-by: main` anti-spoof block (#1061 item 1).
Entry for hooks/block-design-by-spoof.sh.

A lane author (a dispatched worker in a worktree, or the #1060 implementer
session) must not sign its own design as the main's: gates.designdispatch trusts
that stamp, and `airuleset.py design-record` writes the true one. So a raw
`gh issue comment` of a lane author with `Design-by: main` is refused; everything
else passes. Bypass: `# airuleset:design-by-ok <reason>` in the command (logged to
~/.claude/design-by-gate.log).

Stdlib only at import; cli_authorship is imported lazily.
"""
import os
import re
import time

from gates import read_payload, command_of, field_of, emit_block_stderr, allow
from gates.designdispatch import _DESIGN_BY_RE
from gates.selfservice import _capture_heredocs
from gates.shellcmd import split_top_level

DESIGN_BY_LOG = "design-by-gate.log"

# A comment-POST prefilter (#1061 review): `gh issue comment` (optional
# -R/--repo) and a `gh api …issues/<N>/comments` call that WRITES a body.
_GH_COMMENT_RE = re.compile(
    r"\bgh\s+(?:(?:-R[=\s]*|--repo[=\s]+)\S+\s+)?issue\s+comment\b")
_GH_API_COMMENTS_RE = re.compile(r"\bgh\s+api\b[^\n]*?/issues/[0-9]+/comments\b")
# A READ (no field/input/write method) posts nothing.
_API_WRITE_RE = re.compile(
    r"\s(?:-f|-F|--field|--raw-field|--input)\b|(?:-X|--method)[=\s]*(?:POST|PATCH|PUT)",
    re.IGNORECASE)


def _posts_comment(cmd):
    cmd = cmd.replace("\\\n", " ")   # a `\`+newline continuation (review A7)
    if _GH_COMMENT_RE.search(cmd):
        return True
    return any(_API_WRITE_RE.search(cmd[m.start():].split("\n", 1)[0])
               for m in _GH_API_COMMENTS_RE.finditer(cmd))

# In the text of a command, whose line starts the shell's quoting hides; not in a code span.
_DESIGN_BY_MAIN_RE = re.compile(
    r"(?<!`)Design-?by\**\s*:\s*\**\s*main\b", re.IGNORECASE)


def _signed_main(body):
    """#1461: True when the dispatch gate would read a main stamp in this comment
    body, so a stamp quoted in a sentence ("comment 77 (Design-by: main ...)") is none."""
    return any(m.group("role").lower() == "main" for m in _DESIGN_BY_RE.finditer(body))


_RUNS_RE = re.compile(r"\$\(|`|[<>]\(")
_UNQUOTED_RE = re.compile(r"<<-?\s*[^\s'\"\\<-]")


def _only_writes_files(cmd):
    """The call does nothing but write heredocs to files, so it posts nothing, whatever they name.
    An unquoted delimiter lets the shell run `$(...)` in the text, and `>(...)` is a program."""
    calls = _capture_heredocs(cmd)[2]
    if _UNQUOTED_RE.search(calls) and _RUNS_RE.search(cmd):
        return False
    return all(re.match(r"(?:cat|tee|cd|mkdir)\b", seg.strip()) and not _RUNS_RE.search(seg)
               for seg in split_top_level(calls) if seg.strip())


_BYPASS_RE = re.compile(r"airuleset:design-by-ok\s*(?P<reason>.*)", re.IGNORECASE)

# The file with the comment body, also glued (`-F<path>`). `-` (stdin) is no file.
_BODY_FILE_RE = re.compile(r"(?:-F|--body-file)[=\s]*(?P<path>[^\s'\"|;&]+)")


def _log(kind, cwd, extra=""):
    try:
        path = os.path.join(os.path.expanduser("~"), ".claude", DESIGN_BY_LOG)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "a", encoding="utf-8") as fh:
            fh.write("%s\t%s\t%s\t%s\n" % (
                time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                kind, cwd, extra))
    except OSError:
        return


def _is_lane_worker(cwd):
    # a worker (worktree cwd) or the implementer (AIRULESET_ROLE, #1060)
    import cli_authorship
    return cli_authorship.authorship_role(cwd) in ("worker", "implementer")


def _spoofs(cmd, cwd):
    """Whether the command text or a readable body file carries the main's stamp."""
    if _DESIGN_BY_MAIN_RE.search(cmd):
        return True
    for m in _BODY_FILE_RE.finditer(cmd):
        p = m.group("path")
        if p == "-":
            continue
        if not os.path.isabs(p):
            p = os.path.join(cwd or ".", p)
        try:
            with open(p, encoding="utf-8", errors="replace") as fh:
                if _signed_main(fh.read(200000)):
                    return True
        except OSError:
            continue
    return False


def evaluate(cmd, cwd):
    """('allow'|'block', reason). Pure of process exit for tests."""
    if not cmd or not _posts_comment(cmd) or _only_writes_files(cmd):
        return "allow", "not a comment post (gh issue comment / gh api …/comments)"
    if _BYPASS_RE.search(cmd):
        _log("BYPASS", cwd, _BYPASS_RE.search(cmd).group("reason").strip())
        return "allow", "design-by-ok bypass (logged)"
    if not _is_lane_worker(cwd):
        return "allow", "not a lane worktree cwd (main may stamp Design-by: main)"
    if _spoofs(cmd, cwd):
        return "block", "a lane author (worker/implementer) comment post carries `Design-by: main`"
    return "allow", "no Design-by: main in a lane-author comment"


def _edits_and_posts(cmd):
    """Another command of the call names the token: the edit that strips it runs AFTER this hook."""
    return any(re.search(r"Design-?by", seg, re.I) and not _posts_comment(seg)
               for seg in split_top_level(cmd))


def _block_message(cmd=""):
    split = ("  This call edits the draft and posts it, but the hook reads the draft\n"
             "  before the edit runs: edit the draft in one call, post it in the next.\n"
             "\n") if _edits_and_posts(cmd) else ""
    return (
        "BLOCKED: a lane author may not post `Design-by: main` -- the main session's\n"
        "  stamp comes from `python3 ~/devel/airuleset/airuleset.py design-record`.\n"
        "\n" + split +
        "  Cite the main's design by its comment id, or name the stamp in a code\n"
        "  span; from a worktree design-record stamps `Design-by: worker`.\n"
        "  Bypass (rare, logged): `# airuleset:design-by-ok <reason>` in the command.")


def main():
    payload = read_payload()
    if not payload:
        allow()
    cmd = command_of(payload)
    cwd = field_of(payload, "cwd", "")
    verdict, reason = evaluate(cmd, cwd)
    if verdict == "block":
        _log("BLOCK", cwd, reason)
        emit_block_stderr(_block_message(cmd))
    allow()


if __name__ == "__main__":
    main()
