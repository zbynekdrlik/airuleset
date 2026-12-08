"""#1454: a model the owner picks with `/model` is his choice, not a fallback.

tuke, 8.12.2026: the owner typed `/model sonnet`; the first Sonnet reply cleared
the pending `/model` and the #1203 guard blocked every tool call ("táto session
beží na Sonnet 5.5, nie na Opus 5.5"). A Claude Code fallback marker AFTER the
choice still blocks, and the choice survives the bounded tail read.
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


class OwnerChoice(unittest.TestCase):
    def test_work_on_the_chosen_model_is_not_blocked(self):
        p = _write(self, [_assistant(MANAGED), _model_cmd("sonnet"),
                          _assistant(SONNET, uuid="b"), _assistant(SONNET, uuid="c")])
        self.assertIsNone(mf.verdict(mf.tail_state(p), MANAGED))

    def test_full_model_id_choice_counts_too(self):
        p = _write(self, [_model_cmd(SONNET), _assistant(SONNET)])
        self.assertIsNone(mf.verdict(mf.tail_state(p), MANAGED))

    def test_a_fallback_after_the_choice_still_blocks(self):
        p = _write(self, [_model_cmd("sonnet"), _assistant(SONNET),
                          _marker(frm=SONNET, to="claude-opus-4-8", uuid="m2"),
                          _assistant("claude-opus-4-8", uuid="d")])
        v = mf.verdict(mf.tail_state(p), MANAGED)
        self.assertIsNotNone(v)
        self.assertTrue(v["proven"])

    def test_a_silent_switch_away_from_the_choice_still_blocks(self):
        p = _write(self, [_model_cmd("sonnet"), _assistant(SONNET),
                          _assistant("claude-opus-4-8", uuid="d")])
        self.assertIsNotNone(mf.verdict(mf.tail_state(p), MANAGED))

    def test_choosing_after_a_fallback_supersedes_the_marker(self):
        p = _write(self, [_marker(), _assistant("claude-opus-4-8"), _model_cmd("sonnet"),
                          _assistant(SONNET, uuid="e")])
        self.assertIsNone(mf.verdict(mf.tail_state(p), MANAGED))

    def test_no_choice_keeps_the_1203_block(self):
        p = _write(self, [_assistant(MANAGED), _assistant(SONNET, uuid="b")])
        self.assertIsNotNone(mf.verdict(mf.tail_state(p), MANAGED))

    def test_choice_survives_the_bounded_tail(self):
        filler = "".join(json.dumps(_user("x" * 500)) + "\n" for _ in range(40))
        p = _write(self, [_model_cmd("sonnet"), _assistant(SONNET)])
        # the first read sees the /model line and records it beside the transcript
        self.assertIsNone(mf.verdict(mf.tail_state(p, max_bytes=4096), MANAGED))
        with open(p, "a", encoding="utf-8") as fh:
            fh.write(filler)
            fh.write(json.dumps(_assistant(SONNET, uuid="z")) + "\n")
        st = mf.tail_state(p, max_bytes=4096)
        self.assertIsNone(mf.verdict(st, MANAGED))

    def test_choice_from_the_model_menu_counts(self):
        # tuke 8.12.: the /model picker writes empty args, then the choice as stdout
        p = _write(self, [_assistant(MANAGED), _model_cmd(""),
                          _user("<local-command-stdout>Set model to `Sonnet 5.5` and saved as "
                                "your default for new sessions</local-command-stdout>"),
                          _assistant(SONNET, uuid="b")])
        st = mf.tail_state(p)
        self.assertTrue(mf.matches_choice(SONNET, st["chosen"]))
        self.assertIsNone(mf.verdict(st, MANAGED))

    def test_empty_model_command_alone_is_no_choice(self):
        p = _write(self, [_model_cmd(""), _assistant(SONNET)])
        self.assertIsNotNone(mf.verdict(mf.tail_state(p), MANAGED))

    def test_subagent_reads_never_record_a_choice(self):
        p = _write(self, [dict(_model_cmd("sonnet"), isSidechain=True),
                          _assistant(SONNET, sidechain=True)])
        mf.tail_state(p, sidechain=True)
        self.assertEqual([f for f in os.listdir(os.path.dirname(p)) if f != "sess.jsonl"], [])


if __name__ == "__main__":
    unittest.main()
