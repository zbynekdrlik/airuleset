"""gates.stackparts -- a design in a house-stack project says what it takes from
the shared stacks (#1651).

The owner had to tell every project again that a part two projects need is
written in a stack. `Shared-benefit:` took any sentence, and half of the
designs did not name a stack at all. So in a project whose registry `stack` is
`house` the line `Stack parts:` takes its place; it has to name a part of
`rules/stack-parts.md` or a stack, also when nothing is taken ("no stack has
it" says which one was looked in). The list itself is brought into the session
by the injector.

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

_LINE_RX = re.compile(r"^[ \t>*#-]*\**[ \t]*Stack[ -]?parts\**[ \t]*:\**(?P<val>.*)$", re.I)
_OWNER_RX = re.compile(r"(?im)^[ \t>*•-]*\**[ \t]*Spolo(?:č|c)n(?:é|e) (?:č|c)asti\**[ \t]*:\**[ \t]*(?P<val>\S.*)$")
# a list item or an indented line goes on with the line above it
_GOES_ON = re.compile(r"^(?:\s*(?:[-*•|]|\d+[.)])\s|[ \t]+\S)")
_STACK_RX = re.compile(r"\b(?:%s|dsync)\b" % "|".join(STACKS), re.I)
_WORD = re.compile(r"[\w-]+")
_DESIGN_RX = re.compile(r"n[áa]vrh|dizajn|design|architekt|špecifik", re.I)

MISSING = ("`Stack parts:` line missing (it replaces `Shared-benefit:` here, this project is on the house stack). "
           "Read ~/devel/airuleset/" + LIST_FILE + ", then say for each part: taken (its name), new and into which "
           "stack it goes, or at home and which stack you looked in. Example: `Stack parts: taken: wstack-page, "
           "av-ndi; new in vstack: layers on the card, wall-songs needs them too; at home: the scenes of this wall, "
           "no stack has them`")
NAMELESS = ("`Stack parts:` names no part and no stack. Name what you take from ~/devel/airuleset/" + LIST_FILE
            + ", or, when nothing is taken, the stack you looked in and why the part stays at home")
OWNER_MISSING = (
    "This question puts a design before the owner of a house-stack project without the line `" + OWNER_LINE + "`. "
    "They want to see it without asking: add one line in plain Slovak between the briefing and the options that says "
    "what is taken from which stack, what new part goes into which stack, and what stays in the project and why, e.g. "
    "`Spoločné časti: stránka a ikona z wstack, NDI z vstack; filmy a písmo idú nové do vstack, budú ich mať aj "
    "wall-songs; doma ostávajú len scény tejto steny.` Then send the whole question again.")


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


def line_value(body):
    """What the line says, with the list under it; None without the line."""
    lines = (body or "").splitlines()
    for i, line in enumerate(lines):
        m = _LINE_RX.match(line)
        if not m:
            continue
        out = [m.group("val")]
        for nxt in lines[i + 1:]:
            if nxt.strip() and not _GOES_ON.match(nxt):
                break
            out.append(nxt)
        return "\n".join(out).strip(" *\n")
    return None


def _known_parts():
    try:
        with open(os.path.join(ROOT, LIST_FILE), encoding="utf-8") as fh:
            return part_names(fh.read())
    except OSError:
        return set()


def names_a_part(text, parts=None):
    parts = _known_parts() if parts is None else parts
    return bool(_STACK_RX.search(text or "") or parts & set(_WORD.findall(text or "")))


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
    """A `❓` line that asks about a design, in a message without the owner's line."""
    asked = [ln for ln in (message or "").splitlines() if "❓" in ln and _DESIGN_RX.search(ln)]
    return bool(asked) and not _OWNER_RX.search(message)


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
