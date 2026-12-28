"""Command-level shell helpers shared by the PreToolUse(Bash) classifiers.

Moved out of hooks/project_account_install_guard.py (#1201) when the #1419 rig
ssh guard needed the same parser (review: never import a sibling's private
helpers). Pure functions, no I/O: ``tokens`` (shlex with a whitespace
fallback), ``strip_prefix`` (assignments, shell keywords and wrapper commands
with their own flags in front of the real command), ``shell_script`` (the
``-c`` script of ``bash -c``) and ``split_heredocs`` (a heredoc body is
documentation unless its opener feeds it to a shell). The segment splitter
itself stays in vault_guard_shell.split_segments.
"""
import os
import re
import shlex

from vault_guard_shell import ASSIGN_RE

WRAP_NOARG = {"sudo", "env", "nohup", "command", "builtin", "time", "exec"}
WRAP_OPTS = {"timeout", "nice", "ionice", "stdbuf"}
SHELLS = {"bash", "sh", "zsh", "dash"}
KEYWORDS = {"do", "then", "else", "elif", "if", "while", "until", "!", "{", "}"}
# The flags of a prefix wrapper that take a VALUE (`sudo -u x`, `env -u VAR`).
WRAP_VALUE_FLAGS = {"-u", "-g", "-U", "-C", "-D", "-h", "-p", "-r", "-t",
                    "--unset", "--chdir", "--user", "--group"}
DASH_C = re.compile(r"^-[A-Za-z]*c$")
# The flags of an option-taking wrapper that take a separate VALUE (#1419).
WRAP_OPT_VALUE_FLAGS = {"timeout": {"-s", "--signal", "-k", "--kill-after"},
                        "nice": {"-n", "--adjustment"},
                        "ionice": {"-c", "--class", "-n", "--classdata", "-p", "--pid",
                                   "-P", "--pgid", "-u", "--uid"},
                        "stdbuf": {"-i", "-o", "-e"}}


def tokens(segment):
    try:
        return shlex.split(segment, comments=True)
    except ValueError:
        return segment.split()


def strip_prefix(tk):
    """Drop assignments, keywords and wrappers (with their own flags) in front
    of the real command."""
    i, in_wrap = 0, False
    while i < len(tk):
        t = tk[i]
        if ASSIGN_RE.match(t) or t in KEYWORDS:
            i += 1
        elif t in WRAP_NOARG:
            i, in_wrap = i + 1, True
        elif in_wrap and t.startswith("-"):
            # `sudo -E`; `sudo -u x` / `env -u VAR` also skip the flag's value
            i += 2 if t in WRAP_VALUE_FLAGS else 1
        elif t in WRAP_OPTS:
            i += 1
            while i < len(tk) and tk[i].startswith("-"):
                # #1419: `timeout -s KILL 5`, `ionice -c 3`, `nice -n 5` take a value
                i += 2 if tk[i] in WRAP_OPT_VALUE_FLAGS.get(t, ()) else 1
            if t in ("timeout", "nice") and i < len(tk) and re.match(r"^\d", tk[i]):
                i += 1
        else:
            break
    return tk[i:]


def shell_script(tk):
    if not tk or os.path.basename(tk[0]) not in SHELLS:
        return None
    for j in range(1, len(tk)):
        if tk[j] == "-c" or DASH_C.match(tk[j]):
            return tk[j + 1] if j + 1 < len(tk) else None
    return None


def split_heredocs(text):
    """``(text without heredoc bodies, [(opener line, body)])``. A body is
    documentation (a ticket comment or commit message quoting a banned shape)
    — unless the opener feeds it to a SHELL, which runs it (``classify``)."""
    lines, out, docs, i = text.split("\n"), [], [], 0
    rx = re.compile(r"(?<!<)<<(?!<)-?\s*(['\"]?)(\w[\w.-]*)\1")  # #1419: never a <<< here-string
    while i < len(lines):
        line = lines[i]
        out.append(line)
        i += 1
        m = rx.search(line)                     # the first only: a later one may be quoted text
        if not m:
            continue
        body = []
        while i < len(lines):
            cur = lines[i].lstrip("\t") if "<<-" in line else lines[i]
            i += 1
            if cur == m.group(2):
                break
            body.append(cur)
        docs.append((line[:m.start()], "\n".join(body)))
    return "\n".join(out), docs


def split_comments(text):
    """``(text without its shell comments, [each comment without its #])``: a ``#`` that starts a
    word outside quotes. Heredoc bodies come out first (``split_heredocs``)."""
    kept, comments, i, start, n, quote = [], [], 0, 0, len(text), None
    while i < n:
        c = text[i]
        if quote == "'":
            quote = None if c == "'" else quote
        elif c == "\\":
            i += 1                                   # an escaped char, also in "…"
        elif quote == '"':
            quote = None if c == '"' else quote
        elif c in "'\"":
            quote = c
        elif c == "#" and (i == 0 or text[i - 1] in " \t\n;&|()"):
            j = text.find("\n", i)
            j = n if j < 0 else j
            comments.append(text[i + 1:j])
            kept.append(text[start:i])
            i = start = j
            continue
        i += 1
    return "".join(kept) + text[start:], comments
