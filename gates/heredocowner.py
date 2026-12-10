"""gates.heredocowner -- which FILE a heredoc trigger line writes (#1461).

A command like ``cd D && cat > F <<'EOF'`` (body) ``EOF`` then ``gh issue
create -F F`` is the usual way a session files an issue. A gate that judges the
body must know that the heredoc goes to ``F``. ``heredoc_owner_file(line)``
answers it for the trigger line (the line ending in ``<<DELIM``): ``F`` only when
``cat > F`` / ``cat >> F`` owns the heredoc AND always runs once the line runs.

The line is split with the shared quote-aware ``gates.shellcmd.split_top_level``.
The LAST segment must be exactly ``cat >[>] F <<DELIM``. Walking back from it,
a ``;`` (or newline) means the cat runs whatever came before; ``&&`` is accepted
only after a ``cd`` or a plain ``VAR=value`` assignment; anything else (``||``,
``|``, ``&``, ``&&`` after another command) returns None. A comment line returns
None. Accepted residual: ``cd /missing && cat > F <<EOF`` (a failing ``cd``
skips the cat). Stdlib only; no I/O.
"""
import re

from gates.shellcmd import split_top_level

_CAT_TRIGGER_RE = re.compile(
    r"""^\s*cat\s*>>?\s*('[^']*'|"[^"]*"|[^\s<>&;|'"]+)\s*<<-?\s*(['"]?)\w+\2\s*$""")
_SAFE_BEFORE_AND_RE = re.compile(
    r"""^\s*(?:cd(?:\s+(?:'[^']*'|"[^"]*"|[^\s'"]+))?|(?:export\s+)?[A-Za-z_]\w*=(?:'[^']*'|"[^"]*"|[^\s'"`$()]*))\s*$""")


def _separators(text, segs):
    """The separator after each of ``segs`` but the last (``&&``, ``||``, ``;``,
    ``&``, ``|`` or a newline), read back from ``text`` at the segment ends."""
    seps, pos = [], 0
    for seg in segs[:-1]:
        pos += len(seg)
        two = text[pos:pos + 2]
        sep = two if two in ("&&", "||") else text[pos:pos + 1]
        seps.append(sep)
        pos += len(sep)
    return seps


def heredoc_owner_file(line):
    """FILE (quotes removed) when ``cat > FILE <<DELIM`` owns the heredoc that
    ``line`` opens and always runs once the line runs, else None."""
    if not line or line.lstrip().startswith("#"):
        return None
    segs = split_top_level(line)
    m = _CAT_TRIGGER_RE.match(segs[-1])
    if not m:
        return None
    seps = _separators(line, segs)
    for k in range(len(segs) - 1, 0, -1):
        sep = seps[k - 1]
        if sep in (";", "\n"):
            break
        if sep != "&&" or not _SAFE_BEFORE_AND_RE.match(segs[k - 1]):
            return None
    name = m.group(1)
    if len(name) >= 2 and name[0] == name[-1] and name[0] in "'\"":
        name = name[1:-1]
    return name or None
