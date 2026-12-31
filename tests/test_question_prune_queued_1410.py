"""#1410 — a ❓ answer the owner types while the session is still working.

Claude Code writes such a prompt as a top-level `attachment` record of type
`queued_command` (origin.kind "human"), never as a `user` record. The answered
question must still leave the map; a queued task notification or peer message
(non-human origin) must not count as an answer.
"""

import json
import sys
import time
import unittest
import unittest.mock as m
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import notify
import watchdog as wd

CWD = "/home/x/devel/demo"
SID = "aaaabbbb-cccc-4ddd-8eee-ffff00001410"


def _iso(epoch):
    return datetime.fromtimestamp(epoch, tz=timezone.utc).strftime(
        "%Y-%m-%dT%H:%M:%S.000Z")


def _queued(epoch, prompt, kind):
    return {"type": "attachment", "timestamp": _iso(epoch),
            "attachment": {"type": "queued_command", "prompt": prompt,
                           "commandMode": "prompt", "origin": {"kind": kind},
                           "timestamp": _iso(epoch), "humanTurn": kind == "human"}}


class QueuedAnswerPrunes(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.qpath = str(Path(self.tmp.name) / "q.json")
        p = m.patch.object(notify, "_questions_path", lambda: self.qpath)
        p.start()
        self.addCleanup(p.stop)
        self.projects = Path(self.tmp.name) / "projects"
        self.now = time.time()
        self.qts = self.now - 3600
        notify.record_question(SID, CWD, "Preniesť súbory?", now=self.qts, path=self.qpath)

    def _run(self, entries):
        d = self.projects / wd.encode_project_dir(CWD)
        d.mkdir(parents=True, exist_ok=True)
        (d / (SID + ".jsonl")).write_text(
            "\n".join(json.dumps(e) for e in entries) + "\n")
        return wd.prune_answered_questions(self.now,
                                           projects_dir=str(self.projects))

    def test_queued_human_answer_after_the_ping_prunes(self):
        logs = self._run([_queued(self.qts + 600, "1", "human")])
        self.assertTrue(any("pruned" in ln for ln in logs), logs)
        self.assertNotIn("suppressed:" + SID, notify.load_questions(self.qpath))

    def test_queued_machine_messages_never_count(self):
        logs = self._run([
            _queued(self.qts + 600, "<task-notification>\n<task-id>x</task-id>",
                    "task-notification"),
            _queued(self.qts + 700, '<channel source="plugin:peer:peer">hi',
                    "channel"),
            _queued(self.qts + 800, "stuck-check: re-check", "human"),
            _queued(self.qts + 900, "<task-notification>\n<task-id>y</task-id>",
                    "human"),
        ])
        self.assertEqual(logs, [])
        self.assertIn("suppressed:" + SID, notify.load_questions(self.qpath))

    def test_queued_human_answer_before_the_ping_keeps_it(self):
        self.assertEqual(self._run([_queued(self.qts - 600, "1", "human")]), [])
        self.assertIn("suppressed:" + SID, notify.load_questions(self.qpath))

    # #1511: the owner answered 28 s after the ping and the footer still counted it.
    def _sent(self, at, text="1", source="typed"):
        return {"type": "user", "timestamp": _iso(at), "promptSource": source,
                "message": {"role": "user", "content": text}}

    def _enqueue(self, at, text="1"):
        return {"type": "queue-operation", "operation": "enqueue", "timestamp": _iso(at),
                "content": text}

    def test_a_quick_answer_prunes(self):
        for entry in (self._sent(self.qts + 4), _queued(self.qts + 4, "1", "human")):
            with self.subTest(type=entry["type"]):
                notify.record_question(SID, CWD, "Preniesť súbory?", now=self.qts, path=self.qpath)
                self.assertTrue(any("pruned" in ln for ln in self._run([entry])))

    def test_a_prompt_typed_before_the_ping_and_delivered_after_it_keeps_it(self):
        typed, sent = self.qts - 3, self.qts + 45
        self.assertEqual(self._run([self._enqueue(typed), self._sent(sent, source="queued")]), [])
        self.assertEqual(self._run([self._enqueue(typed), self._sent(sent, source=None)]), [])

    def test_a_queued_answer_counts_from_the_moment_it_was_typed(self):
        entries = [self._enqueue(self.qts + 6), self._sent(self.qts + 9, source="queued")]
        self.assertTrue(any("pruned" in ln for ln in self._run(entries)))

    def test_the_same_text_queued_earlier_does_not_date_a_typed_answer(self):
        entries = [self._enqueue(self.qts - 900), self._sent(self.qts + 9)]
        self.assertEqual(len(self._run(entries)), 1)

    def test_an_interrupt_is_no_answer(self):
        self.assertEqual(self._run([self._sent(self.qts + 7, text="[Request interrupted by user]")]), [])

    def test_a_shell_command_is_no_answer(self):
        for text in ("<bash-input>ls</bash-input>", "<bash-stdout>a</bash-stdout><bash-stderr></bash-stderr>"):
            self.assertEqual(self._run([self._sent(self.qts + 7, text=text)]), [])

    def test_what_the_session_asked_meanwhile_is_not_taken(self):
        """The prune has read the map; the session answers itself to the next question before it drops the old one."""
        real = notify.drop_question

        def drop(key, **kw):
            notify.record_question(SID, CWD, "Nová otázka?", now=self.now, path=self.qpath)
            return real(key, **kw)
        with m.patch.object(notify, "drop_question", drop):
            self._run([self._sent(self.qts + 7)])
        self.assertEqual([e["question"] for e in notify.load_questions(self.qpath).values()], ["Nová otázka?"])

    def test_a_queued_prompt_of_unknown_typing_time_never_counts(self):
        self.assertEqual(self._run([self._sent(self.qts + 45, source="queued")]), [])


class SiblingPredicateAgrees(unittest.TestCase):
    """The per-entry `_is_genuine_human_prompt` (streak breaks, own-queue
    arrival) reads a queued answer exactly like `_last_human_prompt_ts`."""

    def test_queued_human_answer_is_genuine(self):
        self.assertTrue(wd._is_genuine_human_prompt(_queued(0, "1", "human")))

    def test_queued_list_prompt_is_genuine(self):
        e = _queued(0, [{"type": "text", "text": "áno, sprav to"}], "human")
        self.assertTrue(wd._is_genuine_human_prompt(e))

    def test_queued_non_human_origin_is_not(self):
        self.assertFalse(wd._is_genuine_human_prompt(
            _queued(0, "1", "task-notification")))

    def test_other_attachment_types_are_not(self):
        e = {"type": "attachment", "attachment": {
            "type": "prompt_snapshot", "prompt": "x", "origin": {"kind": "human"}}}
        self.assertFalse(wd._is_genuine_human_prompt(e))


if __name__ == "__main__":
    unittest.main()
