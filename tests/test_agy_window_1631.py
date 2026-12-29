"""#1631: the loop of agy goes on where agy lets go of it, and its session comes back after a restart or a crash."""
import json
import os
import shlex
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
        if argv[-1] == "#{session_name}":
            return self.panes[argv[-2]][0] + "\n"
        return super().__call__(argv, **kw)


class Box(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.folder = (self.home / cli_switch.HERE).parent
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

    def here(self, **more):
        (self.folder / "here.json").write_text(json.dumps({
            "cwd": self.app, "pane": "%0", "pid": 7, "start": "5", "boot": "b1", "conversation": "c1", "loop": "loop-c1.jsonl",
            "busy": False, "idle": True, "end": "NO_TOOL_CALL", "model": "gemini-4-helium", "at": self.now, **more}))

    def loop(self, rests):
        (self.folder / "loop-c1.jsonl").write_text(json.dumps({"rests": rests}))

    def quota(self, model):
        self.asked.append(model)
        return self.reset

    def sweep(self, minutes=1):
        self.now += 60 * minutes
        return agy_window.job(self.state, self.home, self.now, self.tmux, lambda s: None, lambda: True, quota=self.quota)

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

    def test_the_eleventh_go_on_that_agy_dropped_is_the_end_of_a_turn(self):
        self.here(busy=True, event="Stop")
        self.sweep()
        self.assertEqual(self.typed(), GO_ON)
        self.here(busy=True, event="PreInvocation")
        self.sweep(30)                               # the model or a long command works
        self.assertEqual(self.typed(), [])

    def test_not_when_something_else_ended_it(self):
        for more in ({"busy": True}, {"idle": False}, {"end": "USER_CANCELED"}, {"loop": "loop-c2.jsonl"}):
            self.here(**more)
            self.sweep(5)
            self.assertEqual(self.typed(), [], more)
        self.here()
        self.loop(True)
        self.sweep(5)
        self.assertEqual(self.typed(), [])

    def test_not_into_a_question_or_under_somebodys_hands(self):
        for screen in ("> napísané, neodoslané\n────\nfooter\n", "Do you trust the contents of this project?\n> Yes, I trust this folder\n  No, exit\n", ""):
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
        return shlex.split("".join(text for _pane, text in got[:-1]))      # a long line is typed in pieces

    def test_after_a_restart_with_its_conversation(self):
        self.here(busy=True)
        self.sweep()
        self.restart()
        self.assertIn("typed `agy`", self.sweep()[0])
        words = self.line()
        self.assertEqual(words[words.index("--conversation") + 1], "c1")
        self.assertIn("computer was restarted", words[-1])
        self.assertEqual(self.tmux.made[0][1][self.tmux.made[0][1].index("-s") + 1], "app")
        self.sweep()
        self.assertEqual(self.typed(), [])

    def test_one_at_rest_is_opened_without_a_word(self):
        (self.folder / "loop-c1.jsonl").unlink()
        self.sweep()
        self.restart()
        self.sweep()
        self.assertEqual(self.line()[-1], "c1")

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
            self.alive = False
            self.tmux.panes["%0"][1:] = ["bash", self.app, "Segmentation fault (core dumped)\n" + SHELL]
            self.sweep()
            got = self.typed()
            self.assertEqual(bool(got), n < 2, n)
        self.assertEqual(len(self.state["agy_window"]["crashes"]), 3)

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

    def test_it_tries_again_but_not_without_quota(self):
        self.assertEqual(self.stop(), ("continue", True))
        self.assertEqual(self.stop(reset=9e9), ("stop", False))
        self.assertEqual(self.stop(rootConversationId="other"), ("stop", False))
        self.assertEqual(self.stop(terminationReason="USER_CANCELED"), ("stop", False))
        self.assertEqual(self.stop(terminationReason="MAX_FORCED_INVOCATIONS"), ("stop", False))

    def test_the_words_of_the_watchdog_are_not_the_owners(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(hook_adapter, "STATE", Path(d)):
            self.assertIsNone(hook_adapter.new_prompt({"conversationId": "c", "lastUserInput": loop.GO_ON}, []))
            self.assertEqual(hook_adapter.new_prompt({"conversationId": "c", "lastUserInput": "pokračuj"}, []), "pokračuj")


if __name__ == "__main__":
    unittest.main()
