"""#1522 (owner 22.12.2026: "autopilot goal by nemal byt achieved dokial U W tiez
nie je 0"): the armed goal of every variant holds until I, U and W are all 0.
On 22.12.2026 dstack's loop ended as achieved with 16 waiting tickets.
"""
import json
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import goal_registry as gr  # noqa: E402
from watchdog import goal as wgoal  # noqa: E402

WAITER = "`python3 ~/devel/airuleset/airuleset.py stream-wait`"
LEFT = "`python3 ~/devel/airuleset/airuleset.py stream-wait --left`"


def variants(authority=None):
    return [((a, r), gr.render_goal_line(a, r)) for a, r in gr.variant_specs()
            if authority in (None, a)]


class EveryVariant(unittest.TestCase):
    def test_an_open_question_is_not_an_end(self):
        for key, line in variants():
            self.assertIn("AN OPEN QUESTION IS NOT AN END", line, key)
            self.assertIn("`❓ NEEDS YOU:`", line, key)
            for old in ("BLOCKED ON MY ANSWER", "NEVER continue me past", "EITHER holds",
                        "Also stop for", "never blocks 🏁", "(A)", "(B)"):
                self.assertNotIn(old, line, (key, old))

    def test_one_background_waiter_while_it_waits(self):
        for key, line in variants():
            self.assertIn("exactly ONE background " + WAITER, line, key)
            self.assertIn("relaunch it if gone", line, key)

    def test_what_only_the_owner_can_settle_is_a_question(self):
        for key, line in variants():
            self.assertIn("genuinely-irreversible", line, key)
            self.assertIn("is a question to me", line, key)

    def test_every_variant_still_arms(self):
        self.assertEqual(gr.variant_check(), [])


class FullProof(unittest.TestCase):
    def test_the_proof_is_all_three_counts(self):
        for key, line in variants("full"):
            self.assertIn(LEFT, line, key)
            self.assertIn("`I=0 U=0 W=0`", line, key)

    def test_waiting_tickets_are_never_called_parked(self):
        for key, line in variants("full"):
            self.assertNotIn("is parked", line, key)
            self.assertIn("core-quals --waiting", line, key)

    def test_the_daily_push_is_named(self):
        for key, line in variants("full"):
            self.assertIn("daily push", line, key)


class Recognition(unittest.TestCase):
    """A loop armed before this change is still ours, and so is its text left in a box."""

    def test_the_previous_release_is_stale_not_foreign(self):
        previous = json.loads((ROOT / "goal_lines_previous.json").read_text(encoding="utf-8"))
        self.assertEqual(len(previous), len(gr.variant_specs()))
        listed = gr.all_goal_line_variants()
        for key, old in previous.items():
            authority, role = key.split("/")
            now = gr.render_goal_line(authority, None if role == "-" else role)
            self.assertEqual(wgoal._classify_armed_condition(old, now), "stale", key)
            self.assertEqual(wgoal._classify_armed_condition(now, now), "current", key)
            self.assertIn(old, listed, key)

    def test_a_goal_typed_by_hand_stays_foreign(self):
        self.assertEqual(wgoal._classify_armed_condition(
            "/goal all tests pass", gr.render("full")), "foreign")

    def test_what_main_ships_today_is_listed(self):
        for ref in ("origin/main", "main"):
            r = subprocess.run(["git", "-C", str(ROOT), "show", ref + ":skills/autopilot/SKILL.md"],
                               capture_output=True, text=True, timeout=30)
            if r.returncode == 0:
                break
        shipped = gr.shipped_lines(r.stdout)
        self.assertEqual(set(shipped), set(gr.PROFILES))
        listed = gr.all_goal_line_variants()
        for profile, line in shipped.items():
            self.assertIn(line, listed, "%s: put the lines main ships into "
                          "goal_lines_previous.json when you change a clause" % profile)


if __name__ == "__main__":
    unittest.main()
