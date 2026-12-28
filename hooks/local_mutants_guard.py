"""Classifier of hooks/block-local-mutants.sh (#1596).

A whole mutation run (over a diff, a shard or the tree) builds the project again in /tmp. Where a
workflow of the same checkout runs it on every push, a run by hand on a shared computer does the
work twice, so it is refused. A run limited to files or functions (``-f``, ``--re``), a question
about the program and a project without such a job pass, and so does every command whose folder or
words cannot be read. ``# airuleset:local-mutants-ok <reason>`` anywhere in the command allows it.
Prints the message and exits 2, else 0."""
import json
import os
import re
import shlex
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from guard_shell_cmd import shell_script, split_comments, split_heredocs, strip_prefix  # noqa: E402
from vault_guard_shell import split_segments  # noqa: E402

_OK = re.compile(r"\s*airuleset:local-mutants-ok\s+\S")
_LIMITS = re.compile(r"-[a-zA-Z]*[fF]|--(?:examine-)?(?:file|re)(?:=|$)")   # `-f a.rs`, `-vf a.rs`, `--re gain`
_HARMLESS = re.compile(r"--(?:list|list-files|version|help|completions|emit-schema)(?:=|$)|-h$")
_RUNNERS = {"setsid", "systemd-run", "taskset", "chrt", "flock"}     # their own words, then the command
# The splitter cuts at `&` and `(`. These belong to the command, so they are rewritten first.
_REDIRECTS = ((re.compile(r"\d*>&\d+"), " "), (re.compile(r"&>>?"), " >"), (re.compile(r"[<>]\((?!\()"), "$("))
_UNREADABLE = re.compile(r"[$*?`]")                                 # `cd "$OTHER"`; `*` stands for `$(…)`


def words(segment):
    try:
        return shlex.split(segment)
    except ValueError:                                              # a quote never closed
        return []


def run_args(tk):
    """The arguments of ``cargo mutants`` in one command's words, or None."""
    if tk and os.path.basename(tk[0]) in _RUNNERS:
        tk = tk[next((i for i, w in enumerate(tk) if os.path.basename(w) in ("cargo", "cargo-mutants")), len(tk)):]
    if not tk or os.path.basename(tk[0]) not in ("cargo", "cargo-mutants"):
        return None
    rest = tk[1:]
    while rest and rest[0].startswith(("+", "-")):                  # `cargo +nightly --locked mutants`
        rest = rest[1:]
    return rest[1:] if rest[:1] == ["mutants"] else None


def is_whole(args):
    """Neither limited to files or functions nor a question about the program."""
    own = args[:args.index("--")] if "--" in args else args
    return not any(_LIMITS.match(a) or _HARMLESS.match(a) for a in own)


def _join(here, path):
    """``path`` seen from ``here``; None when the text does not say which folder it is."""
    if here is None or _UNREADABLE.search(path):
        return None
    return os.path.join(here, os.path.expanduser(path))


def moved(tk, here):
    """The folder after ``cd X`` / ``pushd X``."""
    to = [w for w in tk[1:] if not re.match(r"\d*[<>]|--?$|-[LPen]+$", w)]
    if tk[0] == "popd" or "-" in tk[1:] or len(to) > 1:
        return None
    return _join(here, to[0] if to else "~")


def folder(args, here):
    """Where the run looks for the project: its ``-d`` or ``--manifest-path``, else ``here``."""
    for i, a in enumerate(args):
        m = re.match(r"(-d|--dir|--manifest-path)(?:=|$)|(-d)(?=.)", a)
        if m:
            value = a[m.end():] or (args[i + 1] if i + 1 < len(args) else "")
            at = _join(here, value)
            return os.path.dirname(at) if at and "manifest" in a else at
    return here


def runs_mutants(workflow):
    """Its text has a trigger of every push and a step with the mutation tests, not only their name."""
    lines = [re.sub(r"(^|\s)#.*", "", line) for line in workflow.splitlines()]
    return (any(re.search(r"\b(?:pull_request|push)\b", line) for line in lines)
            and any(re.search(r"\bcargo[- ]mutants\b", line) and not re.match(r"\s*(?:-\s*)?name:", line)
                    for line in lines))


def job_of(path):
    """The workflow of the checkout around ``path`` that runs the mutation tests, or None."""
    path = os.path.abspath(path)
    while not os.path.exists(os.path.join(path, ".git")):
        if os.path.dirname(path) == path:
            return None
        path = os.path.dirname(path)
    flows = os.path.join(path, ".github", "workflows")
    for name in sorted(os.listdir(flows)) if os.path.isdir(flows) else ():
        if name.endswith((".yml", ".yaml")):
            with open(os.path.join(flows, name), encoding="utf-8", errors="replace") as fh:
                if runs_mutants(fh.read()):
                    return name
    return None


def refused(text, here, depth=0):
    """The workflow that makes this call needless, or None."""
    text, comments = split_comments(split_heredocs(text)[0])
    if any(_OK.match(c) for c in comments):
        return None
    for rx, instead in _REDIRECTS:
        text = rx.sub(instead, text)
    outside = []                                                    # the folders around each open `(`
    for segment, end in split_segments(text):
        tk = strip_prefix(words(segment))
        script = shell_script(tk)
        args = run_args(tk)
        if tk and tk[0] in ("cd", "pushd", "popd"):
            here = moved(tk, here)
        elif script and depth < 4:
            job = here and refused(script, here, depth + 1)
            if job:
                return job
        elif args is not None and is_whole(args):
            at = folder(args, here)
            job = at and job_of(at)
            if job:
                return job
        if end == "(":
            outside.append(here)
        elif end == ")" and outside:                                # the `)` of a `$(…)` looks the same
            here = outside.pop() if "$(" not in text else None
    return None


def main():
    call = json.load(sys.stdin)
    job = refused(call["tool_input"]["command"], call.get("cwd") or os.getcwd())
    if not job:
        return 0
    print("🚫 BLOCKED: this project's CI runs the mutation tests on every push (%s).\n\n"
          "  A run here builds the whole project again in /tmp, on a computer all projects share.\n"
          "  Push and read that job. To look at one survivor: cargo mutants -f <file> --re <function>\n"
          "  With a reason of its own: `# airuleset:local-mutants-ok <reason>` at the end of the command." % job)
    return 2


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:  # noqa: BLE001 — a guard that cannot read a call lets it pass
        sys.stderr.write("local-mutants guard: %s: %s\n" % (type(e).__name__, e))
        sys.exit(0)
