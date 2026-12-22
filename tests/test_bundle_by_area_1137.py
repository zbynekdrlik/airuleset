"""Locks autopilot bundling by AREA and PHASE (issue 1137, owner ROZHODNUTÉ 27.10.2026).

Finding: Step 3.1 grew a unit "greedily" from ANY small open ticket and both
bundling skills required members to be "independent", so related work never
clustered and the dependent phases of one feature shipped as separate PRs
(odoo-erp: last 40 merged PRs carried <= 1 ticket each; odoo-erp 9258 shipped
in 4 PRs). The doctrine now: priority first, then grow from the seed's OWN
area; dependent phases of one feature may share a unit; a member must only not
wait on a design decision still open with the owner. Size / schema / API /
security / cross-cut ceilings stay.

Each lock is sliced to its own bullet / section, so a phrase surviving
elsewhere in the 130 KB skill cannot satisfy it.
"""

import re
from pathlib import Path
from unittest import TestCase, main

ROOT = Path(__file__).resolve().parent.parent


def _read(rel):
    return (ROOT / rel).read_text(encoding="utf-8")


def _norm(s):
    return re.sub(r"\s+", " ", s)


def _window(text, start, end):
    i = text.index(start)
    j = text.index(end, i + len(start))
    return _norm(text[i:j])


class TestBatchSkillGate(TestCase):
    SKILL = "skills/batch-issue-development/SKILL.md"

    def setUp(self):
        self.t = _read(self.SKILL)
        self.gate = _window(self.t, "#### When to bundle", "#### Working through it")
        self.phases = _window(self.t, "#### One feature is one PR", "Two exceptions")

    def test_related_means_same_area(self):
        self.assertIn("Related means the same area", self.gate)
        self.assertIn("a generic type label like `bug` is not an area", self.gate)
        self.assertIn("An unrelated small ticket is not a bundle partner", self.gate)

    def test_only_an_open_owner_decision_blocks_a_member(self):
        self.assertIn("does not wait for a decision that is still open with the owner",
                      self.gate)
        self.assertIsNone(re.search(r"\bindependent\b", self.gate))

    def test_phases_of_one_ticket_ship_in_one_pr(self):
        self.assertIn("the planned phases of one ticket", self.phases)
        self.assertIn("over the size limits the ticket gets its own single PR, still one",
                      self.phases)

    def test_split_is_at_a_ticket_boundary(self):
        self.assertIn("split into two PRs at a ticket boundary", self.gate)
        self.assertIn("gets its own PR, before or after the bundle", self.gate)

    def test_ceilings_are_kept(self):
        for kept in ("≤ 300 LoC", "≤ 600 LoC", "≤ 4 issues", "no DB schema change",
                     "no breaking change of a public API", "no change of a security boundary",
                     "no cross-cutting refactor"):
            self.assertIn(kept, self.gate, kept)


if __name__ == "__main__":
    main()
