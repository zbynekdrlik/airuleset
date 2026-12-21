"""Locks the durable-decisions policy (2026-07-09).

The user's recurring loss: findings + decisions converged in conversation are
never written to GitHub issues, the context compacts mid-session, and the
session forgets everything that was agreed ("pozabuda všetko na čo sme prišli
a čo sa rozhodol urobiť"). The rule moves the persistence deadline from
"before you stop" (no-dropped-work) to "THE MOMENT the decision/finding lands",
mandates one ticket with a checklist for converged plans (#1259), and once preferred /autopilot for
executing them ticket-by-ticket from durable state.
"""

from pathlib import Path
from unittest import TestCase, main

ROOT = Path(__file__).resolve().parent.parent


def read(rel):
    return (ROOT / rel).read_text(encoding="utf-8")


class TestDurableDecisionsRule(TestCase):
    MOD = "modules/quality/durable-decisions-to-tickets.md"

    def test_module_exists_and_is_in_the_universal_profile(self):
        self.assertTrue((ROOT / self.MOD).exists())
        self.assertIn("modules/quality/durable-decisions-to-tickets.md",
                      read("profiles/universal.profile"))


    def test_autopilot_worker_persists_decisions_per_turn(self):
        w = read("agents/autopilot-worker.md")
        self.assertIn("Decisions & findings land on the ticket THE MOMENT they happen", w)
        self.assertIn("durable-decisions-to-tickets.md", w)


if __name__ == "__main__":
    main()
