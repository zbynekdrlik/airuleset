#!/usr/bin/env python3
"""Directory a Bash command's FIRST `git push` runs in (#1491).

A session pushes a worktree with `cd <worktree> && git push …` or
`git -C <worktree> push …`. A PreToolUse hook runs in the SESSION cwd, so a
hook that calls `git` there judges the wrong checkout (the david7@subdev
incident: the session sat on `develop`, the push was a feature worktree, and
pre-push-lint linted 3296 unrelated files into a 12 MB deny reason).

Usage: push_dir.py <command-file|-> <start-cwd>
Prints the absolute directory of the first `git push` and exits 0; prints
nothing and exits 1 when the command holds no `git push` or cannot be parsed.
The tokenizer rules (newline normalization, env/wrapper strip) are shared with
the foreign-repo guards via git_write_classify.
"""
import os
import shlex
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)
from git_write_classify import (  # noqa: E402
    normalize_newlines,
    strip_command_prefix,
)

_SEPARATORS = {";", "&", "&&", "|", "||", "(", ")"}
_REDIRECTS = {">", ">>", ">|", "&>", "&>>", "1>", "1>>", "2>", "2>>", "<"}
# git global options that consume the next token as a value
_GIT_VALUE_OPTS = {"-c", "--namespace", "--config-env", "--super-prefix",
                   "--git-dir", "--work-tree"}


def _resolve(cwd, target):
    target = os.path.expanduser(target)
    if not os.path.isabs(target):
        target = os.path.join(cwd, target)
    return os.path.normpath(target)


def _git_push_dir(argv, cwd):
    """`argv` = a git command; the dir it pushes in, or None if not a push."""
    i, loc = 1, None
    while i < len(argv):
        a = argv[i]
        if a == "-C" and i + 1 < len(argv):
            loc = _resolve(loc or cwd, argv[i + 1])
            i += 2
            continue
        if a in _GIT_VALUE_OPTS and i + 1 < len(argv):
            i += 2
            continue
        if a.startswith("-"):
            i += 1
            continue
        return (loc or cwd) if a == "push" else None
    return None


def push_dir(cmd, start_cwd):
    cwd = start_cwd or "/"
    lex = shlex.shlex(normalize_newlines(cmd), posix=True, punctuation_chars=True)
    lex.whitespace_split = True
    tokens = list(lex)
    argv = []

    def flush(av):
        nonlocal cwd
        av = strip_command_prefix(av)
        if not av:
            return None
        prog = os.path.basename(av[0])
        if prog == "cd" and len(av) >= 2:
            cwd = _resolve(cwd, av[1])
            return None
        if prog == "git":
            return _git_push_dir(av, cwd)
        return None

    i = 0
    while i < len(tokens):
        tok = tokens[i]
        if tok in _SEPARATORS:
            found = flush(argv)
            if found:
                return found
            argv = []
            i += 1
            continue
        if tok in _REDIRECTS:
            i += 2
            continue
        argv.append(tok)
        i += 1
    return flush(argv)


def main(args):
    if len(args) < 3:
        return 1
    try:
        cmd = sys.stdin.read() if args[1] == "-" else open(args[1], encoding="utf-8").read()
        found = push_dir(cmd, args[2])
    except (OSError, ValueError):
        return 1
    if not found:
        return 1
    print(found)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
