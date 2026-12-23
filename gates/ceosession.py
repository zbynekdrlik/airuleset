"""gates.ceosession -- CEO David's confirmation from a david stream's session closes its ticket (#1537).

Owner, 23.12.2026 (odoo-erp#11636): what the CEO confirms in a stream's session, written on the ticket by the
stream, is acceptance, once gk has read the use on PROD itself. Acceptance only, nothing else. Called by
hooks/lib-discuss-close-gate.sh for an `Acceptance-cited: ... issuecomment-<id>` that is not the owner's.
"""
import json
import re
import sys

from discuss_close_guard import OWNER_LOGIN

_DATE = r"(?:[0-9]{1,2}\. ?[0-9]{1,2}\. ?20[0-9]{2}|20[0-9]{2}-[0-9]{2}-[0-9]{2})"
_NOTHING_YET = r"(?i)(?:none|nothing|no answer|pending|missing|not yet|n/a|žiadn|chýba|čaká)"
_ANSWER_RE = re.compile(r"(?i)\b(?:answers?|odpove(?:[ďd]|de))\b[^:\n]{0,40}:([^:]{1,120})")
_CEO_PARTS = (      # what the stream's record of the confirmation has to hold
    ("`CEO David, <stream> session`", re.compile(r"(?i)\bCEO David\b[^\n]{0,60}\b(?:session|rel[áa]ci|sede)")),
    ("its date (6.11.2026)", re.compile(r"(?<![0-9])" + _DATE)),
    ("the question as asked (`Question as asked: …`)",
     re.compile(r"(?i)\b(?:questions?|ot[áa]zk[ay])\b[^:\n]{0,40}:\W{0,12}\w")))
_PROD_READ_RE = re.compile(r"(?im)^[ \t*_•-]{0,12}PROD[- ]read\b[^:\n]{0,80}" + _DATE + r"[^:\n]{0,80}:[ \t*_]*(\S[^\n]{0,40})")


def _is_answer(text):
    """A word or a sign the CEO gave, not an empty quote and not "none yet"."""
    text = text.strip(" \t\n*_`|>\"„“”'‘’«».,-—")
    return bool(text) and not re.match(_NOTHING_YET, text)


def fault(issue, comment, ticket, owner=OWNER_LOGIN):
    """None when ``comment`` is that confirmation on this ``ticket`` (``owner/repo/issues/N``), or what is missing."""
    if not re.fullmatch(r"odoo-erp-stream-tokens(-[0-9]+)?\[bot\]", str((comment.get("user") or {}).get("login"))):
        return "is written by neither %s nor a stream" % owner
    if not str(comment.get("issue_url")).endswith("/" + ticket):
        return "stands on another ticket"
    if not any(str(x.get("name")).startswith("stream:david") for x in issue.get("labels") or []):
        return "is a session confirmation, which counts only on a ticket of a david stream"
    body = str(comment.get("body"))
    missing = [name for name, rx in _CEO_PARTS if not rx.search(body)]
    if not any(_is_answer(a) for a in _ANSWER_RE.findall(body)):
        missing.append("the answer verbatim (`Answer verbatim: …`)")
    if missing:
        return "does not hold " + ", ".join(missing)
    if not any((c.get("author") or {}).get("login") == owner and any(
            _is_answer(v) for v in _PROD_READ_RE.findall(str(c.get("body")))) for c in issue.get("comments") or []):
        return "needs gk's own read of the use on PROD beside it: a line `PROD read, <date>: <values>` in a gk comment"
    return None


def main():
    """The ticket's JSON and the cited comment's JSON on stdin, the ticket's name as the argument."""
    raw = sys.stdin.read()
    issue, end = json.JSONDecoder().raw_decode(raw)
    print(fault(issue, json.loads(raw[end:]), sys.argv[1]) or "")


if __name__ == "__main__":
    main()
