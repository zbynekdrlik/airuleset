"""#1435 round 2 — under the goal flag dark_watch never runs, so nobody kept
`state["goal_mark"]` and Job 20's one-glance read david3's owner-armed loop as
`not-armed (src=heartbeat-tail)`: the un-gated Job 20 still nudged nobody.
Job 20 now keeps the mark itself when the flag is set (read-only scan)."""
import inspect
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from watchdog import goal   # noqa: E402


class TestJob20KeepsTheMarkUnderTheFlag(unittest.TestCase):

    def test_one_shared_mark_refresher(self):
        self.assertTrue(callable(getattr(goal, "_refresh_goal_mark", None)))
        self.assertIn("_refresh_goal_mark(", inspect.getsource(goal.goal_dark_watch))

    def test_lane_sweep_refreshes_the_mark_when_the_flag_is_set(self):
        src = inspect.getsource(goal.goal_lane_sweep)
        self.assertIn('_owner_disabled("goal")', src)
        self.assertIn("_lane_goal_mark(", src)   # -> goal_mark_refresh.refresh_goal_mark

    def test_the_refresher_persists_a_mark_record(self):
        import json
        import tempfile
        d = Path(tempfile.mkdtemp(prefix="mark-1435-"))
        p = d / "s.jsonl"
        p.write_text(json.dumps({"type": "user", "message": {"content": "hi"}}) + "\n")
        off_state = {}
        goal._refresh_goal_mark(off_state, "s", p, 123.0, "%0")
        rec = off_state["s"]
        self.assertEqual(rec["tmtime"], 123.0)
        self.assertEqual(rec["pv"], goal._GOAL_MARK_PARSER_VERSION)
        self.assertIn("mark", rec)


if __name__ == "__main__":
    unittest.main()
