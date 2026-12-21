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
    HIST = ".claude/rules-reference/durable-decisions-to-tickets-history.md"  # #1461: anti-patterns moved there

    def test_module_exists_and_is_in_the_universal_profile(self):
        self.assertTrue((ROOT / self.MOD).exists())
        self.assertIn("modules/quality/durable-decisions-to-tickets.md",
                      read("profiles/universal.profile"))

    def test_deadline_is_the_moment_not_the_stop(self):
        t = read(self.MOD)
        self.assertIn("THE MOMENT It Is Made", t)
        self.assertIn("persist IN THE SAME TURN", t)
        self.assertIn("gh issue comment", t)

    def test_compaction_is_named_as_the_threat(self):
        t = read(self.MOD)
        self.assertIn("context window is DISPOSABLE", t)
        self.assertIn("Compaction fires MID-SESSION", t)

    def test_converged_plan_is_one_ticket_checklist(self):
        # #1297 (owner 10.11.2026): steps of ONE deliverable are a checklist in
        # its description; a separate deliverable is its own linked ticket.
        t = read(self.MOD)
        self.assertIn("a checklist in the description, implementation SECOND", t)
        self.assertIn("never a ticket per step", t)
        self.assertIn("`Part of #P` / `- [ ] #C`", t)
        self.assertIn("FRESH session could work it with zero conversation context", t)

    def test_continuous_self_test_present(self):
        t = read(self.MOD)
        self.assertIn("Keby sa context skompaktoval TERAZ", t)

    def test_anti_patterns_ban_conversation_only_agreements(self):
        t = read(self.MOD) + (read(self.HIST) if (ROOT / self.HIST).exists() else "")
        self.assertIn("čo sme si povedali", t)
        self.assertIn("The ticket checklist first", t)
        self.assertIn("Holding findings for the completion report", t)
        self.assertIn("all rewordings and semantic equivalents", read(self.MOD))

    def test_no_dropped_work_context_gate_points_here(self):
        self.assertIn("durable-decisions-to-tickets.md",
                      read("modules/quality/no-dropped-work.md"))

    def test_autopilot_worker_persists_decisions_per_turn(self):
        w = read("agents/autopilot-worker.md")
        self.assertIn("Decisions & findings land on the ticket THE MOMENT they happen", w)
        self.assertIn("durable-decisions-to-tickets.md", w)

    def test_work_product_goes_durable_immediately_640(self):
        # #640: scratch -> /tmp, but a work-product goes to the durable
        # sweep-safe dir the MOMENT it exists, /tmp never its only copy.
        t = read(self.MOD)
        self.assertIn("WORK-PRODUCT", t)
        self.assertIn("~/.claude/work-products/", t)
        self.assertIn("never its only copy", t)
        self.assertIn("Session SCRATCH", t)


    def test_rozhodnute_reversing_shipped_spawns_immediate_lane_912(self):
        # #912 (owner escalation 2026-09-06, odoo-erp #5718): an owner
        # ROZHODNUTÉ that reverses shipped behaviour must spawn an
        # implementation lane IMMEDIATELY — never ops-wait.
        t = read(self.MOD)
        self.assertIn("reverses shipped behaviour", t)
        self.assertIn("IMMEDIATE implementation lane", t)
        self.assertIn("never ops-wait", t)
        self.assertIn("client question may run in PARALLEL", t)
        self.assertIn("ruling is binding", t)
        # Corollary (a): Odoo task stage mirrors the LATEST ROZHODNUTÉ
        self.assertIn("LATEST ROZHODNUT", t)
        self.assertIn("Verifikacia", t)
        # Anti-pattern present
        self.assertIn("WITHOUT spawning a fix lane", read(self.MOD) + (read(self.HIST) if (ROOT / self.HIST).exists() else ""))  # moved (#1461)

    def test_rozhodnute_reversal_anti_pattern_in_anti_patterns_section_912(self):
        # The anti-pattern must live in the "Anti-patterns" section, not
        # just anywhere in the file.
        t = read(self.MOD) + (read(self.HIST) if (ROOT / self.HIST).exists() else "")
        ap_idx = t.index("#### Anti-patterns")
        tail = t[ap_idx:]
        self.assertIn("ops-wait", tail)
        self.assertIn("implement the fix IMMEDIATELY", tail)
        self.assertIn("#912", tail)


if __name__ == "__main__":
    main()
