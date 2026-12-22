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

_CLAUSE_RE = re.compile(r"[,;:()·]|\.\s|\s[-–—]\s|\s(?:a|ale|and|but)\s")
_OPEN_RE = re.compile(
    r"\b(?:nie|nic|este|caka\w*|cakaj\w*|(?:ne)?bud(?:e\w*|u)|nebol\w*|nemoz\w*|nikdy|ani|kym|az|treba|ma(?:ju)? byt|po nasadeni|pri nasadeni|pripraven\w* na|(?:na)?planovan\w*|lokalne"
    r"|not|cannot|never|to be|should|nothing|yet|will|waits?|waiting|until|needs?|pending|planned|locally)\b|n't\b")
_ENDING = r"(?:y|a|e|i|o|u|eho|emu|ej|om|ou|ym|ych|ymi)?"
_WORK_RE = re.compile(
    r"\b(?:(?:hotov|opraven|implementovan|nasaden|zmergovan|zmergnut|zlucen|odovzdan)" + _ENDING
    + r"|zmerg(?:ol|la|lo|li|oval\w*)|merged|(?:re)?deployed|fixed(?! ip)|implemented|shipped|handed[ -]?off)\b")
_CLOSED_RE = re.compile(
    r"\b(?:(?:zavret|uzavret|vyriesen|dokoncen)" + _ENDING + r"|nasadenie|oprava|closed|resolved|fix)\b")
# a version needs its `v` or the word, else a date or an address reads as one
_LIVE_RE = re.compile(r"\bprod(?:uction|ukci\w*)?\b|\bv\d+\.\d+\.\d+|\b(?:verzi\w+|version) v?\d+\.\d+")


def _fold(text):
    text = unicodedata.normalize("NFD", text.lower().replace("’", "'"))
    return "".join(c for c in text if not unicodedata.combining(c))


def claims_work(line):
    """True when `line` names a ticket and says that work on it was delivered."""
    text = _fold(line)
    if not re.search(r"#\d", text):
        return False
    said, was_open = [], False
    for c in _CLAUSE_RE.split(text):
        # a clause with no ticket of its own shares the "not" before it
        was_open = bool(_OPEN_RE.search(c)) or (was_open and not re.search(r"#\d", c))
        if not was_open:
            said.append(c)
    if any(_WORK_RE.search(c) for c in said):
        return True
    if any(_CLOSED_RE.search(c) and _LIVE_RE.search(c) for c in said):
        return True
    return any("dokoncen" in c for c in said) and any(_LIVE_RE.search(c) for c in said)


if __name__ == "__main__":
    sys.exit(3 if claims_work(sys.stdin.buffer.read().decode("utf-8", "replace")) else 0)
