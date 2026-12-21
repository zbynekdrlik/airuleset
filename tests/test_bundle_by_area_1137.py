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
        self.gate = _window(self.t, "#### Bundling gate", "**Cumulative ceiling")
        self.model = _window(self.t, "#### The model", "#### Bundling gate")

    def test_related_means_same_area(self):
        self.assertIn("Related = the same AREA", self.model)
        self.assertIn("a generic type label like `bug` is not an area", self.model)
        self.assertIn("an unrelated small issue is not a bundle partner", self.model)

    def test_dependent_phases_replace_independence(self):
        self.assertIn("No issue waits on a design decision still open with the owner",
                      self.gate)
        self.assertIn("dependent PHASES of one feature / ticket family may share the PR",
                      self.gate)
        self.assertIn("never one PR per phase", self.gate)
        self.assertIn("over the ceilings that ticket gets its OWN single PR", self.gate)
        self.assertIn("only the rare Acceptable splits below may separate them", self.gate)

    def test_ceiling_split_is_at_a_ticket_boundary(self):
        ceiling = _window(self.t, "**Cumulative ceiling", "\n")
        self.assertIn("splits into two PRs at a ticket boundary (one ticket's phases never split)",
                      ceiling)
        self.assertNotIn("Issues are independent", self.t)
        self.assertIsNone(re.search(r"\bindependent\b", self.gate))

    def test_split_order_is_the_agents_call(self):
        split = _window(self.t, "If ANY selected issue fails the gate", "\n")
        self.assertIn("(agent's choice)", split)
        self.assertNotIn("AskUserQuestion", split)

    def test_ceilings_are_kept(self):
        for kept in ("≤ 300 LoC", "No DB schema change", "No public API breaking change",
                     "No security boundary modification", "No cross-cutting refactor"):
            self.assertIn(kept, self.gate, kept)


if __name__ == "__main__":
    main()
