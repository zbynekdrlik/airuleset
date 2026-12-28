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
from watchdog import goal, goal_arm_soon as soon, pane_typist  # noqa: E402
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
        self.path = os.path.join(d.name, "requests.json")
        self.t = 1_800_000_000.0
        goal.record_goal_request(SID, CWD, "/goal x", "full", now=self.t, path=self.path, origin="self-callback")

    def _entry(self):
        return goal.load_goal_requests(self.path).get(SID)


class TestDeliver(_Store):

    def _run(self, *words):
        asked, left = [], list(words)

        def deliver(sid, cwd, text, authority, **kw):
            asked.append((sid, cwd, text, authority, kw["origin"], kw["request_ts"]))
            return left.pop(0) if left else "skip:busy-transcript"

        def sleep(s):
            self.t += s
        out = soon.deliver(SID, path=self.path, now_fn=lambda: self.t, sleep_fn=sleep, deliver_fn=deliver)
        self.asked = asked
        return out

    def test_it_looks_every_two_seconds_until_the_turn_is_over(self):
        start = self.t
        soon.hold(SID, self.t + 180, path=self.path)
        self.assertEqual(self._run("skip:busy-transcript", "skip:busy", "sent"), "sent")
        self.assertEqual(self.t - start, 6)
        self.assertEqual(self.asked[0], (SID, CWD, "/goal x", "full", "self-callback", int(start)))
        self.assertIsNone(self._entry())                                # delivered: the sweep finds nothing to type again

    def test_a_turn_that_does_not_end_goes_back_to_the_sweep(self):
        start = self.t
        soon.hold(SID, self.t + 180, path=self.path)
        self.assertEqual(self._run(), "skip:busy-transcript")
        self.assertLessEqual(self.t - start, soon.WAIT_S + soon.EVERY_S)
        self.assertNotIn("hold_until", self._entry())

    def test_after_a_failed_keystroke_it_counts_it_and_stops(self):
        soon.hold(SID, self.t + 180, path=self.path)
        self.assertEqual(self._run("skip:verify-failed", "sent"), "skip:verify-failed")
        self.assertEqual(len(self.asked), 1)
        self.assertEqual(self._entry()["dl_fails"], 1)
        self.assertNotIn("hold_until", self._entry())

    def test_a_request_that_is_gone_ends_it(self):
        goal.clear_goal_request(SID, path=self.path)
        self.assertEqual(self._run("sent"), "gone")
        self.assertEqual(self.asked, [])

    def test_the_pane_is_its_own_only_while_it_runs(self):
        seen = []
        with mock.patch.object(pane_typist, "begin", side_effect=lambda: seen.append("begin")), \
                mock.patch.object(pane_typist, "end", side_effect=lambda: seen.append("end")):
            self._run("sent")
        self.assertEqual(seen, ["begin", "end"])

    def test_a_fault_lets_the_sweep_take_over(self):
        soon.hold(SID, self.t + 180, path=self.path)

        def broken(*_a, **_k):
            raise RuntimeError("tmux")
        with self.assertRaises(RuntimeError):
            soon.deliver(SID, path=self.path, now_fn=lambda: self.t, sleep_fn=lambda s: None, deliver_fn=broken)
        self.assertNotIn("hold_until", self._entry())


class TestOneTypist(unittest.TestCase):

    def setUp(self):
        d = TemporaryDirectory()
        self.addCleanup(d.cleanup)
        p = mock.patch.object(pane_typist, "path", return_value=Path(d.name, "typing.json"))
        p.start()
        self.addCleanup(p.stop)
        self.addCleanup(pane_typist.end)

    def _keys(self, pane="%9"):
        sent, logs = [], []
        ok = wd.keys(pane, "Enter", kind="janitor", run=lambda argv: sent.append(argv), logs=logs)
        return ok, len(sent), " ".join(logs)

    def _mark(self, **kw):
        pane_typist.path().write_text(json.dumps(dict({"pane": "%9", "ts": time.time(), "pid": os.getppid()}, **kw)))

    def test_another_process_stays_out_while_the_unit_types(self):
        self._mark()
        ok, sent, logs = self._keys()
        self.assertEqual((ok, sent), (False, 0))
        self.assertIn("withheld", logs)
        self.assertEqual(self._keys("%8")[:2], (True, 1))               # any other pane is free

    def test_an_old_a_dead_or_a_broken_mark_holds_nobody(self):
        for kw in ({"ts": time.time() - 31}, {"ts": time.time() + 100}, {"pid": 2 ** 22 + 5}, {"pid": "x"}, {"pid": os.getpid()}):
            self._mark(**kw)
            with self.subTest(**kw):
                self.assertEqual(self._keys()[:2], (True, 1))
        pane_typist.path().write_text("{")
        self.assertEqual(self._keys()[:2], (True, 1))

    def test_the_unit_marks_the_pane_with_its_first_key(self):
        self._keys()
        self.assertFalse(pane_typist.path().exists())                   # the sweep itself leaves no mark
        pane_typist.begin()
        self.assertEqual(self._keys()[:2], (True, 1))
        self.assertEqual(json.loads(pane_typist.path().read_text())["pane"], "%9")
        pane_typist.end()
        self.assertFalse(pane_typist.path().exists())


class TestStart(_Store):

    def test_the_unit_is_started_and_the_sweep_kept_away_meanwhile(self):
        launch = mock.Mock(return_value=(True, "started"))
        self.assertTrue(soon.start(SID, CWD, launch=launch, now=self.t, path=self.path))
        unit, workdir, argv, max_s = launch.call_args.args
        self.assertEqual((unit, workdir), ("airuleset-goal-arm-4d877a2a", CWD))
        self.assertEqual(argv[-3:], ["goal-arm", "--deliver", SID])
        self.assertGreater(max_s, soon.WAIT_S)
        self.assertGreater(self._entry()["hold_until"], self.t + soon.WAIT_S)

    def test_a_unit_that_does_not_start_leaves_it_to_the_sweep(self):
        self.assertFalse(soon.start(SID, CWD, launch=mock.Mock(return_value=(False, "systemd-run absent")), now=self.t, path=self.path))
        self.assertNotIn("hold_until", self._entry())

    def test_never_a_real_unit_under_pytest(self):
        with mock.patch("watchdog.user_unit.launch") as launch:
            self.assertFalse(soon.start(SID, CWD, now=self.t, path=self.path))
        launch.assert_not_called()


class TestTheSweep(_Store):

    def _sweep(self, now):
        with mock.patch.object(goal, "deliver_goal", return_value="sent") as deliver:
            logs = goal.goal_sweep(now, run=lambda *a, **k: None, projects_dir="/nonexistent", requests_path=self.path, state={})
        return deliver.call_count, " ".join(logs)

    def test_it_waits_for_the_unit_and_takes_over_after_it(self):
        soon.hold(SID, self.t + 100, path=self.path)
        count, logs = self._sweep(self.t + 50)
        self.assertEqual(count, 0)
        self.assertIn("HOLD", logs)
        self.assertEqual(self._sweep(self.t + 101)[0], 1)

    def test_a_date_out_of_reason_holds_nothing(self):
        for bad in (self.t + 10_000, "soon", True, None):
            soon.hold(SID, bad, path=self.path)
            goal.record_goal_request(SID, CWD, "/goal x", "full", now=self.t, path=self.path, origin="self-callback") if self._entry() is None else None
            with self.subTest(bad=bad):
                self.assertEqual(self._sweep(self.t + 1)[0], 1)

    def test_a_new_request_drops_the_old_hold(self):
        soon.hold(SID, self.t + 100, path=self.path)
        goal.record_goal_request(SID, CWD, "/goal y", "full", now=self.t + 5, path=self.path, origin="self-callback")
        self.assertNotIn("hold_until", self._entry())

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


class TestCommand(unittest.TestCase):

    def _call(self, word, **kw):
        args = SimpleNamespace(**dict({"self": True, "template": "full", "deliver": ""}, **kw))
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
        start.assert_called_once_with(SID, CWD)
        self.assertEqual(out, "skip:busy-transcript")
        self.assertIn("by itself", err)

    def test_a_finished_one_does_not(self):
        for word in ("sent", "drop:already-armed", "drop:owner-stop", "skip:no-session"):
            with self.subTest(word=word):
                self._call(word)[0].assert_not_called()

    def test_deliver_runs_the_loop(self):
        with mock.patch.object(soon, "deliver", return_value="sent") as deliver, redirect_stdout(StringIO()) as out:
            airuleset.cmd_goal_arm(SimpleNamespace(self=False, template="", deliver=SID))
        deliver.assert_called_once_with(SID)
        self.assertIn("sent", out.getvalue())


class TestTheWords(unittest.TestCase):

    def test_autopilot_does_not_ask_for_a_paste(self):
        text = (Path(airuleset.__file__).parent / "skills" / "autopilot" / "SKILL.md").read_text()
        self.assertNotIn("NEEDS YOU: vlož /goal", text)
        self.assertIn("vloží sám", text)


if __name__ == "__main__":
    unittest.main()
