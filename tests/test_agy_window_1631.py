"""#1631: the loop of agy goes on where agy lets go of it, and its session comes back after a restart or a crash."""
import json
import os
import shlex
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "agy"))
sys.path.insert(0, str(ROOT / "tests"))

import cli_agy  # noqa: E402
import cli_switch  # noqa: E402
import hook_adapter  # noqa: E402
import loop  # noqa: E402
from test_start_again_1536 import NOW, SHELL, Tmux  # noqa: E402
from watchdog import agy_window  # noqa: E402
from watchdog import start_again as sr  # noqa: E402

READY = "✅ DONE: hotovo\n────\n>\n────\nwk 12%(6d)  helium-xh  loop\n"
GO_ON = [("%0", loop.GO_ON), ("%0", "Enter")]


class Panes(Tmux):
    def __call__(self, argv, **kw):
        if argv[-1] in ("#{session_name}", "#{pane_current_command}"):
            return self.panes.get(argv[-2], ("", ""))[argv[-1] != "#{session_name}"] + "\n"
        if argv[-1] == "#{pane_tty}":
            return argv[-2] + "\n"
        if argv[0] == "ps":
            return "".join("9 %s\n" % v[1] for p, v in self.panes.items() if p == argv[2])
        if argv[1] == "copy-mode":
            self.scrolled = False
            return ""
        return super().__call__(argv, **kw)


class Box(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.folder = self.home / cli_switch.STATE
        self.folder.mkdir(parents=True)
        self.app = str(self.home / "app")
        os.mkdir(self.app)
        self.now, self.boot, self.alive, self.state, self.reset, self.asked = NOW, "b1", True, {}, 0, []
        self.tmux = Panes({"%0": ["app", "agy", self.app, READY]})
        for target, name, value in ((agy_window, "same_process", lambda pid, start: self.alive), (sr, "boot_id", lambda: self.boot),
                                    (sr, "spread", lambda: 0), (sr, "same_process", lambda *_a: False)):
            self.enterContext(mock.patch.object(target, name, value))
        self.human = self.enterContext(mock.patch("watchdog._tmux_client_recent_input", return_value=(False, "")))
        self.here()
        self.loop(False)

    def here(self, name="c1", **more):
        (self.folder / ("here-%s.jsonl" % name)).write_text(json.dumps({
            "cwd": self.app, "pane": "%0", "pid": 7, "start": "5", "boot": "b1", "conversation": name, "loop": "loop-c1.jsonl", "event": "Stop",
            "busy": True, "idle": True, "end": "NO_TOOL_CALL", "model": "gemini-4-helium", "at": self.now, "call": str(self.now), **more}))

    def loop(self, rests):
        (self.folder / "loop-c1.jsonl").write_text(json.dumps({"rests": rests}))

    def quota(self, model):
        self.asked.append(model)
        return self.reset

    def sweep(self, minutes=1.0):
        self.now += 60 * minutes
        return agy_window.job(self.state, self.home, self.now, self.tmux, lambda s: None, lambda: self.save(), quota=self.quota)

    def save(self):
        return True

    def typed(self):
        got, self.tmux.typed = self.tmux.typed, []
        return got


class GoesOn(Box):
    def test_after_the_tenth_round(self):
        self.assertIn("told to go on", self.sweep()[0])
        self.assertEqual(self.typed(), GO_ON)
        self.sweep(0.5)
        self.assertEqual(self.typed(), [])            # it was told a moment ago
        self.assertEqual(self.asked, [])

    def test_a_long_command_is_waited_for(self):
        self.here(event="PreInvocation")
        self.sweep(30)                               # the model or a long command works
        self.assertEqual(self.typed(), [])

    def test_not_when_something_else_ended_it(self):
        for more in ({"event": "PreInvocation"}, {"idle": False}, {"end": "USER_CANCELED"}, {"loop": "loop-c2.jsonl"},
                     {"busy": False}):               # the last one: the hook let the turn end, for a switch or because it broke
            self.here(**more)
            self.sweep(5)
            self.assertEqual(self.typed(), [], more)
        self.here()
        self.loop(True)
        self.sweep(5)
        self.assertEqual(self.typed(), [])

    def test_not_into_a_question_or_under_somebodys_hands(self):
        for screen in ("> napísané, neodoslané\n────\nfooter\n", "────\n>\n  druhý riadok\n────\nfooter\n", "Do you trust the contents of this project?\n> Yes, I trust this folder\n  No, exit\n", ""):
            self.tmux.panes["%0"][3] = screen
            self.sweep(5)
            self.assertEqual(self.typed(), [], screen)
        self.tmux.panes["%0"][3] = READY
        self.human.return_value = (True, "client input now")
        self.sweep(5)
        self.assertEqual(self.typed(), [])
        self.human.return_value = (False, "")
        self.sweep()
        self.assertEqual(self.typed(), GO_ON)

    def test_after_an_error_it_waits_longer(self):
        self.here(end="ERROR")
        self.sweep(5)
        self.assertEqual(self.typed(), [])
        self.sweep(6)
        self.assertEqual((self.typed(), self.asked), (GO_ON, ["gemini-4-helium"]))

    def test_a_used_up_quota_is_waited_for_and_asked_once(self):
        self.here(end="ERROR")
        self.reset = self.now + 3 * 86400
        self.assertIn("quota is used up", self.sweep(11)[0])
        self.sweep(60)
        self.assertEqual((self.typed(), len(self.asked)), ([], 1))
        self.now = self.reset
        self.sweep()
        self.assertEqual(self.typed(), GO_ON)

    def test_quota_that_is_back_early_is_not_waited_for(self):
        self.here(end="ERROR")
        self.reset = self.now + 3 * 86400
        self.sweep(11)
        self.reset = 0
        self.here()                                  # the owner paid and wrote; ten rounds later
        self.sweep()
        self.assertEqual(self.typed(), GO_ON)

    def test_a_line_that_brings_no_work_is_repeated_ever_more_seldom_and_not_for_ever(self):
        lines, at = 0, []
        for _ in range(24 * 60):
            self.sweep()
            if self.typed():
                at.append((self.now - NOW) // 60)
        self.assertEqual(at, [1, 3, 7, 15, 31, 63, 127, 255])
        self.assertTrue(json.loads((self.folder / "loop-c1.jsonl").read_text())["rests"])
        self.loop(False)                             # the owner wrote, it works again
        for n in range(1, 4):
            self.here(call="new %d" % n)
            self.sweep()
            lines += bool(self.typed())
        self.assertEqual(lines, 3)

    def test_the_quota_is_not_asked_while_a_draft_stands_there(self):
        self.here(end="ERROR")
        self.tmux.panes["%0"][3] = "> rozpísané\n────\nfooter\n"
        for _ in range(9):
            self.sweep(5)
        self.assertEqual((self.asked, self.typed()), ([], []))

    def test_only_into_agy_itself(self):
        self.tmux.panes["%0"][1] = "bash"            # agy was put aside with Ctrl-Z, its last picture still stands
        self.sweep(5)
        self.assertEqual(self.typed(), [])

    def test_a_window_somebody_reads_further_up_is_left_alone_for_half_an_hour(self):
        self.tmux.scrolled = True
        with mock.patch("watchdog._tmux_client_recent_input", side_effect=lambda _p, _r, now, veto_s: (now - NOW < veto_s, "")):
            self.sweep(5)
            self.assertEqual((self.typed(), self.tmux.scrolled), ([], True))
            self.sweep(26)
        self.assertEqual((self.typed(), self.tmux.scrolled), (GO_ON, False))

    def test_a_trial_run_types_nothing(self):
        self.now += 600
        self.assertEqual(agy_window.job(self.state, self.home, self.now, self.tmux, None, lambda: True, dry_run=True), [])
        self.assertEqual((self.typed(), self.state), ([], {}))

    def test_a_new_session_does_not_wait_for_the_quota_of_the_one_before(self):
        self.here(end="ERROR")
        self.reset = self.now + 3 * 86400
        self.sweep(11)
        self.here(pid=8)
        self.sweep(2)
        self.assertEqual(self.typed(), GO_ON)


class ComesBack(Box):
    def restart(self):
        self.boot, self.alive, self.tmux = "b2", False, Panes()

    def line(self):
        got = self.typed()
        self.assertEqual(got[-1][1], "Enter")
        self.words = shlex.split("".join(text for _pane, text in got[:-1]))      # a long line is typed in pieces
        return self.words

    def line_at(self, word):
        return self.words.index(word)

    def test_after_a_restart_with_its_conversation(self):
        self.here(busy=True)
        self.sweep()
        self.restart()
        self.assertIn("typed `agy`", self.sweep()[0])
        words = self.line()
        self.assertEqual(words[words.index("--conversation") + 1], "c1")
        self.assertEqual(words[words.index("--model") + 1], json.loads((self.folder / "here-c1.jsonl").read_text())["model"])
        self.assertIn("computer was restarted", words[-1])
        self.assertEqual(self.tmux.made[0][1][self.tmux.made[0][1].index("-s") + 1], "app")
        self.sweep()
        self.assertEqual(self.typed(), [])

    def test_one_at_rest_is_opened_without_a_word(self):
        (self.folder / "loop-c1.jsonl").unlink()
        self.here(busy=False)
        self.sweep()
        self.restart()
        self.sweep()
        self.assertEqual(self.line()[-1], "c1")

    def test_one_at_rest_comes_back_after_a_second_restart_too(self):
        (self.folder / "loop-c1.jsonl").unlink()
        self.here(busy=False)
        self.sweep()
        for boot in ("b2", "b3"):                    # no hook has run in it: the job finds the process itself
            self.restart()
            self.boot = boot
            self.sweep()
            self.assertEqual(self.line()[-1], "c1", boot)
            self.sweep()                             # the program is not up yet
            pane = next(iter(self.tmux.panes))
            self.tmux.panes[pane][1], self.alive = "agy", True
            self.sweep()
            self.assertEqual(self.typed(), [], boot)
            self.assertEqual(json.loads((self.folder / "here-c1.jsonl").read_text())["pid"], 9)

    def test_one_that_does_not_come_up_is_given_up(self):
        self.sweep()
        self.restart()
        self.sweep()
        self.typed()
        self.assertIn("did not come up", self.sweep(16)[0])
        self.assertEqual((self.typed(), list(self.folder.glob("here-*"))), ([], []))

    def test_a_restart_goes_on_with_what_was_open(self):
        for more, loop_there in (({"busy": True}, False), ({"busy": False, "idle": False}, False), ({"busy": False, "end": "ERROR"}, True)):
            self.setUp()
            if not loop_there:
                (self.folder / "loop-c1.jsonl").unlink()
            self.here(**more)
            self.sweep(0.5)
            self.restart()
            self.sweep()
            self.assertIn("computer was restarted", self.line()[-1], more)

    def test_not_all_windows_start_at_once_after_a_restart(self):
        self.sweep()
        self.restart()
        with mock.patch.object(sr, "spread", lambda: 90):
            self.sweep()
            self.sweep()
            self.assertEqual(self.typed(), [])
            self.sweep()
            self.assertTrue(self.typed())

    def test_nothing_is_typed_when_that_cannot_be_kept(self):
        self.sweep()
        self.restart()
        with mock.patch.object(self, "save", lambda: False):
            self.sweep()
        self.assertEqual(self.typed(), [])
        self.sweep()
        self.assertTrue(self.typed())

    def test_two_windows_and_a_new_conversation_in_one_of_them(self):
        self.tmux.panes["%1"] = ["other", "agy", self.app, READY]
        self.here(busy=False)
        self.here("c0", busy=False, at=self.now - 9)               # the one before in the same agy
        self.here("c2", busy=False, pid=8, pane="%1")
        self.sweep()
        self.assertEqual(sorted(p.name for p in self.folder.glob("here-*")), ["here-c1.jsonl", "here-c2.jsonl"])
        self.restart()
        self.sweep()
        self.assertEqual([(m[1][m[1].index("-s") + 1]) for m in self.tmux.made], ["app", "other"])

    def test_what_the_owner_closed_stays_closed(self):
        self.sweep()
        self.typed()
        self.alive = False
        self.tmux.panes["%0"][1:] = ["bash", self.app, SHELL]
        self.assertIn("ended by the owner", self.sweep()[0])
        self.restart()                               # also after a later restart
        self.sweep()
        self.assertEqual((self.typed(), self.tmux.made), ([], []))

    def test_what_was_not_running_before_the_restart_stays_away(self):
        self.restart()
        self.sweep()
        self.assertEqual((self.typed(), self.tmux.made), ([], []))

    def test_after_a_crash_and_not_a_third_time(self):
        for n in range(3):
            self.alive = True
            self.here(busy=True)
            self.sweep()
            self.typed()
            self.crash()
            self.lines = self.sweep()
            got = self.typed()
            self.assertEqual(bool(got), n < 2, n)
        self.assertIn("3 crashes within an hour", self.lines[0])
        self.assertEqual(len(self.state["agy_window"]["here-c1.jsonl"]["crashes"]), 3)

    def crash(self, at=0, pid=7):
        """What `agy/start.sh` leaves when agy did not end by itself; the words on the screen say nothing."""
        self.alive = False
        note = self.folder / ("crash-%d.jsonl" % pid)
        note.write_text("2\n")
        os.utime(note, (self.now + at, self.now + at))
        self.tmux.panes["%0"][1:] = ["bash", self.app, "> \n" + SHELL]

    def test_the_note_of_an_older_crash_does_not_count(self):
        self.here(busy=True)
        self.sweep()
        self.typed()
        self.crash(at=-600)
        self.assertIn("ended by the owner", self.sweep()[0])
        self.assertEqual(self.typed(), [])

    def test_a_crash_no_sweep_had_seen_running_counts_too(self):
        self.here(busy=True)
        self.crash()
        self.sweep()
        self.assertEqual(self.line()[self.line_at("--conversation") + 1], "c1")

    def test_a_crash_right_before_a_restart_is_a_restart(self):
        self.here(busy=True)
        self.sweep()
        self.crash()
        self.restart()                               # the panes have other owners now
        self.sweep()
        self.assertIn("computer was restarted", self.line()[-1])

    def test_the_crash_of_another_agy_in_the_window_does_not_open_the_closed_one(self):
        self.here(busy=False)
        self.sweep()
        self.here("c2", busy=False, pid=8, at=self.now + 9)            # c1 closed, c2 opened, crashed, all in one minute
        self.crash(at=20, pid=8)
        self.sweep()
        self.assertEqual(self.line()[self.line_at("--conversation") + 1], "c2")
        self.assertFalse((self.folder / "here-c1.jsonl").exists())

    def test_where_somebody_went_on_after_the_crash_nothing_is_opened_any_more(self):
        self.here(busy=False)
        for program in ("agy", "claude"):
            self.here(busy=False)
            self.alive = True
            self.sweep()
            self.typed()
            self.crash()
            self.tmux.panes["%0"][1:] = [program, self.app, READY]
            self.assertIn("somebody went on", self.sweep()[0])
            self.tmux.panes["%0"][1:] = ["bash", self.app, SHELL]     # and closed it later
            self.sweep()
            self.assertEqual(self.typed(), [], program)

    def test_while_the_box_shuts_down_nothing_is_decided(self):
        self.sweep()
        self.typed()
        self.alive, self.tmux.closing = False, True
        self.sweep()
        self.restart()
        self.sweep()
        self.assertTrue(self.typed())


class Quota(unittest.TestCase):
    def ask(self, *buckets):
        doc = {"command": {"data": {"groups": [{"buckets": [{"id": i, "remaining_fraction": f, "reset_time": t}]} for i, f, t in buckets]}}}
        return lambda *a, **k: mock.Mock(stdout=json.dumps(doc))

    def test_a_question_that_hangs_leaves_no_process(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.dict(os.environ, {"HOME": d}):
            agy = Path(d) / ".local/bin/agy"
            agy.parent.mkdir(parents=True)
            agy.write_text('#!/bin/bash\necho $$ > "$HOME/pid"\nexec sleep 30\n')
            agy.chmod(0o755)
            self.assertEqual(cli_agy.quota_reset("x", lambda argv, **k: subprocess.run(argv, **{**k, "timeout": 1})), 0)
            self.assertFalse(Path("/proc/" + (Path(d) / "pid").read_text().strip()).exists())

    def test_only_a_used_up_limit_of_that_model_counts(self):
        full, empty = ("gemini-weekly", 0.4, "2027-01-04T20:03:32Z"), ("gemini-5h", 0.0, "2026-12-30T01:00:00Z")
        other = ("claude-weekly", 0.0, "2027-01-05T00:00:00Z")
        self.assertEqual(cli_agy.quota_reset("gemini-4", self.ask(full, other)), 0)
        self.assertEqual(cli_agy.quota_reset("gemini-4", self.ask(full, empty, other)), 1798592400)
        self.assertGreater(cli_agy.quota_reset("unknown", self.ask(full, other)), 0)
        for broken in (lambda *a, **k: mock.Mock(stdout="not signed in"), mock.Mock(side_effect=OSError)):
            self.assertEqual(cli_agy.quota_reset("gemini-4", broken), 0)


class AfterAnError(unittest.TestCase):
    def stop(self, reset=0, **agy):
        with mock.patch.object(hook_adapter.time, "sleep") as slept, mock.patch.object(cli_agy, "quota_reset", lambda model: reset), \
                mock.patch.object(hook_adapter, "checks", return_value=([], None)), mock.patch.object(hook_adapter, "peer_messages", return_value=[]), \
                tempfile.TemporaryDirectory() as d, mock.patch.object(hook_adapter, "STATE", Path(d)):
            got = hook_adapter.at_stop({"conversationId": "c", "rootConversationId": "c", "terminationReason": "ERROR", "error": "EOF", **agy})
        return got["decision"], slept.called

    def test_what_it_writes_about_the_window(self):
        doc, me = {"conversationId": "c", "invocationNum": 1}, os.getpid()
        with tempfile.TemporaryDirectory() as d, mock.patch.object(hook_adapter, "STATE", Path(d)), mock.patch.dict(os.environ, {"TMUX_PANE": "%0"}):
            for event, pid, busy in (("PreInvocation", me, True), ("Stop", 0, True), ("SessionStart", me, False)):
                with mock.patch.object(hook_adapter, "agy_process", return_value=(pid, "5")), mock.patch.object(hook_adapter, "at_stop", return_value={"decision": "stop"}):
                    hook_adapter.answer(event, doc)      # process 0: agy ended while the hook ran, nothing is overwritten
                got = json.loads((Path(d) / "here-c.jsonl").read_text())
                self.assertEqual((got["pid"], got["busy"]), (me, busy), event)

    def test_it_tries_again_but_not_without_quota(self):
        self.assertEqual(self.stop(), ("continue", True))
        self.assertEqual(self.stop(reset=9e9), ("stop", False))
        self.assertEqual(self.stop(rootConversationId="other"), ("stop", False))
        self.assertEqual(self.stop(terminationReason="USER_CANCELED"), ("stop", False))
        self.assertEqual(self.stop(terminationReason="MAX_FORCED_INVOCATIONS"), ("stop", False))

    def test_the_words_of_the_watchdog_are_not_the_owners(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(hook_adapter, "STATE", Path(d)):
            for ours in (loop.GO_ON, loop.REOPENED):
                self.assertIsNone(hook_adapter.new_prompt({"conversationId": "c", "lastUserInput": ours}, []))
            self.assertEqual(hook_adapter.new_prompt({"conversationId": "c", "lastUserInput": "pokračuj"}, []), "pokračuj")


if __name__ == "__main__":
    unittest.main()
