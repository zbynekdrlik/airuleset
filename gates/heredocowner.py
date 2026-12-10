"""gates.heredocowner -- which FILE a heredoc trigger line writes (#1461).

A command like ``cd D && cat > F <<'EOF'`` (body) ``EOF`` then ``gh issue
create -F F`` is the usual way a session files an issue. A gate that judges the
body must know that the heredoc goes to ``F``. ``heredoc_owner_file(line)``
answers it for the trigger line (the line ending in ``<<DELIM``).

It ALLOWS a short list of shapes and returns None for everything else (the
#1353 lesson: every parser that tried to extract the "real" part of a shell
line opened a fail-open). The whole line must be, in order:

- zero or more ``cd <word>`` / ``[export] NAME=<word>`` segments, each followed
  by ``&&`` or ``;``;
- then ``cat >[>] <word>``, optionally ``2>/dev/null`` / ``</dev/null``, then
  ``<<DELIM``.

A ``<word>`` is plain characters, ``$NAME`` / ``${NAME}``, ``'single quoted'``
or ``"double quoted"`` text without a backslash, a backtick or ``$(``. Nothing
else may appear: no other command, no ``#``, ``(``, ``{``, ``|``, ``\\``, no
second heredoc. A trigger whose previous line ends in ``||``, ``|``, ``\\``,
``then``, ``do``, ``else``, ``{`` or ``(`` gives None too (the cat would be
skipped, piped or grouped). Accepted residuals: a failing ``cd`` skips the
cat; ``X &&`` on the previous line (the batch recipe ``gh issue create … &&``
/ ``cat > next.md <<EOF``) skips it when X fails; a trigger nested deeper
inside a multi-line ``if``/loop body.
Stdlib only, no I/O, linear regexes (every alternative starts on a different
character).
"""
import re

_NAME = r"[A-Za-z_][A-Za-z0-9_]*"
_DOLLAR = r"\$\{" + _NAME + r"\}|\$(?![({])"
_SQ = r"'[^'\n]*'"
_DQ = r'"(?:[^"\\`$\n]|' + _DOLLAR + r')*"'
_WORD = r"(?:[\w./~@%+=:,-]|" + _DOLLAR + "|" + _SQ + "|" + _DQ + ")+"
_READONLY = r"(?!(?:UID|EUID|PPID|BASHOPTS|SHELLOPTS|BASH_VERSINFO|GROUPS)=)"
_SEGMENT = (r"(?:cd[ \t]+" + _WORD + r"|" + _READONLY + r"(?:export[ \t]+)?"
            + _NAME + r"=(?:" + _WORD + r")?)")
_TRIGGER_RE = re.compile(
    r"^[ \t]*(?:" + _SEGMENT + r"[ \t]*(?:&&|;)[ \t]*)*"
    r"cat[ \t]*>>?[ \t]*(" + _WORD + r")"
    r"(?:[ \t]+(?:2>/dev/null|</dev/null))*"
    r"[ \t]*<<-?[ \t]*(['\"]?)\w+\2[ \t]*$")
_OPEN_TAIL_RE = re.compile(r"(?:\||\\|\{|\(|\bthen|\bdo|\belse)[ \t]*$")


def heredoc_owner_file(line, prev_line=""):
    """FILE (outer quotes removed) when ``line`` is an allowed ``cat > FILE
    <<DELIM`` trigger (see the module docstring), else None."""
    if not line or (prev_line and _OPEN_TAIL_RE.search(prev_line)):
        return None
    m = _TRIGGER_RE.match(line)
    if not m:
        return None
    name = m.group(1)
    if len(name) >= 2 and name[0] == name[-1] and name[0] in "'\"":
        name = name[1:-1]
    return name or None
