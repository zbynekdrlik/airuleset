"""gates.answerplace -- the owner answers in the chat, never on a ticket (#1531).

Owner, 22.12.2026: a session asked him "Potvrdíš v úlohe https://github.com/… že …?".
He answers with one digit in the chat; writing it on the ticket is Claude's work.
Refused is a message that asks him to write, answer, confirm or approve ON a ticket,
an issue or a GitHub comment. What passes, because it sends him nowhere:

- text for somebody else: quotes, block quotes, code, the polite plural, words behind a
  colon ("napíš mu: potvrď to v #5"), an answer to a third party's ticket;
- the ticket as the topic ("schváliš text do úlohy Sieťka?", "cenu v #5 potvrdíš číslom");
- Claude's own writing ("zapíšem to na ticket", "tvoju odpoveď som zapísal na #5");
- a step GitHub itself needs ("potvrď prihlásenie na GitHube").

The patterns prefer a miss to a wrong refusal; `user-questions-slovak.md` holds the rule.

`python3 -P -m gates.answerplace <file of this session>`, the Stop payload on stdin. Exit 2
with the reason on stderr refuses; any error lets go. The same words are refused at most
three times in a session, so a question that has to be repeated never wedges.
"""
import json
import re
import sys

from gates import read_payload

_LINK_RE = re.compile(r"\[([^\[\]\n]{0,300})\]\(https?://[^\s()]{0,600}\)")
_ASIDE_RE = re.compile(r"```[\s\S]*?(?:```|\Z)|^[ \t]*>[^\n]*$|❓[ \t*]*(?:NEEDS YOU|ASKED)[ \t*]*:", re.M | re.I)
_QUOTED_RE = re.compile(r"`[^`\n]*`|„[^„“”\"\n]{0,600}[“”\"]|\"[^\"\n]{0,600}\"|“[^“”\n]{0,600}”")
_QUOTE = "⟦q⟧"          # stands for a quote: an object of its own, or the words to write
# A place is a ticket of ours: "na ticket Hetznera" and "na ich ticket" are somebody else's,
# "na #12" is the topic of an answer.
_NAMED = r"(?:tiket|ticket|issue)(?:u|e|y|i|om|och|s)?\b(?!\s+(?:č\.|(?-i:[A-ZČĎĽŠŤŽÁÉÍÓÚ])))"
_NUM = r"[\w./-]*#\d+"
_URL = r"https://github\.com/[^\s/]+/[^\s/]+/(?:issues|pull)/\d+"
_IN = r"(?:v|vo|do|pod)\s+(?:" + _NAMED + r"(?:\s+" + _NUM + r")?|úloh\w+\s+(?:" + _NUM + "|" + _URL + ")|" + _URL + "|" + _NUM + ")"
_AT = r"(?:na\s+(?:" + _NAMED + r"(?:\s+" + _NUM + ")?|" + _URL + ")|" + _IN + ")"
_PLACE = r"\s+" + _AT
# Only words without an object of their own: "schváľ text v tickete" asks about the text.
_SMALL = r"(?:,?\s+prosím,?|\s+(?:sa|to|toto|mi|nám|priamo|len|ešte|teraz|aj|tam))"
_NOTE = (r"(?:" + _SMALL + r"|\s+(?:áno|číslom|krátk\w+|jednu|vetu|svoj\w*|komentár\w*|poznámku|odpoveď|rozhodnutie|súhlas"
         r"|potvrdenie|" + _QUOTE + "))")
_WRITE = r"(?:(?:na|od|do|za|v)píš(?:eš)?|odpovedz|odpovieš|(?:o|za)komentuj(?:eš)?|daj" + _SMALL + r"{0,2}\s+vedieť)"
_AGREE = r"(?:potvr(?:ď|díš)|schvá(?:ľ|liš)|odsúhlas(?:íš)?|vyjadri[šť]?)"
_ANSWER = r"(?:komentár\w*|potvrdeni\w+|odpove[dď]\w*|súhlas\w*|schváleni\w+|vyjadreni\w+|rozhodnuti\w+)"
_START = r"(?:^|[.!?]\s)\W{0,6}"
_RES = [re.compile(p, re.I) for p in (
    r"(?<!:\s)\b" + _WRITE + _NOTE + "{0,4}" + _PLACE,
    r"(?<!:\s)\b" + _AGREE + _SMALL + "{0,3}" + _PLACE,
    _START + _AT + _SMALL + r"{0,3}\s+(?:" + _WRITE + "|" + _AGREE + r")\b",
    r"(?:\b(?:musíš|môžeš|máš|stačí\s+ti)|" + _START + "stačí)" + _SMALL + r"{0,3}\s+(?:(?:(?:na|od|do|za)písať|odpovedať|okomentovať)"
    + _NOTE + r"{0,4}|(?:potvrdiť|schváliť)" + _SMALL + "{0,3})" + _PLACE,
    r"\baby\s+si" + _SMALL + r"{0,3}\s+(?:potvrdil|schválil|(?:na|od|do|za)písal|odpovedal)" + _NOTE + "{0,3}" + _PLACE,
    r"\b(?:(?:potrebuj\w+|treba|chýba|čak\w+\s+na|závis\w+\s+od)\s+tvoj\w*|prosím\s+o)\s+" + _ANSWER + _SMALL + "{0,2}" + _PLACE,
    r"\b(?:napíš(?:eš)?|nechaj|nechaš|necháš|pridaj|pridáš|daj|dáš)" + _SMALL + r"{0,3}\s+(?:komentár\w*|poznámk\w+)(?:\s+na\s+github\w*|" + _PLACE + ")",
    r"\botvor(?:íš)?\s+(?:" + _NAMED + r"(?:\s+" + _NUM + ")?|" + _URL + r")\s+a\s+(?:" + _WRITE + "|" + _AGREE + r")\b",
)]
MAX_SAME = 3
MAX_LINE = 4000         # a longer line is no sentence, and it keeps the time of a stop bounded


def sends_to_ticket(message):
    """The words that send the owner to a ticket, or None."""
    text = _LINK_RE.sub(r"\1", _ASIDE_RE.sub("", message))
    text = _QUOTED_RE.sub(_QUOTE, text).replace("*", "")
    for line in text.splitlines():
        for rx in _RES:
            hit = rx.search(line[:MAX_LINE])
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
          "iný projekt, pýta sa ho ten projekt vo svojej session, nie ty: tvoj ticket naň čaká (`Waiting-on:`). Text pre niekoho iného daj do citátu (#1531)."
          % found[:160], file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
