"""#1522, 1.1.2027: no program of ours ends a `/goal`.

The job that typed `/goal clear` into a loop repeating one unanswered question served the
wording of before 22.12.2026. No armed goal has it any more, and a goal of today's text holds
over an open question. So whoever clears a goal is the owner, and no old record in the
watchdog's state may say otherwise.
"""

import ast
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]

import goal_registry as gr  # noqa: E402
import test_nudge_daily_owner_stop_1257 as base  # noqa: E402
from test_owner_stop_fixes_1257 import GOAL_CLEARED, GOAL_SET  # noqa: E402
import watchdog as wd  # noqa: E402
from watchdog import goal, nudge_gate  # noqa: E402


class NobodyTypesIt(unittest.TestCase):
    def test_no_string_of_the_watchdog_is_the_command(self):
        found = []
        for f in sorted((ROOT / "watchdog").rglob("*.py")):
            for node in ast.walk(ast.parse(f.read_text(encoding="utf-8"))):
                if isinstance(node, ast.Constant) and isinstance(node.value, str) \
                        and node.value.strip().lower() == "/goal clear":
                    found.append("%s:%d" % (f.name, node.lineno))
        self.assertEqual(found, [])

    def test_the_kind_is_gone_from_both_lists(self):
        self.assertNotIn("goal-disarm", wd.ALL_NUDGE_KINDS)
        self.assertNotIn("goal-disarm", nudge_gate.RECOVERY_NUDGE_KINDS)
        self.assertEqual(wd.RECOVERY_NUDGE_KINDS, nudge_gate.RECOVERY_NUDGE_KINDS)

    def test_its_state_is_dropped_at_the_next_pass(self):
        state = {"goal_disarmed_q": {"s": {"disarmed_ts": 1.0}}, "goal_qdisarm_attempts": {"s": [1.0]}}
        with tempfile.TemporaryDirectory() as td:
            goal.goal_dark_watch(100000.0, run=lambda argv, timeout=8: "", state=state, projects_dir=Path(td),
                                 send_fn=lambda msg, **k: None, sleep_fn=lambda s: None)
        self.assertEqual([k for k in state if "disarm" in k], [])


class EveryClearIsTheOwners(base._Pane):
    def test_an_old_record_of_our_own_does_not_hide_it(self):
        clear_ts = base.T0 + 3600
        self._append(*base.OWNER_WORK, base._sys(GOAL_SET, base.T0 + 5),
                     base._sys(GOAL_CLEARED, clear_ts))
        state = {"goal_disarmed_q": {self.SID: {"disarmed_ts": clear_ts - 10}},
                 base._os().STATE_KEY: {self.SID: {"seen": base.NOW - 60, "mclears": [clear_ts]}}}
        base._os().refresh(state, [(self.PID, self.CWD)], self.proj, base.NOW)
        self.assertEqual((base._os().pane_latch(self.PID) or {}).get("fact"), "goal-cleared")
        self.assertNotIn("mclears", json.dumps(state[base._os().STATE_KEY]))


class TheLinesOfTheReleaseBefore(unittest.TestCase):
    """The file exists only while a change of a clause travels to the accounts."""

    def test_without_the_file_only_todays_lines_are_ours(self):
        with mock.patch.object(gr, "PREVIOUS_LINES", "no-such-file.json"):
            self.assertEqual(gr.previous_goal_lines(), {})
            listed = gr.all_goal_line_variants()
        self.assertEqual(listed, list(dict.fromkeys(gr.render_goal_line(a, r) for a, r in gr.variant_specs())))

    def test_with_it_the_old_ones_are_too(self):
        with tempfile.TemporaryDirectory() as td:
            p = os.path.join(td, "p.json")
            Path(p).write_text(json.dumps({"full/-": "/goal the line of before"}), encoding="utf-8")
            with mock.patch.object(gr, "PREVIOUS_LINES", p):
                self.assertIn("/goal the line of before", gr.all_goal_line_variants())

    def test_nothing_travels_now(self):
        self.assertFalse((ROOT / "goal_lines_previous.json").exists())


if __name__ == "__main__":
    unittest.main()
