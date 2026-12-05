"""#1435 round 3 — david3's arm sentence sits ~340 MB deep in a 344 MB
transcript, past the seed cap, so the marker scan found no arm and Job 20 read
the owner-armed loop as not-armed. Claude Code writes a main-thread
`goal_status` record with `met: false` after EVERY not-met evaluation, and only
while a goal is active: that record is fresh structural proof of an armed goal."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from watchdog import goal_scan            # noqa: E402
from watchdog import goal_status_mark     # noqa: E402


def _status(ts, **att):
    a = {"type": "goal_status", "condition": "STOP CONDITIONS x"}
    a.update(att)
    return {"type": "attachment", "timestamp": ts, "attachment": a}


class TestNotMetEvaluationIsAnArm(unittest.TestCase):

    def mark(self, entries):
        d = Path(tempfile.mkdtemp(prefix="gs-1435-"))
        p = d / "s.jsonl"
        p.write_text("".join(json.dumps(e) + "\n" for e in entries))
        return goal_scan.scan_goal_markers(p)[1]

    def test_a_not_met_evaluation_alone_reads_set(self):
        m = self.mark([{"type": "user", "message": {"content": "work"}},
                       _status("2026-12-05T00:50:00.000Z", met=False)])
        self.assertEqual(m["state"], "set")
        self.assertEqual(m["payload"], "STOP CONDITIONS x")

    def test_met_after_it_still_ends_the_goal(self):
        m = self.mark([_status("2026-12-05T00:50:00.000Z", met=False),
                       _status("2026-12-05T01:00:00.000Z", met=True)])
        self.assertEqual(m["state"], "cleared")

    def test_a_sidechain_evaluation_is_not_the_main_goal(self):
        side = _status("2026-12-05T00:50:00.000Z", met=False)
        side["isSidechain"] = True
        self.assertIsNone(self.mark([side]))

    def test_the_leaf_exposes_the_active_reader(self):
        self.assertIsNone(goal_status_mark.goal_status_active_marker(
            _status("t", met=True)))


if __name__ == "__main__":
    unittest.main()
