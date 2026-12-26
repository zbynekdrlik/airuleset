"""gates.heredocowner -- which FILE a heredoc trigger line writes (#1461).

A command like ``cd D && cat > F <<'EOF'`` (body) ``EOF`` then ``gh issue
create -F F`` is the usual way a session files an issue. A gate that judges the
body must know that the heredoc goes to ``F``. ``heredoc_owner_file(line)``
answers it for the trigger line (the line ending in ``<<DELIM``).

It ALLOWS a short list of shapes and returns None for everything else (the
#1353 lesson: every parser that tried to extract the "real" part of a shell
line opened a fail-open). The whole line must be, in order:

- zero or more ``cd <word>`` / ``mkdir [-p] <word>…`` / ``[export] NAME=<word>``
  segments (not a readonly name, not ``PATH``), each followed by ``&&`` or ``;``;
- then ``cat >[>] <word>``, optionally ``2>/dev/null`` / ``</dev/null``, then
  ``<<DELIM``.

A ``<word>`` is plain characters, ``$NAME`` / ``${NAME}``, ``'single quoted'``
or ``"double quoted"`` text without a backslash, a backtick or ``$(``; the
quotes come off FILE only around plain text (no ``$``, ``~``, space). Nothing
else may appear: no other command, no ``#``, ``(``, ``{``, ``|``, ``\\``, no
second heredoc. A trigger whose previous line ends in ``||``, ``|``, ``\\``,
``then``, ``do``, ``else``, ``{`` or ``(`` gives None too (the cat would be
skipped, piped or grouped). Accepted residuals: a failing ``cd`` or ``mkdir``
skips the cat; ``X &&`` on the previous line (the batch recipe ``gh issue
create … &&`` / ``cat > next.md <<EOF``) skips it when X fails; a trigger
nested deeper inside a multi-line ``if``/loop body.
Stdlib only, no I/O, linear regexes (every alternative starts on a different
character).
"""
import re

_NAME = r"[A-Za-z_][A-Za-z0-9_]*"
_DOLLAR = r"\$\{" + _NAME + r"\}|\$(?![({])"
_SQ = r"'[^'\n]*'"
_DQ = r'"(?:[^"\\`$\n]|' + _DOLLAR + r')*"'
_WORD = r"(?:[\w./~@%+=:,-]|" + _DOLLAR + "|" + _SQ + "|" + _DQ + ")+"
# readonly names fail the assignment (bash skips the cat); PATH= makes cat fail
_REFUSED = r"(?!(?:UID|EUID|PPID|BASHOPTS|SHELLOPTS|BASH_VERSINFO|GROUPS|PATH)=)"
_SEGMENT = (r"(?:cd[ \t]+" + _WORD + r"|mkdir(?:[ \t]+-p)?(?:[ \t]+" + _WORD + r")+|(?:export[ \t]+)?" + _REFUSED
            + _NAME + r"=(?:" + _WORD + r")?)")
_TRIGGER_RE = re.compile(
    r"^[ \t]*(?:" + _SEGMENT + r"[ \t]*(?:&&|;)[ \t]*)*"
    r"cat[ \t]*>>?[ \t]*(" + _WORD + r")"
    r"(?:[ \t]+(?:2>/dev/null|</dev/null))*"
    r"[ \t]*<<-?[ \t]*(['\"]?)\w+\2[ \t]*$")
_OPEN_TAIL_RE = re.compile(r"(?:\||\\|\{|\(|\bthen|\bdo|\belse)[ \t]*$")
_PLAIN_RE = re.compile(r"[\w./@%+=:,-]+")


def heredoc_owner_file(line, prev_line=""):
    """FILE when ``line`` is an allowed ``cat > FILE <<DELIM`` trigger (see
    the module docstring), else None. ``prev_line`` is the nearest earlier
    line that is not blank and not a comment."""
    if not line or (prev_line and _OPEN_TAIL_RE.search(prev_line)):
        return None
    m = _TRIGGER_RE.match(line)
    if not m:
        return None
    name = m.group(1)
    # quotes come off only around plain text: a quoted $, ~ or glob expands
    # differently from gh's unquoted -F token, so it keeps its quotes and
    # matches nothing (the gate then reads FILE from disk)
    if len(name) >= 2 and name[0] == name[-1] and name[0] in "'\"" \
            and _PLAIN_RE.fullmatch(name[1:-1]):
        name = name[1:-1]
    return name or None


def previous_code_line(lines, i):
    """The nearest line before ``lines[i]`` that is not blank and not a
    comment (a heredoc's delimiter line stops the walk before its body)."""
    for k in range(i - 1, -1, -1):
        stripped = lines[k].strip()
        if stripped and not stripped.startswith("#"):
            return lines[k]
    return ""
