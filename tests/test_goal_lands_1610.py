"""#1610: the goal lands within seconds after the answer of `/autopilot` ends.

Owner, 28.12.2026: "v songplayer som napisal /autopilot ale sa nepromptol sam!! Toto sa mi
deje casto na rozncyh claudoch!!" The one deliverer was the watchdog's sweep: its first look
wanted 45 s of silence, and then the sweeps were calm, in which that job did not run. In
ten days the goal came 49 to 694 s after the command."""
import json
import os
import sys
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import mock

sys.path[:0] = [str(Path(__file__).resolve().parents[1]), str(Path(__file__).resolve().parent)]

import airuleset  # noqa: E402
import watchdog as wd  # noqa: E402
from watchdog import goal, goal_arm_soon as soon  # noqa: E402
from watchdog import goal_turn_liveness as gtl  # noqa: E402
from _goal_arm_helpers import _isolate_goal_state, _write_marker_transcript  # noqa: E402

SID = "4d877a2a-1610-410b-a16c-2210714da63f"
CWD = "/home/songplayer/devel/songplayer"
STAMP = "2026-12-28T10:01:30.000Z"
SAID = {"type": "assistant", "timestamp": STAMP, "message": {"content": [{"type": "text", "text": "ready"}]}}
END = {"type": "system", "subtype": "turn_duration", "timestamp": STAMP, "durationMs": 69000}
UNDATED = [{"type": "last-prompt"}, {"type": "mode"}, {"type": "bridge-session"}, {"type": "data-flow-records"}]


class TestTheEndOfATurn(unittest.TestCase):

    def _ended(self, *rows, tail=""):
        with TemporaryDirectory() as d:
            p = Path(d, "t.jsonl")
            p.write_text("".join(json.dumps(r) + "\n" for r in rows) + tail)
            return gtl.turn_ended(str(p))

    def test_the_last_dated_row_decides(self):
        self.assertTrue(self._ended(SAID, END))
        self.assertTrue(self._ended(SAID, END, *UNDATED))               # songplayer's real order, rows without a time after it
        self.assertFalse(self._ended(SAID))
        self.assertFalse(self._ended(END, {"type": "user", "timestamp": STAMP, "message": {"content": "next"}}))
        self.assertFalse(self._ended(SAID, {"type": "system", "subtype": "stop_hook_summary", "timestamp": STAMP}))
        self.assertFalse(self._ended(END, {"type": "attachment", "timestamp": STAMP, "attachment": {"type": "queued_command"}}))

    def test_a_row_of_a_subagent_is_not_the_turn(self):
        self.assertFalse(self._ended(SAID, dict(END, isSidechain=True)))

    def test_the_file_of_another_session_says_nothing(self):
        """`deliver_goal` reads the newest transcript of the folder; two sessions can share one."""
        with TemporaryDirectory() as d:
            p = Path(d, "other.jsonl")
            p.write_text(json.dumps(END) + "\n")
            self.assertFalse(gtl.turn_ended(str(p), SID))
            self.assertTrue(gtl.turn_ended(str(p), "other"))

    def test_what_cannot_be_read_is_no_end(self):
        self.assertFalse(gtl.turn_ended(None))
        self.assertFalse(gtl.turn_ended("/no/such/file"))
        self.assertFalse(self._ended())
        self.assertFalse(self._ended(END, tail='{"type": "user", "timest'))     # a row being written right now

    def test_only_the_tail_is_read(self):
        big = {"type": "user", "timestamp": STAMP, "message": {"content": "x" * 300_000}}
        self.assertTrue(self._ended(big, big, END))
        self.assertFalse(self._ended(END, big))


class _Store(unittest.TestCase):

    def setUp(self):
        _isolate_goal_state(self)
        d = TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.dir = Path(d.name)
        self.path = os.path.join(d.name, "requests.json")
        self.t = 1_800_000_000.0
        goal.record_goal_request(SID, CWD, "/goal x", "full", now=self.t, path=self.path, origin="self-callback")
        self.file = self.dir / wd.encode_project_dir(CWD) / (SID + ".jsonl")
        self.file.parent.mkdir()
        self.file.write_text(json.dumps(SAID) + "\n")


class TestWake(_Store):
    """The unit types nothing. It waits for the end of the turn and starts the sweep."""

    def _run(self, turns=((0, 10_000),), delivered_by=1, on_start=None):
        """`turns`: when the session is at rest, as (from, to) in seconds."""
        self.calls, self.at, began = [], [], self.t

        def rest():
            return any(a <= self.t - began < b for a, b in turns)

        def write():
            self.file.write_text(json.dumps(SAID) + "\n" + (json.dumps(END) + "\n" if rest() else ""))

        def sleep(s):
            self.t += s
            write()

        def systemctl(*argv):
            self.calls.append(argv)
            self.at.append(self.t - began)
            if on_start:
                on_start()
            if len(self.calls) == delivered_by:
                goal.clear_goal_request(SID, path=self.path)
            return True
        write()
        word = soon.wake(SID, path=self.path, projects_dir=self.dir, now_fn=lambda: self.t, sleep_fn=sleep, systemctl=systemctl)
        return word, self.at, self.t - began

    def test_it_starts_the_sweep_when_the_turn_is_over(self):
        self.assertEqual(self._run(turns=((70, 10_000),)), ("gone after 1 sweeps", [70], 70))
        self.assertEqual(self.calls, [("start", "api-watchdog.service")])

    def test_a_sweep_already_past_its_goal_job_is_followed_by_one_more(self):
        self.assertEqual(self._run(turns=((2, 10_000),), delivered_by=2)[:2], ("gone after 2 sweeps", [2, 2]))

    def test_two_are_enough_for_one_end_of_a_turn(self):
        word, at, took = self._run(turns=((2, 10_000),), delivered_by=99)
        self.assertEqual((word, at), ("the request has run out", [2, 2]))
        self.assertLessEqual(took, soon.WAIT_S + soon.PAUSE_S + soon.EVERY_S)

    def test_a_background_agent_that_wakes_the_session_again(self):
        """`turn_duration` is written while an agent still runs, and the sweep then types nothing.
        On 23.12. a goal was lost like this on the controller: it expired after 30 minutes."""
        word, at, _took = self._run(turns=((10, 300), (400, 10_000)), delivered_by=3)
        self.assertEqual((word, at), ("gone after 3 sweeps", [10, 10, 401]))

    def test_after_a_key_that_did_not_work_the_timer_goes_on(self):
        word, at, _took = self._run(delivered_by=99, on_start=lambda: goal._bump_goal_delivery_fail(SID, "skip:verify-failed", path=self.path))
        self.assertEqual((word, len(at)), ("typed without success, the timer goes on", 1))

    def test_a_turn_that_does_not_end_starts_nothing(self):
        self.assertEqual(self._run(turns=())[:2], ("the request has run out", []))

    def test_without_a_request_it_ends_at_once(self):
        goal.clear_goal_request(SID, path=self.path)
        self.assertEqual(self._run(), ("gone after 0 sweeps", [], 0))

    def test_it_asks_the_manager_of_the_user_and_survives_a_slow_one(self):
        with mock.patch.object(soon.subprocess, "run", return_value=mock.Mock(returncode=0)) as run:
            self.assertTrue(soon._systemctl("start", "api-watchdog.service"))
        self.assertEqual(run.call_args.args[0], ["systemctl", "--user", "start", "api-watchdog.service"])
        with mock.patch.object(soon.subprocess, "run", side_effect=soon.subprocess.TimeoutExpired("x", 1)), redirect_stdout(StringIO()):
            self.assertFalse(soon._systemctl("start", "x"))


class TestStart(_Store):

    def test_the_unit_is_started(self):
        launch = mock.Mock(return_value=(True, "started"))
        self.assertTrue(soon.start(SID, launch=launch, systemctl=lambda *a: a == ("is-active", "--quiet", "api-watchdog.timer")))
        unit, workdir, argv, max_s = launch.call_args.args
        self.assertEqual(unit, "airuleset-goal-arm-4d877a2a")
        self.assertTrue(Path(workdir).is_dir())                 # not the project's folder, which may be gone
        self.assertEqual(argv[-3:], ["goal-arm", "--wake", SID])
        self.assertGreater(max_s, soon.WAIT_S)

    def test_a_unit_that_does_not_start_is_said_and_costs_nothing(self):
        with redirect_stderr(StringIO()) as err:
            self.assertFalse(soon.start(SID, launch=mock.Mock(return_value=(False, "systemd-run absent")), systemctl=lambda *a: True))
        self.assertIn("next sweep delivers", err.getvalue())

    def test_with_the_watchdog_off_the_owner_has_to_paste(self):
        launch = mock.Mock()
        with redirect_stderr(StringIO()) as err:
            self.assertFalse(soon.start(SID, launch=launch, systemctl=lambda *a: False))
        launch.assert_not_called()
        self.assertIn("paste the /goal line by hand", err.getvalue())

    def test_never_a_real_unit_under_pytest(self):
        with mock.patch("watchdog.user_unit.launch") as launch:
            self.assertFalse(soon.start(SID))
        launch.assert_not_called()

    def test_a_unit_that_already_runs_is_no_failure(self):
        """systemd 255 has two sentences for it, and only one of them says "exists"."""
        from watchdog import user_unit
        for text in ("Failed to start transient service unit: Unit x.service was already loaded or has a fragment file.",
                     "Failed to start transient service unit: Unit x.service already exists."):
            run = mock.Mock(return_value=mock.Mock(returncode=1, stderr=text))
            self.assertEqual(user_unit.launch("x", "/", ["true"], 5, run_fn=run), (True, "exists"))


class TestTheSweep(_Store):

    def test_the_job_runs_on_a_calm_sweep(self):
        src = Path(wd.__file__).read_text()
        at = src.index('_add("goal_sweep"')
        self.assertIn("calm_ok=True", src[at:at + 260])


class TestTheGate(unittest.TestCase):

    def test_an_ended_turn_needs_no_silence(self):
        from _goal_arm_helpers import DeliverGoalFakeTmux, GOAL_IDLE_CAP
        _isolate_goal_state(self)
        now = time.time()
        for ended in (True, False):
            with self.subTest(ended=ended), TemporaryDirectory() as d:
                tpath = _write_marker_transcript(Path(d), CWD, SID, transcript_age_s=None)
                with open(tpath, "a") as fh:
                    fh.write(json.dumps(SAID) + "\n" + (json.dumps(END) + "\n" if ended else ""))
                os.utime(tpath, (now - 3, now - 3))
                tmux = DeliverGoalFakeTmux([("%9", "claude", CWD, "111")], GOAL_IDLE_CAP)
                word = goal.deliver_goal(SID, CWD, "/goal work until every issue is closed", "full", run=tmux, projects_dir=Path(d),
                                         now=now, request_ts=now - 5, sleep_fn=lambda s: None, origin="self-callback")
                (self.assertNotEqual if ended else self.assertEqual)(word, "skip:busy-transcript")


    def test_another_session_in_the_folder_does_not_hold_it_back(self):
        """The newest transcript of the folder can be the one of a neighbour who is still at work."""
        from _goal_arm_helpers import DeliverGoalFakeTmux, GOAL_IDLE_CAP
        _isolate_goal_state(self)
        now = time.time()
        for ended in (True, False):
            with self.subTest(ended=ended), TemporaryDirectory() as d:
                own = Path(_write_marker_transcript(Path(d), CWD, SID, transcript_age_s=None))
                with open(own, "a") as fh:
                    fh.write(json.dumps(SAID) + "\n" + (json.dumps(END) + "\n" if ended else ""))
                other = own.with_name("other.jsonl")
                other.write_text(json.dumps(SAID if ended else END) + "\n")
                os.utime(own, (now - 3, now - 3))
                os.utime(other, (now - 1, now - 1))
                tmux = DeliverGoalFakeTmux([("%9", "claude", CWD, "111")], GOAL_IDLE_CAP)
                with mock.patch("watchdog.compact._find_pane_for_session", return_value="%9"):
                    word = goal.deliver_goal(SID, CWD, "/goal work until every issue is closed", "full", run=tmux, projects_dir=Path(d),
                                             now=now, request_ts=now - 5, sleep_fn=lambda s: None, origin="self-callback")
                (self.assertNotEqual if ended else self.assertEqual)(word, "skip:busy-transcript")

    def test_the_command_records_its_own_session(self):
        from watchdog import compact
        with TemporaryDirectory() as d:
            own = Path(d) / wd.encode_project_dir(CWD) / (SID + ".jsonl")
            own.parent.mkdir()
            own.write_text("{}\n")
            other = own.with_name("other.jsonl")
            other.write_text("{}\n")
            os.utime(own, (1, 1))
            with mock.patch.object(wd, "list_claude_panes", return_value=[("%1", CWD)]), \
                    mock.patch.dict(os.environ, {"TMUX_PANE": "%1", "CLAUDE_CODE_SESSION_ID": SID}):
                self.assertEqual(compact.resolve_self_pane(run=lambda *a, **k: "", projects_dir=Path(d)), ("%1", CWD, SID))
                os.environ["CLAUDE_CODE_SESSION_ID"] = "no-such"
                self.assertEqual(compact.resolve_self_pane(run=lambda *a, **k: "", projects_dir=Path(d))[2], "other")


class TestCommand(unittest.TestCase):

    def _call(self, word, **kw):
        args = SimpleNamespace(**dict({"self": True, "template": "full", "wake": ""}, **kw))
        with mock.patch("watchdog.compact.resolve_self_pane", return_value=("%1", CWD, SID)), \
                mock.patch("watchdog.watch_triggers.watch_window_for", return_value=None), \
                mock.patch.object(goal, "goal_template_for", return_value="/goal x"), \
                mock.patch.object(goal, "_goal_sync_attempt", return_value=word), \
                mock.patch.object(soon, "start", return_value=True) as start, \
                redirect_stdout(StringIO()) as out, redirect_stderr(StringIO()) as err:
            airuleset.cmd_goal_arm(args)
        return start, out.getvalue(), err.getvalue()

    def test_a_recorded_request_starts_the_unit(self):
        start, out, err = self._call("skip:busy-transcript")
        start.assert_called_once_with(SID)
        self.assertEqual(out, "skip:busy-transcript")
        self.assertIn("by itself", err)

    def test_a_finished_one_does_not(self):
        for word in ("sent", "drop:already-armed", "drop:owner-stop", "skip:no-session", "skip:disabled"):
            with self.subTest(word=word):
                self._call(word)[0].assert_not_called()

    def test_wake_runs_the_units_body(self):
        with mock.patch.object(soon, "wake", return_value="delivered") as wake, redirect_stdout(StringIO()) as out:
            airuleset.cmd_goal_arm(SimpleNamespace(self=False, template="", wake=SID))
        wake.assert_called_once_with(SID)
        self.assertIn("delivered", out.getvalue())


class TestTheWords(unittest.TestCase):

    def test_autopilot_does_not_ask_for_a_paste(self):
        text = (Path(airuleset.__file__).parent / "skills" / "autopilot" / "SKILL.md").read_text()
        self.assertNotIn("NEEDS YOU: vlož /goal", text)
        self.assertIn("vloží sám", text)


class TestTheSweepIsNotHeldUp(unittest.TestCase):

    def test_the_disk_guard_deletes_a_folder_a_test_left_without_write_permission(self):
        """pytest cannot remove such a folder and renames it to garbage-*; the guard failed on six of
        them in every sweep of newlevel@dev1, which then took over a minute (28.12.2026)."""
        from watchdog import disk_guard
        with TemporaryDirectory() as d:
            top = Path(d, "garbage-1")
            (top / "root" / "usr").mkdir(parents=True)
            (top / "root" / "usr" / "f").write_text("x")
            (top / "root" / "usr").chmod(0o500)
            disk_guard._rm_path(str(top))
            self.assertFalse(top.exists())

    def test_what_cannot_be_deleted_is_still_a_failure(self):
        from watchdog import disk_guard
        with TemporaryDirectory() as d:
            ran = []

            def run(argv, **kw):
                ran.append(argv[0])
                return mock.Mock(returncode=1, check_returncode=mock.Mock(side_effect=OSError("busy")))
            with self.assertRaises(OSError):
                disk_guard._rm_path(d, run_fn=run)
            self.assertEqual(ran, ["rm", "chmod", "rm"])


if __name__ == "__main__":
    unittest.main()
