"""#1522 -- a `/goal` that an error ended shows as `goal lost` in that window's footer.

29.12.2026: seven projects lost their goal within a week to `Goal cleared after an
unrecoverable error (authentication failed)` (a login renewal kills the old key at once,
zbynekdrlik/claudy#350). The watchdog only journalled it, so obs, dasio and mediabox
stood without a goal for two to three days and nobody knew.
"""
import json
import os
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import airuleset
import statusbar
import watchdog as wd
from watchdog import goal, goal_lost, goal_mark_refresh, goal_scan, one_glance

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

    def test_a_file_that_cannot_be_written_is_no_journal_line(self):
        """Else a full disk repeats `shown in its footer` on every sweep, and nothing is shown."""
        (self.home / ".claude" / goal_lost.DIR).write_text("in the way", encoding="utf-8")
        with self.assertLogs("watchdog.goal_lost", "WARNING"):
            self.assertEqual(goal_lost.note(self._state(SET, LOST), LOST_TS + 60, self.state_path, False), [])

    def test_an_older_mark_is_read_again_for_the_new_answer(self):
        """The owner had typed `/goal clear` before this release: the stored offset is past it."""
        no_goal = _entry(_lcs("No goal set"), "2026-12-27T09:00:00.000Z")
        state = self._state(SET, LOST, no_goal)
        size = self.transcript.stat().st_size
        old = {"off": size, "mark": {"state": "cleared", "clear_kind": "auth", "ts": LOST_TS}, "tmtime": 0, "pv": 4}
        state["goal_mark"][SID] = old
        self.assertEqual(self._footer(self._state(state=state), LOST_TS + 7200), "")

    def test_what_cannot_be_read_again_keeps_its_mark(self):
        """The version change reads the last 32 MB anew. An arm or a loss further back, or one that
        a shrunk transcript no longer holds, stays what it was (review of 29.12.2026)."""
        other = json.dumps(_entry("x" * 200, "2026-12-28T00:00:00.000Z")) + "\n"
        for head, lines in ((json.dumps(LOST) + "\n", 400), ("", 3)):
            for mark, armed in (({"state": "cleared", "clear_kind": "auth", "ts": LOST_TS}, False),
                                ({"state": "set", "payload": "x", "ts": LOST_TS}, True)):
                self.transcript.write_text(head + other * lines, encoding="utf-8")
                state = {"goal_mark": {SID: {"off": 1, "mark": mark, "tmtime": 0, "pv": 4}}}
                with mock.patch.object(goal_scan, "GOAL_MARK_TAIL_BYTES", 4096), \
                        mock.patch.object(goal_scan, "GOAL_MARK_SEED_CAP_BYTES", 8192):
                    self._state(state=state)
                self.assertEqual(state["goal_mark"][SID]["mark"], mark, (lines, armed))
                self.assertEqual(one_glance.resolve_goal_armed(state["goal_mark"][SID], False)[0], armed)

    def test_a_shrunk_transcript_of_a_second_window_is_read_again(self):
        self.transcript.write_text("{}\n" * 5000, encoding="utf-8")
        state = self._state(SET, LOST)
        again = dict(SET, timestamp="2026-12-28T10:07:15.000Z")
        self.transcript.write_text(json.dumps(again) + "\n", encoding="utf-8")
        self.assertEqual(self._footer(state, LOST_TS + DAY), "")

    def test_one_damaged_mark_does_not_hide_the_others(self):
        state = self._state(SET, LOST)
        for bad in ({"path": str(self.transcript), "off": "x"}, {"path": "a\0b", "off": 0}, {"path": 7}):
            state["goal_mark"]["bad"] = bad
            self.assertIn("goal lost", self._footer(state, LOST_TS + 60), bad)

    def test_a_second_window_in_the_same_folder(self):
        """Only the folder's newest transcript is visited; the other one is read by its own path."""
        state = self._state(SET)
        self.assertEqual(self._footer(state, LOST_TS - 60), "")
        with open(self.transcript, "a", encoding="utf-8") as f:
            f.write(json.dumps(LOST) + "\n")
        before = state["goal_mark"][SID]["tmtime"]
        self.assertIn("goal lost", self._footer(state, LOST_TS + 60))
        self.assertEqual(state["goal_mark"][SID]["tmtime"], before)     # goal_dark_watch's liveness reading
        with open(self.transcript, "a", encoding="utf-8") as f:
            f.write(json.dumps(dict(SET, timestamp="2026-12-28T10:07:15.000Z")) + "\n")
        self.assertEqual(self._footer(state, LOST_TS + DAY), "")

    def test_a_dry_run_reads_nothing_new(self):
        state = self._state(SET)
        with open(self.transcript, "a", encoding="utf-8") as f:
            f.write(json.dumps(LOST) + "\n")
        was = json.dumps(state)
        goal_lost.note(state, LOST_TS + 60, self.state_path, True)
        self.assertEqual(json.dumps(state), was)

    def test_the_daily_pruning_keeps_a_loss_that_is_still_shown(self):
        """A window in copy mode is not visited; its mark was dropped after 24 idle hours."""
        import inspect
        state = self._state(SET, LOST)
        now = LOST_TS + 3 * DAY
        keep = set() | goal_lost.lost(state, now).keys()
        goal._prune_goal_mark_orphans(state["goal_mark"], keep, now)
        self.assertIn(SID, state["goal_mark"])
        self.assertIn("goal_lost.lost(state, now)", inspect.getsource(goal.goal_dark_watch))


class GoalLostThroughTheRealParts(unittest.TestCase):
    """The sweep itself writes the file and the rendered footer script shows it."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        (self.home / ".claude").mkdir()
        self.now = time.time()
        self.transcript = self.home / (SID + ".jsonl")
        self.transcript.write_text("{}\n", encoding="utf-8")

    def _sweep(self, **kw):
        state_path = self.home / ".claude" / "api-watchdog-state.json"
        state_path.write_text(json.dumps({"goal_mark": {SID: {
            "off": 0, "tmtime": self.now, "pv": goal._GOAL_MARK_PARSER_VERSION,
            "mark": {"state": "cleared", "clear_kind": "auth", "ts": self.now - 3600}}}}), encoding="utf-8")
        return list(wd.run_once(now=self.now, run=lambda *a, **k: "", send_fn=lambda *a, **k: None,
                                projects_dir=self.home / "projects", state_path=str(state_path),
                                goal_jobs_enabled=True, **kw))

    def _script(self, payload, **env):
        shim = self.home / "footer.sh"
        shim.write_text(airuleset.render_caveman_shim(), encoding="utf-8")
        env = {**{k: v for k, v in os.environ.items() if k not in ("TMUX_PANE", "PYTHONPATH")},
               "HOME": str(self.home), **env}
        return subprocess.run(["bash", str(shim)], input=json.dumps(payload), capture_output=True, text=True,
                              env=env, cwd=self.home).stdout

    def test_from_the_sweep_to_the_footer(self):
        logs = self._sweep()
        self.assertTrue(any("goal-lost-note: " + SID[:8] in ln for ln in logs), logs[-12:])
        self.assertFalse(any("goal-lost-note error" in ln for ln in logs))
        for payload in ({"transcript_path": str(self.transcript), "session_id": "other"}, {"session_id": SID}):
            self.assertIn("goal lost", self._script(payload), payload)
        self.assertNotIn("goal lost", self._script({"session_id": "another-window"}))

    def test_also_where_the_owner_switched_automatic_goals_off(self):
        with mock.patch.object(wd, "_owner_disabled", lambda kind: kind == "goal"):
            self._sweep()
        self.assertIn("goal lost", self._script({"session_id": SID}))

    def test_a_broken_part_does_not_take_the_footer_down(self):
        self._sweep()
        d = self.home / ".claude" / "goal-lost" / "status.json"
        d.write_text('{"lost": {"%s": 1}, "ts": 1%s}' % (SID, "0" * 400), encoding="utf-8")
        cache = statusbar.cache_dir(self.home)
        cache.mkdir(parents=True)
        (cache / (statusbar.cwd_key("/x/demo") + ".json")).write_text(
            json.dumps({"open": 14, "name": "demo", "root": "/x/demo", "ts": int(self.now)}), encoding="utf-8")
        out = self._script({"session_id": SID, "transcript_path": 7, "workspace": {"current_dir": "/x/demo"}})
        self.assertIn("I 14", out)

    def test_an_idle_window_is_drawn_again_but_asks_github_nothing(self):
        """Claude Code draws the footer on events only, so a window that stopped after the error
        never showed it. Every minute it is drawn now; a count older than TICKETS_TTL_S starts a
        GitHub query only while the window works."""
        line = airuleset.reconcile_statusline_settings({})["statusLine"]
        self.assertEqual(line["refreshInterval"], 60)
        spawned = statusbar.cache_dir(self.home) / (".spawn-" + statusbar.cwd_key(str(self.home)))
        payload = {"transcript_path": str(self.transcript), "workspace": {"current_dir": str(self.home)}}
        os.utime(self.transcript, (self.now - 3600, self.now - 3600))
        self._script(payload)
        self.assertFalse(spawned.exists())
        self._script({**payload, "transcript_path": str(self.home / "nothing-typed-yet.jsonl")})
        self.assertFalse(spawned.exists())      # a new window has no transcript yet, for hours
        (statusbar.cache_dir(self.home)).mkdir(parents=True, exist_ok=True)
        numbers = statusbar.cache_dir(self.home) / (statusbar.cwd_key(str(self.home)) + ".json")
        numbers.write_text(json.dumps({"open": 1, "user_waiting": 1, "ts": int(self.now) - 3000}))
        self._script(payload)
        self.assertFalse(spawned.exists())
        numbers.write_text(json.dumps({"open": 1, "user_waiting": 1, "ts": int(self.now) - 4000}))
        self._script(payload)
        self.assertTrue(spawned.exists())       # #1670: a question that waits is looked at every hour
        spawned.unlink()
        os.utime(self.transcript)
        self._script(payload)
        self.assertTrue(spawned.exists())


if __name__ == "__main__":
    unittest.main()
