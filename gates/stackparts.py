"""gates.stackparts -- a design in a house-stack project says what it takes from
the shared stacks (#1651).

The owner had to tell every project again that a part two projects need is
written in a stack. `Shared-benefit:` took any sentence, and half of the
designs did not name a stack at all. So in a project whose registry `stack` is
`house` the line `Stack parts:` takes its place; it has to name a part of
`rules/stack-parts.md` or a stack, also when nothing is taken. The list itself
is brought into the session by the injector.

Run as a module it is the check of the owner's side, called by
`hooks/stop-check-question-quality.sh`: a question that puts a design before
them has the line `Spoločné časti:`. Exit 0 = fine or not ours, 2 = missing
(the reason on stdout), anything else = a fault, and the hook lets it pass.
"""
import argparse
import os
import re
import sys

from cli_stack_parts import LIST_FILE, STACKS, part_names
from cli_stack_scope import HOUSE, REGISTRY_FILENAME, load_rows, stack_for
from gates.design.classifiers import classify_shared_benefit

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REGISTRY = os.path.join(ROOT, REGISTRY_FILENAME)
LINE = "Stack parts:"
OWNER_LINE = "Spoločné časti:"
# a refusal for the missing line is kept under its own name, so that a later comment on
# the ticket does not wipe it (gates/commitdesign.py reads it)
REFUSED = "design-parts"

_LABEL = r"^[\s>*#`\d.)-]*%s[*`]*\s*(?::[*`]*(?P<val>.*)|$)"
_LINE_RX = re.compile(_LABEL % r"Stack[ _-]?parts", re.I)
_OWNER_RX = re.compile(_LABEL % r"Spolo(?:č|c)n(?:é|e) (?:č|c)asti", re.I)
# another labelled line ends the value; `taken:` and the other two words of the form do not,
# nor does a label inside the list (`- from wstack: …`) or an indented line
_OTHER_LABEL = re.compile(r"^\W*(?!taken\b|new\b|at home\b)[^\W\d][\w /-]{2,30}\**:", re.I)
_INSIDE = re.compile(r"^(?:\s|[-•|]|\*(?!\*)|\d+[.)])")
_STACK_RX = re.compile(r"\b(?:%s|dsync)" % "|".join(STACKS), re.I)
_WORD = re.compile(r"[\w-]+")
# a design put before the owner: the question speaks of one, or the head says it is ready
_DESIGN = r"(?:\bn[áa]vrh(?!uj|n|ol|ova)\w*\b(?! (?:odpoved|spr[áa]v|text|mail|e-mail|list|zmluv|faktúr))|\bdizajn|\bdesign)"
_ASKED_RX = re.compile(_DESIGN, re.I)
_READY_RX = re.compile(r"^\W*Ot[áa]zka\b.{0,500}?" + _DESIGN + r"[^.?!]{0,120}?\b(?:hotov|pripraven|na schválenie)", re.I)

_THREE = ("taken (its name), new and into which stack it goes, or at home because no other project has or needs it. "
          "Example: `Stack parts: taken: wstack-page, wstack-look; new in vstack: films and letters, wall-songs has "
          "them today; at home: the scenes of this wall, no other project has or needs them`")
MISSING = ("`Stack parts:` line missing (it replaces `Shared-benefit:` here, this project is on the house stack). "
           "Read ~/.claude/" + LIST_FILE + ", then say for each part: " + _THREE)
NAMELESS = ("`Stack parts:` names no part and no stack. Read ~/.claude/" + LIST_FILE + " and name what you take, or, "
            "when nothing is taken, the stack you looked in. For each part: " + _THREE)
OWNER_MISSING = (
    "This question puts a design before the owner of a house-stack project, and no line `" + OWNER_LINE + "` says what "
    "comes from the shared stacks. They want to see it without asking: add one line in plain Slovak between the briefing "
    "and the options, with the stacks by name, e.g. `Spoločné časti: stránka a ikona z wstack; filmy a písmo idú nové do "
    "vstack, dnes ich má wall-songs; doma ostávajú len scény tejto steny, iný projekt ich nepotrebuje.` Then send the "
    "whole question again. When it is about something else than a design of this project, one short line that says so "
    "with the name of a stack is enough.")


def house_project(cwd, slug=None, registry=REGISTRY):
    """Is the design's project registered with the house stack? `slug` (gh -R) wins
    over the checkout. A repo nobody registered, or an unreadable registry, says
    no: the old line is then asked for."""
    name = (slug or "").rstrip("/").rsplit("/", 1)[-1].lower()
    if name:
        for r in load_rows(registry) or ():
            if name in (str(r.get("name") or "").lower(), str(r.get("github_repo") or "").rsplit("/", 1)[-1].lower()):
                return str(r.get("stack") or HOUSE) == HOUSE
        return False
    project, stack = stack_for(cwd or os.getcwd(), registry)
    return bool(project) and stack == HOUSE


def _value(text, label_rx):
    """What a labelled line says: the rest of it and the lines under it up to a blank one or
    another label; one blank line is skipped when the label stands alone. None without it."""
    lines = (text or "").splitlines()
    for i, line in enumerate(lines):
        m = label_rx.match(line)
        if not m:
            continue
        out = [(m.group("val") or "").strip()]
        rest = lines[i + 1:]
        if not out[0] and rest and not rest[0].strip():
            rest = rest[1:]
        for nxt in rest:
            if not nxt.strip() or "❓" in nxt or (_OTHER_LABEL.match(nxt) and not _INSIDE.match(nxt)):
                break
            out.append(nxt)
        return "\n".join(out).strip(" *`\n")
    return None


def line_value(body):
    return _value(body, _LINE_RX)


def _known_parts():
    try:
        with open(os.path.join(ROOT, LIST_FILE), encoding="utf-8") as fh:
            return part_names(fh.read())
    except OSError:
        return set()


def names_a_part(text, parts=None):
    parts = _known_parts() if parts is None else parts
    text = (text or "").replace("_", "-")
    return bool(_STACK_RX.search(text) or parts & set(_WORD.findall(text)))


def classify(body, house, trivial, parts=None):
    """(ok, reason) for the line that says where the parts of a design belong.
    Outside the house stack it is `Shared-benefit:` as ever; a trivial fix may
    carry either."""
    if not house:
        return classify_shared_benefit(body)
    val = line_value(body)
    if val is None:
        return classify_shared_benefit(body) if trivial else (False, MISSING)
    return (True, "ok") if names_a_part(val, parts) else (False, NAMELESS)


def owner_line_missing(message):
    """A question that puts a design before the owner, without the line that names the stacks."""
    lines = (message or "").splitlines()
    questions = [ln.partition("❓")[2] for ln in lines if "❓" in ln]
    asked = any(map(_ASKED_RX.search, questions)) or questions and any(map(_READY_RX.match, lines))
    return bool(asked) and not names_a_part(_value(message, _OWNER_RX))


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--cwd", default="")
    args = ap.parse_args(argv)
    if owner_line_missing(sys.stdin.read()) and house_project(args.cwd):
        print(OWNER_MISSING)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
