"""gates.answerplace -- the owner answers in the chat, never on a ticket (#1531).

Owner, 22.12.2026: a session asked him "Potvrdíš v úlohe https://github.com/… že …?".
He answers with one digit in the chat; writing it on the ticket is Claude's work.
Refused is a message that asks him to write, answer, confirm or approve ON a ticket,
an issue or a GitHub comment. What passes, because it sends him nowhere:

- text for somebody else: quotes, block quotes, code ("napíš mu „pozri ticket 5“");
- the ticket as the topic ("schváliš text do úlohy Sieťka?", "potvrdíš, že v #5 …?");
- Claude's own writing ("zapíšem to na ticket", "tvoju odpoveď som zapísal na #5");
- a step GitHub itself needs ("potvrď prihlásenie na GitHube").

`python3 -P -m gates.answerplace <file of this session>`, the Stop payload on stdin. Exit 2
with the reason on stderr refuses; any error lets go. The same words are refused at most
three times in a session, so a question that has to be repeated never wedges.
"""
import json
import re
import sys

from gates import read_payload

_LINK_RE = re.compile(r"\[([^\[\]\n]{0,300})\]\(https?://[^\s()]{0,600}\)")
_QUOTED_RE = re.compile(r"```[\s\S]*?(?:```|\Z)|`[^`\n]*`|^[ \t]*>[^\n]*$|„[^„“”\"\n]{0,600}[“”\"]"
                        r"|\"[^\"\n]{0,600}\"|“[^“”\n]{0,600}”", re.M)
# "na #12" names the topic ("odpovedz na #12"), "na tickete" the place
_NAMED = r"(?:\w+\s+)?(?:tiket|ticket|issue)\w*"
_PLACE = (r"\s+(?:na\s+" + _NAMED + r"|(?:v|vo|do|pod)\s+(?:" + _NAMED + r"|úloh\w+\s+(?:\w+\s+)?(?:[\w./-]*#\d|https://github)"
          r"|https://github\.com/\S+/(?:issues|pull)/|[\w./-]*#\d))")
# only words that carry no other object or person: "schváľ text v tickete" asks about the text
_SMALL = r"(?:,?\s+prosím,?|\s+(?:sa|to|toto|ho|ju|ich|mi|nám|priamo|len|ešte|teraz|aj|tam))"
_NOTE = r"(?:" + _SMALL + r"|\s+(?:áno|krátk\w+|jednu|vetu|svoj\w*|komentár\w*|poznámku|odpoveď|rozhodnutie|súhlas|potvrdenie))"
_WRITE = (r"(?:(?:na|od|do|za|v)píš(?:eš|te)?|odpovedz(?:te)?|odpovieš|(?:o|za)komentuj(?:eš|te)?|daj(?:te)?\s+vedieť"
          r"|pridaj(?:te)?|pridáš)")
_AGREE = r"(?:potvr(?:ď(?:te)?|díš)|schvá(?:ľ(?:te)?|liš)|odsúhlas(?:íš|te)?|vyjadri(?:š|te)?)"
_ANSWER = r"(?:komentár\w*|potvrdeni\w+|odpove[dď]\w*|súhlas\w*|schváleni\w+|vyjadreni\w+)"
_RES = [re.compile(p, re.I) for p in (
    r"\b" + _WRITE + _NOTE + "{0,4}" + _PLACE,
    r"\b" + _AGREE + _SMALL + "{0,3}" + _PLACE,
    r"(?:^|(?<=\s))" + _PLACE[3:] + r"[^\s,.;:!?—–]*(?:\s+[\w./-]*#\d+)?" + _SMALL + r"{0,3}\s+(?:" + _WRITE + "|" + _AGREE + r")\b",
    r"\b(?:musíš|môžeš|máš|stačí)" + _SMALL + r"{0,3}\s+(?:(?:(?:na|od|do|za)písať|odpovedať|okomentovať)" + _NOTE
    + r"{0,4}|(?:potvrdiť|schváliť)" + _SMALL + "{0,3})" + _PLACE,
    r"\b(?:potrebuj\w+|treba|chýba|čak\w+\s+na|závis\w+\s+od)\s+tvoj\w*\s+" + _ANSWER + _SMALL + "{0,2}" + _PLACE,
    r"\b(?:napíš|napíšeš|daj|dáš|pridaj|pridáš)" + _NOTE + r"{0,3}\s+(?:na|do)\s+github\w*",
)]
MAX_SAME = 3


def sends_to_ticket(message):
    """The words that send the owner to a ticket, or None."""
    text = _QUOTED_RE.sub(" ", _LINK_RE.sub(r"\1", message)).replace("*", "")
    for line in text.splitlines():
        for rx in _RES:
            hit = rx.search(line)
            if hit:
                return hit.group(0).strip()
    return None


def refused_enough(found, path):
    """Counts the refusals of these words in this session's file; True after `MAX_SAME`."""
    with open(path, "a+", encoding="utf-8") as fh:
        fh.seek(0)
        if fh.read().splitlines().count(found) >= MAX_SAME:
            return True
        fh.write(found + "\n")
    return False


def main():
    try:
        found = sends_to_ticket(json.loads(read_payload()).get("last_assistant_message") or "")
        if found and refused_enough(found, sys.argv[1]):
            return 0
    except Exception as e:  # noqa: BLE001 -- a check that cannot read must not stop the turn
        print("answerplace: %r" % e, file=sys.stderr)
        return 0
    if not found:
        return 0
    print("Posielaš ownera písať na ticket („%s“). Owner odpovedá len tu v chate, na ticket jeho odpoveď zapíšeš "
          "ty, jeho slovami. Polož mu to ako otázku s možnosťami, na ktorú stačí číslo. Ak rozhodnutie potrebuje "
          "iný projekt, pýta sa ho ten projekt vo svojej session, nie ty: tvoj ticket naň čaká (`Waiting-on:`) (#1531)."
          % found[:160], file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
