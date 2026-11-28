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
        notify.record_question("888410", "777410", SID, CWD, now=self.qts,
                               path=self.qpath, question="Preniesť súbory?")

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
        self.assertNotIn("888410", notify.load_questions(self.qpath))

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
        self.assertIn("888410", notify.load_questions(self.qpath))

    def test_queued_human_answer_before_the_ping_keeps_it(self):
        self.assertEqual(self._run([_queued(self.qts - 600, "1", "human")]), [])
        self.assertIn("888410", notify.load_questions(self.qpath))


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
