"""#1435 (owner 5.12.2026, "1") — the owner flag `~/.claude/watchdog-disable-goal`
means "no automatic goal". It no longer stops Job 20 (goal_lane_sweep): on
david3 it kept the rot / W re-check / I audit nudges from ever reaching the
owner-armed loop (`ops_wait_recheck` state empty, rot 20 -> 23).
"""
import inspect
import sys
import unittest
from pathlib import Path
from unittest import mock as m

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import watchdog as wd                  # noqa: E402
from watchdog import goal              # noqa: E402
from watchdog import triage_notice     # noqa: E402


class TestJob20RunsUnderTheFlag(unittest.TestCase):

    def test_lane_sweep_passes_the_flag_gate(self):
        seen = []

        def backlog_fetch(cwd):
            seen.append(cwd)
            return 5
        with m.patch.object(wd, "_owner_disabled", return_value=True), \
                m.patch.object(wd, "_list_claude_panes", return_value=[], create=True):
            goal.goal_lane_sweep(1000, run=lambda *a, **k: "", backlog_fetch=backlog_fetch,
                                 state={})
        src = inspect.getsource(goal.goal_lane_sweep)
        # round 2: the flag is read to KEEP the mark, never to return early
        self.assertNotIn('if watchdog._owner_disabled("goal"):\n        return logs', src)

    def test_the_registry_does_not_gate_job20_on_the_flag(self):
        src = inspect.getsource(wd.run_once)
        i = src.index('_add("goal_lane_sweep"')
        line = src[i:src.index("\n", i)]
        self.assertNotIn("_goal_jobs_disabled", line)

    def test_the_other_goal_jobs_stay_behind_the_flag(self):
        src = inspect.getsource(wd.run_once)
        for job in ("goal_sweep", "goal_dark_watch", "goal_question_repoke_watch"):
            i = src.index('_add("%s"' % job)
            self.assertIn("_goal_jobs_disabled", src[i:i + 200], job)

    def test_triage_notice_leaves_armed_panes_to_job20_under_the_flag(self):
        src = inspect.getsource(triage_notice)
        self.assertNotIn("False if goal_off", src)


if __name__ == "__main__":
    unittest.main()
