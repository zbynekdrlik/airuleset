"""#1522, 1.1.2027: no program of ours ends a `/goal`.

The job that typed `/goal clear` into a loop repeating one unanswered question served the
wording of before 22.12.2026. No armed goal has it any more, and a goal of today's text holds
over an open question. So whoever clears a goal is the owner, and no old record in the
watchdog's state may say otherwise.
"""

import ast
import json
import os
import re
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
    def test_no_string_of_ours_is_the_command(self):
        """Every way Claude Code takes to end a goal; a sentence that only names one is no keystroke."""
        rx = re.compile(r"(?i)^\s*(?:/goal\s*)?(?:clear|stop|off|reset|none|cancel)\s*$")
        found = []
        for f in sorted([*(ROOT / "watchdog").rglob("*.py"), *ROOT.glob("*.py"), *(ROOT / "notify").rglob("*.py")]):
            for node in ast.walk(ast.parse(f.read_text(encoding="utf-8"))):
                # "/goal clear", "/goal " + "clear", "/goal %s" % "clear", f"/goal {'clear'}"
                parts = [n.value for n in ast.walk(node) if isinstance(n, ast.Constant) and isinstance(n.value, str)] \
                    if isinstance(node, (ast.BinOp, ast.JoinedStr)) else [node.value] \
                    if isinstance(node, ast.Constant) and isinstance(node.value, str) else []
                if any(p.strip().startswith("/goal") for p in parts) and any(rx.match(p) for p in parts):
                    found.append("%s:%d" % (f.name, node.lineno))
        self.assertEqual(found, [])

    def test_the_kind_is_gone_from_both_lists(self):
        self.assertNotIn("goal-disarm", wd.ALL_NUDGE_KINDS)
        self.assertNotIn("goal-disarm", nudge_gate.RECOVERY_NUDGE_KINDS)
        self.assertEqual(wd.RECOVERY_NUDGE_KINDS, nudge_gate.RECOVERY_NUDGE_KINDS)

    def test_its_state_is_dropped_at_the_next_pass_also_where_the_owner_switched_goals_off(self):
        """The lane sweep is the one goal job that runs there too (#1435)."""
        for off in (False, True):
            state = {"goal_disarmed_q": {"s": {"disarmed_ts": 1.0}}, "goal_qdisarm_attempts": {"s": [1.0]}, "x": 1}
            with tempfile.TemporaryDirectory() as td, mock.patch.object(wd, "_owner_disabled", return_value=off):
                goal.goal_lane_sweep(100000.0, run=lambda argv, timeout=8: "", state=state, projects_dir=Path(td),
                                     backlog_fetch=lambda cwd: 0)
            self.assertEqual([k for k in state if "disarm" in k], [], off)
            self.assertEqual(state["x"], 1)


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


if __name__ == "__main__":
    unittest.main()
