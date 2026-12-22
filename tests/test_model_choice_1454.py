"""#1454, #1527: a model somebody picked is a choice; only a switch Claude Code made itself blocks.

tuke, 8.12.2026: the owner typed `/model sonnet`, and the #1203 guard blocked every tool call.
22.12.2026: all 15 blocks of two months hit a chosen model, so the guard asks for the marker now.
"""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "tests"))

import model_fallback as mf  # noqa: E402
from test_model_fallback_1203 import MANAGED, _assistant, _marker, _model_cmd, _user  # noqa: E402

SONNET = "claude-sonnet-5-5"


def _write(testcase, entries, prefix=""):
    d = tempfile.mkdtemp(prefix="mc1454-")
    testcase.addCleanup(lambda: __import__("shutil").rmtree(d, True))
    p = os.path.join(d, "sess.jsonl")
    with open(p, "w", encoding="utf-8") as fh:
        fh.write(prefix)
        for e in entries:
            fh.write(json.dumps(e) + "\n")
    return p


FELL = "claude-opus-4-8"


class FallbackInForce(unittest.TestCase):
    def verdict(self, entries, **kw):
        return mf.verdict(mf.tail_state(_write(self, entries), **kw), MANAGED)

    def test_a_model_without_a_marker_is_a_choice(self):
        for entries in ([_assistant(SONNET)], [_model_cmd("sonnet"), _assistant(SONNET)],
                        [_assistant(MANAGED), _assistant(FELL, uuid="b")]):
            self.assertIsNone(self.verdict(entries))

    def test_a_marker_blocks_until_another_model_answers(self):
        self.assertEqual(self.verdict([_marker()])["kind"], "marker")
        self.assertEqual(self.verdict([_marker(), _assistant(FELL, uuid="b")])["kind"], "model")
        self.assertIsNone(self.verdict([_marker(), _assistant(MANAGED, uuid="b")]))

    def test_a_marker_after_the_choice_blocks(self):
        self.assertIsNotNone(self.verdict([_model_cmd("sonnet"), _assistant(SONNET), _marker(frm=SONNET, uuid="m2"),
                                           _assistant(FELL, uuid="d")]))

    def test_a_chosen_model_after_the_marker_ends_it(self):
        menu = [_model_cmd(""), _user("<local-command-stdout>Set model to `Opus 4.8` and saved as your default "
                                      "for new sessions</local-command-stdout>")]
        for choice in ([_model_cmd("sonnet")], [_model_cmd(MANAGED)], [_model_cmd(FELL)], menu):
            self.assertIsNone(self.verdict([_marker()] + choice), choice)
            self.assertIsNone(self.verdict([_marker()] + choice + [_assistant(FELL, uuid="e")]), choice)

    def test_a_typo_or_a_question_is_no_choice(self):
        for args in ("", "status", "claude-opus-5.6", "?"):
            self.assertIsNotNone(self.verdict([_marker(), _model_cmd(args), _assistant(FELL, uuid="e")]), args)

    def test_the_marker_outlives_the_tail(self):
        """One row of 400 KB (real transcripts have them) pushed the marker out, and work went on."""
        p = _write(self, [_marker(), _assistant(FELL, uuid="b")])
        self.assertIsNotNone(mf.verdict(mf.tail_state(p, max_bytes=4096), MANAGED))
        self.add(p, _user("x" * 9000), _assistant(FELL, uuid="c"))
        self.assertIsNotNone(mf.verdict(mf.tail_state(p, max_bytes=4096), MANAGED))
        self.add(p, _model_cmd(FELL), _assistant(FELL, uuid="d"))
        self.assertIsNone(mf.verdict(mf.tail_state(p, max_bytes=4096), MANAGED))
        self.add(p, _user("x" * 9000), _assistant(FELL, uuid="e"))
        self.assertIsNone(mf.verdict(mf.tail_state(p, max_bytes=4096), MANAGED))
        self.assertEqual(os.listdir(os.path.dirname(p)), ["sess.jsonl"])

    def test_a_choice_counts_before_its_first_reply(self):
        """A pasted picture between `/model` and the reply is one row larger than the tail."""
        p = _write(self, [_marker(), _assistant(FELL, uuid="b")])
        self.assertIsNotNone(mf.verdict(mf.tail_state(p, max_bytes=4096), MANAGED))
        self.add(p, _model_cmd(FELL))
        self.assertIsNone(mf.verdict(mf.tail_state(p, max_bytes=4096), MANAGED))
        self.add(p, _user("x" * 9000), _assistant(FELL, uuid="c"))
        self.assertIsNone(mf.verdict(mf.tail_state(p, max_bytes=4096), MANAGED))

    def test_a_fallback_onto_the_managed_model_stops_no_work(self):
        entries = [_marker(frm="claude-fable-5-2", to=MANAGED), _assistant(MANAGED, uuid="b")]
        self.assertIsNone(self.verdict(entries))
        self.assertTrue(mf.transcript_model(_write(self, entries))[1])          # the footer still tells it

    def add(self, path, *entries):
        with open(path, "a", encoding="utf-8") as fh:
            fh.write("".join(json.dumps(e) + "\n" for e in entries))

    def test_a_folder_that_cannot_be_written_leaves_the_tail(self):
        p = _write(self, [_marker(), _assistant(FELL, uuid="b")])
        os.mkdir(p + mf.FALLBACK_SUFFIX)
        self.assertIsNotNone(mf.verdict(mf.tail_state(p), MANAGED))


if __name__ == "__main__":
    unittest.main()
