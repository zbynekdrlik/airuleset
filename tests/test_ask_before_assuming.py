"""Locks the ownership-gate hardening (2026-07-01).

Incident: Claude designed a "true latency" number (#512), found its own real
TVs don't expose `estimatedPlayoutTimestamp`, and asked the user to pick between
three technical ways to compute it — framing a self-invented technical obstacle
as a "genuine design decision". The user, furious: *"toto je technická vec, TY si
ju vymyslel, TY ju vyrieš... mňa s tým neotravuj!!!"* (same class as the QR-corner
incident). The rule now states: an obstacle in something YOU designed is YOURS to
SOLVE (investigate → best graceful solution), or PROVE unsolvable with evidence —
never a menu of technical workarounds, never relabelled a "design decision".
"""

from pathlib import Path
from unittest import TestCase, main

ROOT = Path(__file__).resolve().parent.parent


def read(rel):
    return (ROOT / rel).read_text(encoding="utf-8")


# #859 batch 4a: stub + companion = the full governance text
def _full_aba():
    return read("modules/core/ask-before-assuming.md") + "\n" + read(
        "skills/ask-before-assuming-deep/DEEP.md")


class TestOwnershipGateSelfInvented(TestCase):
    def test_self_invented_obstacle_is_yours_to_solve(self):
        t = _full_aba()
        self.assertIn(
            "obstacle in something you designed yourself is yours to solve", t)
        # The escalation the user demanded: solve, or prove unsolvable with evidence.
        self.assertIn("cannot be solved, tell the owner so with the evidence", t)
        # No workaround menus.
        self.assertIn("menu of technical workarounds", t)


if __name__ == "__main__":
    main()
