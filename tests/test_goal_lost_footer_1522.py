"""#1522 -- a `/goal` that an error ended shows as `goal lost` in that window's footer.

29.12.2026: seven projects lost their goal within a week to `Goal cleared after an
unrecoverable error (authentication failed)` (a login renewal kills the old key at once,
zbynekdrlik/claudy#350). The watchdog only journalled it, so obs, dasio and mediabox
stood without a goal for two to three days and nobody knew.
"""
import json
import tempfile
import unittest
from pathlib import Path

import statusbar
import watchdog as wd
from watchdog import goal, goal_lost, goal_mark_refresh

SID = "86c10329-0000-4000-8000-000000000001"
DAY = 86400
AUTH = ('Goal cleared after an unrecoverable error (authentication failed): "STOP CONDITIONS '
        '— the loop is DONE only when `I`, `U` and `W` are all 0…". Run /goal again to continue.')
OTHER = AUTH.replace("authentication failed", "request too large")


def _lcs(text):
    return "<local-command-stdout>%s</local-command-stdout>" % text


def _entry(content, ts, kind="system"):
    if kind == "system":
        return {"type": "system", "subtype": "informational", "content": content, "timestamp": ts}
    return {"type": "user", "timestamp": ts, "message": {"role": "user", "content": content}}


SET = _entry(_lcs("Goal set: STOP CONDITIONS — the loop is DONE only when all are 0"),
             "2026-12-27T06:00:00.000Z", "user")
LOST = _entry(AUTH, "2026-12-27T07:53:53.000Z")
LOST_TS = 1798358033.0


class GoalLostFooter(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        (self.home / ".claude").mkdir()
        self.state_path = self.home / ".claude" / "api-watchdog-state.json"
        self.transcript = self.home / (SID + ".jsonl")

    def _state(self, *entries, state=None):
        """The watchdog's marks after one refresh over a transcript with ``entries``."""
        state = {"goal_mark": {}} if state is None else state
        with open(self.transcript, "a", encoding="utf-8") as f:
            f.writelines(json.dumps(e) + "\n" for e in entries)
        goal_mark_refresh.refresh_goal_mark(state["goal_mark"], SID, self.transcript, 0, "x:0.0")
        return state

    def _footer(self, state, now, sid=SID, seen=None, dry_run=False):
        goal_lost.note(state, now, self.state_path, dry_run)
        return statusbar.goal_lost_segment(sid, home=str(self.home), now=now if seen is None else seen)

    def test_a_login_error_shows_goal_lost(self):
        seg = self._footer(self._state(SET, LOST), LOST_TS + 60)
        self.assertIn("goal lost", seg)
        self.assertIn("38;5;196", seg)

    def test_any_other_unrecoverable_error_shows_it_too(self):
        lost = _entry(OTHER, "2026-12-27T07:53:53.000Z")
        self.assertIn("goal lost", self._footer(self._state(SET, lost), LOST_TS + 60))

    def test_a_goal_claude_code_gave_up_shows_it(self):
        failed = {"type": "attachment", "timestamp": "2026-12-27T07:53:53.000Z",
                  "attachment": {"type": "goal_status", "failed": True, "condition": "x"}}
        self.assertIn("goal lost", self._footer(self._state(SET, failed), LOST_TS + 60))

    def test_a_running_a_met_and_a_cleared_goal_show_nothing(self):
        met = {"type": "attachment", "timestamp": "2026-12-27T07:53:53.000Z",
               "attachment": {"type": "goal_status", "met": True, "condition": "x"}}
        cleared = _entry(_lcs("Goal cleared: STOP CONDITIONS"), "2026-12-27T07:53:53.000Z", "user")
        self.assertEqual(self._footer(self._state(SET), LOST_TS), "")
        for end in (met, cleared):
            self.assertEqual(self._footer(self._state(SET, end), LOST_TS + 60), "", end)

    def test_it_goes_when_the_goal_is_set_again(self):
        state = self._state(SET, LOST)
        self.assertIn("goal lost", self._footer(state, LOST_TS + 60))
        again = dict(SET, timestamp="2026-12-28T10:07:15.000Z")
        self.assertEqual(self._footer(self._state(again, state=state), LOST_TS + DAY), "")

    def test_it_goes_when_the_owner_types_goal_clear(self):
        """With no goal running Claude Code answers `/goal clear` with `No goal set`."""
        state = self._state(SET, LOST)
        self.assertIn("goal lost", self._footer(state, LOST_TS + 60))
        no_goal = _entry(_lcs("No goal set"), "2026-12-27T09:00:00.000Z")
        self.assertEqual(self._footer(self._state(no_goal, state=state), LOST_TS + 7200), "")
        self.assertEqual(state["goal_mark"][SID]["mark"]["clear_kind"], "user")

    def test_a_text_that_only_mentions_it_is_no_marker(self):
        state = self._state(SET, LOST, _entry("No goal set", "2026-12-27T09:00:00.000Z", "user"),
                            _entry(_lcs("No goal set up yet for x"), "2026-12-27T09:00:01.000Z"))
        self.assertIn("goal lost", self._footer(state, LOST_TS + 7200))

    def test_it_goes_after_a_week(self):
        state = self._state(SET, LOST)
        self.assertIn("goal lost", self._footer(state, LOST_TS + 7 * DAY - 60))
        self.assertEqual(self._footer(state, LOST_TS + 7 * DAY + 60), "")

    def test_only_the_window_that_lost_it(self):
        state = self._state(SET, LOST)
        self.assertEqual(self._footer(state, LOST_TS + 60, sid="another"), "")
        self.assertEqual(self._footer(state, LOST_TS + 60, sid=None), "")

    def test_a_dead_watchdog_stops_painting_it(self):
        self.assertEqual(self._footer(self._state(SET, LOST), LOST_TS + 60, seen=LOST_TS + 3700), "")

    def test_a_dry_run_and_a_broken_file_write_and_show_nothing(self):
        self.assertEqual(self._footer(self._state(SET, LOST), LOST_TS + 60, dry_run=True), "")
        d = self.home / ".claude" / goal_lost.DIR
        d.mkdir()
        for bad in ("", "[]", '{"ts": "x"}', '{"ts": 1798358033, "lost": 3}'):
            (d / "status.json").write_text(bad, encoding="utf-8")
            self.assertEqual(statusbar.goal_lost_segment(SID, home=str(self.home), now=LOST_TS), "", bad)

    def test_a_new_loss_is_in_the_journal_once(self):
        state = self._state(SET, LOST)
        first = goal_lost.note(state, LOST_TS + 60, self.state_path, False)
        self.assertEqual(len(first), 1)
        self.assertIn(SID[:8], first[0])
        self.assertEqual(goal_lost.note(state, LOST_TS + 120, self.state_path, False), [])

    def test_marks_of_any_shape_are_survived(self):
        for marks in (None, [], {SID: None}, {SID: {"mark": 3}}, {SID: {"mark": {"state": "cleared",
                      "clear_kind": "auth", "ts": None}}}):
            self.assertEqual(goal_lost.note({"goal_mark": marks}, LOST_TS, self.state_path, False), [])

    def test_the_sweep_runs_it_also_where_the_owner_switched_goals_off(self):
        """david3's flag stops automatic goals, not this note; full sweeps keep the file fresh."""
        import inspect
        src = inspect.getsource(wd.run_once)
        at = src.index('_add("goal_lost_note"')
        call = src[at:src.index("# Job 21", at)]
        self.assertGreater(at, src.index('_add("goal_lane_sweep"'))
        self.assertLess(wd.SWEEP_CALM_S + 120, statusbar.DISK_SEGMENT_STALE_S)
        self.assertNotIn("_goal_jobs_disabled", call)

    def test_the_footer_script_asks_for_this_window(self):
        src = (Path(goal.__file__).parent.parent / "cli_deployer_glue.py").read_text(encoding="utf-8")
        self.assertIn("statusbar.goal_lost_segment(", src)


if __name__ == "__main__":
    unittest.main()
