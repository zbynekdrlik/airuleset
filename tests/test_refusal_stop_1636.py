"""#1636 — a session whose request Claude Code's safeguards refused gets no text from a machine.

songplayer, 30.12.2026: job 1 took the refusal for an outage and typed `continue` every few minutes. Each one was refused
again, sent the whole conversation again, and counted as the first try, because the text ends with a new request number.
"""
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import test_autocompact_thrash_1260 as thrash_tests  # noqa: E402
import test_thrash_review2_1260 as goal_tests  # noqa: E402
import watchdog  # noqa: E402
from watchdog import goal, nudge_gate, owner_stop, thrash, wedge  # noqa: E402


def refused(n=1, **more):
    """The row as Claude Code 2.1.358 writes it."""
    text = ("API Error: Opus 5.6's safeguards flagged this message. Claude Code can't respond to this message with Opus 5.6.\n"
            "Request ID: req_011CiY1ZRQ%d\nMessage ID: msg_011CiY1ZRU%d" % (n, n))
    return {"type": "assistant", "isApiErrorMessage": True, "error": "invalid_request", "timestamp": "2026-12-30T14:18:12.000Z",
            "message": {"role": "assistant", "model": "<synthetic>", "stop_reason": "refusal", "content": [{"type": "text", "text": text}]}, **more}


def overloaded(n):
    return {"type": "assistant", "isApiErrorMessage": True, "message": {
        "role": "assistant", "content": [{"type": "text", "text": "API Error: 529 Overloaded. Request ID: req_01%d" % n}]}}


SAID = {"type": "user", "message": {"role": "user", "content": "continue"}}


class Sweeps(thrash_tests.JobOneNeverContinuesAThrash):
    test_thrash_stop_gets_no_continue_on_any_sweep = test_a_529_still_gets_its_continue = None

    def sweeps(self, *rows_of_each):
        """Run a sweep every five minutes; the transcript has one more row each time."""
        now, cwd, rows = 1_000_000, "/devel/app", []
        self.fake, self.logs = thrash_tests._FakeTmux("%5\tclaude\t" + cwd + "\n"), []
        for i, more in enumerate(rows_of_each):
            rows += more
            self._transcript(cwd, rows, 301, now + i * 310)
            self.logs += self.w.run_once(now=now + i * 310, **self._kw(self.fake))
        return self.fake.continues_sent()

    def test_a_refusal_gets_no_continue_and_one_line(self):
        self.assertEqual(self.sweeps([refused(1)], [], [], []), 0)
        self.assertEqual(len([ln for ln in self.logs if "refused" in ln]), 1, self.logs)
        self.assertEqual(self.sweeps([SAID, refused(2)], [SAID, refused(3)]), 0)

    def test_a_persons_words_do_not_make_an_outage_of_it(self):
        """They wrote, and no answer was written down: `continue` would be typed for the old refusal, again and again."""
        self.assertEqual(self.sweeps([refused(1), {"type": "user", "message": {"role": "user", "content": "rob #12"}}], [], [], []), 0)

    def test_the_same_error_under_new_numbers_is_one_episode(self):
        # 300 s apart three times, then 600, 1200, ...: ten sweeps of 310 s, not ten tries
        self.assertEqual(self.sweeps(*[[SAID, overloaded(i)] for i in range(10)]), 5)


class Held(thrash_tests.JobOneNeverContinuesAThrash):
    test_thrash_stop_gets_no_continue_on_any_sweep = test_a_529_still_gets_its_continue = None

    def held(self, *rows):
        return thrash.held(self._transcript("/devel/app", rows, 1, 1_000_000))

    def test_nothing_else_is_typed_there_until_it_works_again(self):
        self.assertTrue(self.held(refused()))
        self.assertTrue(self.held(refused(), SAID))
        self.assertTrue(self.held(thrash_tests.THRASH_ENTRY))
        self.assertFalse(self.held(refused(), SAID, {"type": "assistant", "message": {"role": "assistant", "content": [{"type": "text", "text": "Hotovo."}]}}))
        self.assertFalse(self.held(overloaded(1)))
        # only the row that stands last says it
        self.assertFalse(self.held(refused(), SAID, overloaded(1)))

    def test_a_person_goes_on_from_it_a_machine_does_not(self):
        """A limit that stands only on the screen after the person's words is resumed as before."""
        def said(text):
            return {"type": "user", "message": {"role": "user", "content": text}}
        self.assertFalse(self.held(refused(), said("nechaj to tak a rob #12")))
        for text in ("continue", "<task-notification>x</task-notification>", "[Request interrupted by user]"):
            self.assertTrue(self.held(refused(), said(text)), text)
        self.assertTrue(self.held(refused(), said("skús to inak"), refused(2)))
        # a full context is not cured by words, also when its banner reads differently one day
        other = {**thrash_tests.THRASH_ENTRY, "message": {"role": "assistant", "content": [{"type": "text", "text": "The context is full."}]}}
        self.assertTrue(self.held(other, said("rob #12")))
        self.assertTrue(self.held(refused(), {"type": "user", "message": "text"}))

    def test_a_text_that_is_not_there_raises_nothing(self):
        row = refused()
        row["message"]["content"][0]["text"] = None
        self.assertFalse(self.held(row))

    def test_the_words_of_the_text_are_not_what_counts(self):
        plain = refused()
        plain["message"]["content"][0]["text"] = "This one cannot be answered."
        self.assertTrue(self.held(plain))
        del plain["message"]["stop_reason"]
        self.assertFalse(self.held(plain))

    def test_the_notice_names_the_reason(self):
        for row, word in ((refused(), "odmietol"), (thrash_tests.THRASH_ENTRY, "thrashing")):
            sent, tpath = [], self._transcript("/devel/app", [row], 1, 1_000_000)
            thrash.hold({}, "k", {}, "app", [], lambda text, **k: sent.append(text), None, "d", False, tpath)
            self.assertIn(word, sent[0])


class Texts(unittest.TestCase):
    def test_two_errors_are_compared_without_their_numbers(self):
        same = [watchdog.error_hash(e["message"]["content"][0]["text"]) for e in (overloaded(1), overloaded(2))]
        self.assertEqual(same[0], same[1])
        self.assertNotEqual(watchdog.error_hash("API Error: 529 Overloaded"), watchdog.error_hash("API Error: 500"))

    def test_a_row_of_another_shape_is_no_refusal(self):
        for message in ("text", [], 7, None):
            self.assertFalse(thrash._is_refusal({"message": message}))


class EveryWayIn(unittest.TestCase):
    """One gate stands in front of every key: a sweep knows which session each pane runs, also when two share a folder."""

    CWD = "/home/newlevel/devel/app"

    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.projects, self.sent, self.logs = Path(d.name), [], []
        self.addCleanup(owner_stop.reset)
        owner_stop.reset()

    def pane(self, pid, *rows, name="s1", age=120):
        """`pid` runs a session with these rows, as `owner_stop.refresh` maps it."""
        tpath = goal_tests._write(self.projects / watchdog.encode_project_dir(self.CWD) / (name + ".jsonl"), list(rows), age, time.time())
        owner_stop._PANES[pid] = {"cwd": self.CWD, "tpath": Path(tpath), "sid": name, "prev": None, "state": {}, "rec": None, "prev_rec": None}
        return str(tpath)

    def run_(self, argv, timeout=8):
        if argv[:2] == ["tmux", "send-keys"]:
            self.sent.append(argv)
        return ""

    def key(self, pid, kind, **more):
        return watchdog.keys(pid, "Enter", kind=kind, nudge="resume", run=self.run_, logs=self.logs, **more)

    def test_no_kind_of_machine_key_goes_in(self):
        self.pane("%5", refused())
        for kind in ("continue", "send", "goal", "draft", "stash", "type", "user-draft"):
            self.assertFalse(self.key("%5", kind), kind)
        self.assertEqual(self.sent, [])
        self.assertIn("refused", self.logs[0])

    def test_the_owner_and_what_only_tidies_up_go_in(self):
        self.pane("%5", refused())
        self.assertTrue(self.key("%5", "continue", user_authored=True))
        for kind in ("janitor", "undo", "open-session"):
            self.assertTrue(self.key("%5", kind), kind)

    def test_two_windows_in_one_folder_are_told_apart(self):
        old = self.pane("%5", refused(), age=600)
        new = self.pane("%6", {"type": "assistant", "message": {"role": "assistant", "content": [{"type": "text", "text": "Hotovo."}]}}, name="s2")
        # the caller's guess is the newest file of the folder, for both
        self.assertEqual((thrash.pane_stop("%5", new), thrash.pane_stop("%6", old)), ("refused", None))
        self.assertFalse(watchdog.send_verified("%5", "nudge", self.run_, new, sleep_fn=lambda s: None, nudge="resume"))
        self.assertEqual(self.sent, [])

    def runs(self, pid, sid):
        """What Claude Code itself writes down about the pane, as `start_again.observe` reads it."""
        live = owner_stop._SWEEP.setdefault("state", {}).setdefault("start_again", {}).setdefault("live", {})
        live[sid] = {"pane": pid, "cwd": self.CWD}
        owner_stop._SWEEP["projects_dir"] = self.projects

    def test_a_new_conversation_in_the_same_window_counts(self):
        """`/clear` keeps the process, so the map by the start of the process still names the old conversation."""
        works = {"type": "assistant", "message": {"role": "assistant", "content": [{"type": "text", "text": "Hotovo."}]}}
        new = self.pane("%5", works, name="new")
        old = self.pane("%5", refused(), name="old")
        self.assertEqual(thrash.pane_stop("%5", new), "refused")
        self.runs("%5", "new")
        self.assertIsNone(thrash.pane_stop("%5", old))
        # the other way round, and a conversation in which nothing was said yet
        self.runs("%6", "old")
        self.assertEqual(thrash.pane_stop("%6", new), "refused")
        self.runs("%7", "empty")
        self.assertIsNone(thrash.pane_stop("%7", old))

    def test_the_record_names_another_folder_than_the_transcript(self):
        """Claude Code went on in a worktree of the project."""
        self.pane("%5", refused(), name="here")
        self.runs("%5", "here")
        owner_stop._SWEEP["state"]["start_again"]["live"]["here"]["cwd"] = self.CWD + "/.claude/worktrees/x"
        self.assertEqual(thrash.pane_stop("%5"), "refused")

    def test_two_records_of_one_pane(self):
        """One was suspended; the pane shows the one that was written to last."""
        works = {"type": "assistant", "message": {"role": "assistant", "content": [{"type": "text", "text": "Hotovo."}]}}
        self.pane("%5", refused(), name="a", age=900)
        self.pane("%5", works, name="b", age=10)
        self.pane("%5", refused(), name="c", age=600)
        for sid in "abc":
            self.runs("%5", sid)
        self.assertIsNone(thrash.pane_stop("%5"))

    def test_a_goal_waits_outside(self):
        """The owner's own `/autopilot`, recorded before the refusal."""
        goal_tests._isolate_goal_state(self)
        goal_tests._write(self.projects / goal_tests._encode(self.CWD) / (goal_tests.SID + ".jsonl"), [refused()], 120, time.time())
        tmux = goal_tests.DeliverGoalFakeTmux([("%9", "claude", self.CWD, "111")], goal_tests.GOAL_IDLE_CAP)
        with mock.patch.object(watchdog, "_goal_autoarm_recent_human_activity", return_value=(False, "")):
            word = goal.deliver_goal(goal_tests.SID, self.CWD, "/goal keep working", "full", run=tmux,
                                     projects_dir=self.projects, sleep_fn=lambda s: None, origin="self-callback")
        self.assertEqual((word, tmux.sent), ("skip:stopped", []))
        self.assertNotIn(word, goal._GOAL_KEYSTROKE_SKIPS)
        self.assertNotIn(word, goal._GOAL_TERMINAL_WORDS)

    def test_clearing_a_goal_waits_too_and_is_no_try(self):
        self.pane("%5", refused())
        word = goal._deliver_goal_clear("%5", "/goal clear", self.run_, goal_tests.GOAL_IDLE_CAP, {}, time.time(), lambda s: None, self.logs)
        self.assertIn(word, goal._QDISARM_TRANSIENT_SKIPS)
        self.assertEqual(self.sent, [])

    def test_a_nudge_left_in_the_box_is_not_sent_the_owners_reply_is(self):
        for box, goes in (("nudge: [resume] read the file", False), ("pokračuj inak", True)):
            self.pane("%5", refused())
            self.sent.clear()
            state, cap = {}, "● Hotovo.\n" + "─" * 40 + "\n❯ " + box + "\n" + "─" * 40 + "\n  ⏵⏵ bypass permissions on\n"
            with mock.patch.object(watchdog, "_is_dreply_machine_text", return_value=goes), mock.patch.object(watchdog, "pane_in_mode", return_value=False):
                for i in range(4):
                    wedge.prompt_wedge_check(time.time() + 60 * i, state, "%5", cap, time.time() - 900, None, "app", lambda *a, **k: None, run=self.run_, cwd=self.CWD)
            self.assertEqual(bool(self.sent), goes, box)

    def test_a_held_nudge_is_no_failed_one(self):
        """A wave of new tickets stays due: held, not swallowed."""
        self.pane("%5", refused())
        state, out = {}, {}
        for _ in range(3):
            watchdog.send_verified("%5", "nudge", self.run_, "x.jsonl", sleep_fn=lambda s: None, nudge="queue-arrival", state=state, out=out, logs=self.logs)
        self.assertTrue(out["pane_budget_held"])
        self.assertEqual(len(self.logs), 1, "one line for one refusal")
        why, first = nudge_gate.pre_send_hold(state, "%5", "card", time.time())
        self.assertIn("refused", why)
        self.assertTrue(first)
        self.assertIsNone(nudge_gate.pre_send_hold(state, "%5", "card", time.time(), owner=True))


class AfterALimit(thrash_tests.JobOneNeverContinuesAThrash):
    test_thrash_stop_gets_no_continue_on_any_sweep = test_a_529_still_gets_its_continue = None

    def test_the_limit_job_lets_go_of_a_refused_window(self):
        """The banner of the limit is still on the screen when the first `continue` after the reset is refused."""
        now, cwd = 1_000_000, "/devel/app"
        self._transcript(cwd, [refused()], 301, now)
        fake = thrash_tests._FakeTmux("%5\tclaude\t" + cwd + "\n")
        import json
        key = "sesslimit:" + self._SID
        with open(self.state, "w") as f:
            json.dump({key: {"resets_at": now - 600, "pinged": True, "continued": False, "first_seen": now - 9000, "last_seen": now, "attempts": 0, "gave_up": False}}, f)
        with mock.patch.object(self.w, "pane_session_limited", return_value=True):
            for i in range(6):
                os.utime(self._transcript(cwd, [refused()], 301, now + i * 600))
                logs = self.w.run_once(now=now + i * 600, **self._kw(fake))
                self.assertFalse([ln for ln in logs if ln.startswith("session-limit")], logs)
        self.assertEqual(fake.continues_sent(), 0)
        self.assertFalse([p for p in self.pings if "nepodarilo" in p[0]], self.pings)
