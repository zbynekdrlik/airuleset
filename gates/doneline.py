"""gates.doneline — does a final `✅ DONE:` line claim delivered work? (#1461)

`hooks/stop-check-prose-violations.sh` asks for the full Work Complete report
when a DONE line names a ticket and claims work without a PR address (the
hand-off boxes have none). A word list alone refused plain statuses: "zavretý",
"čaká na nasadenie", "ešte nie je nasadené". So the line is read clause by
clause: a clause that says not, not yet, waiting or planned claims nothing.

Work is claimed by a word for it (hotové, opravené, nasadené, zmergované,
odovzdané, merged, deployed ...), or by a closed ticket or a deployment beside
PROD or a version. "Closed" alone is a ticket's state.

CLI: the line on stdin; exit 3 = claims work, 0 = does not. Any other code is a
failure of the check, which the hook never turns into an accusation.
"""
import re
import sys
import unicodedata

_CLAUSE_RE = re.compile(r"[,;:]|\s[-–—]\s|\s(?:a|ale|kym|and|but)\s")
_OPEN_RE = re.compile(
    r"\b(?:nie|nic|este|caka\w*|cakaj\w*|bud(?:e|u|eme)|az|treba|planovan\w*|lokalne"
    r"|not|nothing|yet|will|waits?|waiting|until|needs?|pending|planned|locally)\b|n't\b")
_ENDING = r"(?:y|a|e|i|o|u|eho|emu|ej|om|ou|ym|ych|ymi)?"
_WORK_RE = re.compile(
    r"\b(?:(?:hotov|opraven|implementovan|nasaden|zmergovan|zmergnut|zlucen|odovzdan)" + _ENDING
    + r"|zmerg(?:ol|la|lo|li|oval\w*)|merged|deployed|fixed(?! ip)|implemented|shipped|handed[ -]?off)\b")
_CLOSED_RE = re.compile(
    r"\b(?:(?:zavret|uzavret|vyriesen|dokoncen)" + _ENDING + r"|nasadenie|oprava|closed|resolved|fix)\b")
# a version needs its `v` or the word, else a date or an address reads as one
_LIVE_RE = re.compile(r"\bprod\b|\bv\d+\.\d+\.\d+|\b(?:verzi\w+|version) v?\d+\.\d+")


def _fold(text):
    text = unicodedata.normalize("NFD", text.lower())
    return "".join(c for c in text if not unicodedata.combining(c))


def claims_work(line):
    """True when `line` names a ticket and says that work on it was delivered."""
    text = _fold(line)
    if not re.search(r"#\d", text):
        return False
    said = [c for c in _CLAUSE_RE.split(text) if not _OPEN_RE.search(c)]
    if any(_WORK_RE.search(c) for c in said):
        return True
    return any(_CLOSED_RE.search(c) for c in said) and any(_LIVE_RE.search(c) for c in said)


if __name__ == "__main__":
    sys.exit(3 if claims_work(sys.stdin.buffer.read().decode("utf-8", "replace")) else 0)
