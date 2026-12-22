"""gates.answerplace -- the owner answers in the chat, never on a ticket (#1531).

Owner, 22.12.2026: a session asked him "Potvrdíš v úlohe https://github.com/… že …?".
He answers with one digit in the chat; writing it on the ticket is Claude's work.
Refused is a message that asks him to write, answer, confirm or approve ON a ticket,
an issue or a GitHub comment. What passes, because it sends him nowhere:

- text for somebody else: quotes, block quotes, code ("napíš mu „pozri ticket 5“");
- the ticket as the topic ("schváliš text do úlohy Sieťka?", "potvrdíš, že v #5 …?");
- Claude's own writing ("zapíšem to na ticket", "tvoju odpoveď som zapísal na #5");
- a step GitHub itself needs ("potvrď prihlásenie na GitHube").

`python3 -P -m gates.answerplace`, the Stop payload on stdin. Exit 2 with the reason on
stderr refuses; any error lets go. The hook owns the limit of three refusals.
"""
import json
import re
import sys

from gates import read_payload

_QUOTED_RE = re.compile(r"```.*?(?:```|\Z)|`[^`\n]*`|^[ \t]*>.*$|„[^“”\"\n]*[“”\"]|\"[^\"\n]*\"|“[^”\n]*”", re.S | re.M)
_TICKET = (r"(?:\w+\s+)?(?:(?:tiket|ticket|issue)\w*|úloh\w+\s+(?:\w+\s+)?(?:[\w./-]*#\d|https://github)"
           r"|https://github\.com/\S+/(?:issues|pull)/|[\w./-]*#\d)")
_AT = r"\s+(?:v|vo|na|do|pod|pri|ku?)\s+"
_WRITE = r"(?:(?:na|od|do|za|v)píš(?:eš|te)?|odpovedz(?:te)?|odpovieš|(?:o|za)komentuj(?:eš|te)?)"
_AGREE = r"(?:potvr(?:ď(?:te)?|díš)|schvá(?:ľ(?:te)?|liš)|odsúhlas(?:íš|te)?|vyjadri(?:š|te)?)"
_WORD = r"(?:\s+(?!(?:a|alebo|že|či|aby|ak|keď|čo|ako|potom|ktor\w+)\b)[^\s.,:;!?()]+)"
_SMALL = r"(?:\s+(?:sa|to|toto|ho|ju|ich|mi|mu|jej|im|prosím|priamo|len|ešte|teraz|aj))"
_ANSWER = r"(?:komentár\w*|potvrdeni\w+|odpove[dď]\w*|súhlas\w*|schváleni\w+|vyjadreni\w+)"
_RES = [re.compile(p, re.I) for p in (
    r"\b" + _WRITE + _WORD + "{0,4}?" + _AT + _TICKET,
    r"\b" + _AGREE + _SMALL + "{0,3}" + _AT + _TICKET,
    r"\b(?:v|na|do|pod)\s+" + _TICKET + r"[^\s,.;:!?]*" + _SMALL + r"{0,3}\s+(?:" + _WRITE + "|" + _AGREE + r")\b",
    r"\b(?:musíš|môžeš|máš|stačí|prosím)" + _WORD + r"{0,3}?\s+(?:(?:na|od|do|za)písať|odpovedať|potvrdiť|schváliť|okomentovať)"
    + _WORD + "{0,2}?" + _AT + _TICKET,
    r"\b(?:potrebuj\w+|treba|chýba|čak\w+\s+na|závis\w+\s+od)\s+tvoj\w*\s+" + _ANSWER + _AT + _TICKET,
    r"\b(?:pridaj|pridáš|napíš|napíšeš|daj|dáš)" + _WORD + r"{0,2}?\s+komentár\w*" + _AT + r"(?:github\w*|" + _TICKET + ")",
)]


def sends_to_ticket(message):
    """The words that send the owner to a ticket, or None."""
    text = _QUOTED_RE.sub(" ", message).replace("*", "")
    for line in text.splitlines():
        for rx in _RES:
            hit = rx.search(line)
            if hit:
                return hit.group(0).strip()
    return None


def main():
    try:
        found = sends_to_ticket(json.loads(read_payload()).get("last_assistant_message") or "")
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
