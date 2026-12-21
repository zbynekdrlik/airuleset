"""#1504 — Opus 5.6 is the managed main, Sonnet 5.6 an allowed dispatch choice.

Owner, 21.12.2026: "surne povol opus 5.6 a sonnet 5.6!" and "opus .5.6 nech je
novy default". Opus 5.5 and Sonnet 5.5 stay allowed, so a main session that still
runs 5.5 is not blocked mid-turn by the #1203 model gate, Job 54 does not type into
it, and a design comment it stamped still passes the design-by gate.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "tests"))

import airuleset  # noqa: E402
import cli_fleet  # noqa: E402
import model_fallback as mf  # noqa: E402
import model_lineup  # noqa: E402
from _hook_state_cleanup import MODULE_HOOK_HOME  # noqa: E402
from gates import designdispatch as dd  # noqa: E402
from test_model_fallback_1203 import _assistant, _marker, _model_cmd, _write  # noqa: E402
import statusbar  # noqa: E402

OPUS56 = "claude-opus-5-6"
SONNET56 = "claude-sonnet-5-6"
BANNED_HOOK = REPO / "hooks" / "block-banned-model.sh"

_ORIG_HOME = os.environ.get("HOME")
_HOME = None


def setUpModule():
    global _HOME
    _HOME = tempfile.mkdtemp(prefix="airuleset-1504-")
    os.environ["HOME"] = _HOME


def tearDownModule():
    if _ORIG_HOME is None:
        os.environ.pop("HOME", None)
    else:
        os.environ["HOME"] = _ORIG_HOME
    shutil.rmtree(_HOME, ignore_errors=True)


class Lineup(unittest.TestCase):
    def test_opus_5_6_is_the_managed_main_with_the_1m_window(self):
        self.assertEqual(airuleset.MANAGED_MODEL, OPUS56 + "[1m]")
        self.assertEqual(model_lineup.MODEL_TIERS["opus5"], OPUS56)

    def test_sonnet_5_6_is_the_sonnet_tier(self):
        self.assertEqual(model_lineup.MODEL_TIERS["sonnet"], SONNET56)

    def test_both_new_ids_are_allowed_and_not_banned(self):
        for m in (OPUS56, OPUS56 + "[1m]", SONNET56):
            self.assertTrue(airuleset.is_allowed_model(m), m)
            self.assertFalse(airuleset.is_banned_model(m), m)
            self.assertFalse(airuleset.is_banned_model_for_audit(m), m)

    def test_the_5_5_pair_stays_allowed(self):
        for m in ("claude-opus-5-5", "claude-opus-5-5[1m]", "claude-sonnet-5-5"):
            self.assertTrue(airuleset.is_allowed_model(m), m)
            self.assertFalse(airuleset.is_banned_model(m), m)

    def test_opus_5_stays_banned(self):
        self.assertTrue(airuleset.is_banned_model("claude-opus-5"))

    def test_the_fleet_floor_names_the_new_main(self):
        self.assertIn(OPUS56, cli_fleet.MODEL_MIN_CLAUDE_VERSION)


class RunningSessionOnOpus55(unittest.TestCase):
    """The #1203 gate and Job 54 leave a main session on the previous main alone."""

    def setUp(self):
        from gates import modelfallback
        self.g = modelfallback

    def _decide(self, model):
        p = _write(self, [_assistant(model)])
        return self.g.decide(json.dumps({"tool_name": "Bash", "transcript_path": p}), env={})

    def test_a_main_session_on_opus_5_5_is_not_blocked(self):
        self.assertEqual(self._decide("claude-opus-5-5"), (None, None, ""))

    def test_a_main_session_on_opus_5_6_is_not_blocked(self):
        self.assertEqual(self._decide(OPUS56), (None, None, ""))

    def test_an_off_lineup_main_is_still_blocked(self):
        msg, kind, _ = self._decide("claude-opus-4-8")
        self.assertEqual(kind, "block")
        self.assertIn(OPUS56 + "[1m]", msg)     # the block names the new managed main

    def test_job54_sees_opus_5_5_as_on_lineup(self):
        managed, allowed = model_lineup.main_models(None)
        self.assertEqual(managed, OPUS56 + "[1m]")
        state = {"model": "claude-opus-5-5", "fallback": False, "marker": None}
        self.assertIsNone(mf.verdict(state, managed, allowed=allowed))


class FallbackOntoOpus55(unittest.TestCase):
    """Opus 5.5 is allowed when the OWNER runs it, never when Claude Code itself
    switched a 5.6 session onto it: the marker in the transcript is the proof."""

    def setUp(self):
        from gates import modelfallback
        self.g = modelfallback
        self.fell = [_assistant(OPUS56), _marker(frm=OPUS56, to="claude-opus-5-5"),
                     _assistant("claude-opus-5-5", uuid="b")]

    def _kind(self, entries):
        p = _write(self, entries)
        return self.g.decide(json.dumps({"tool_name": "Bash", "transcript_path": p}), env={})[1]

    def _verdict(self, entries):
        managed, allowed = model_lineup.main_models(None)
        return mf.verdict(mf.tail_state(_write(self, entries)), managed, allowed=allowed)

    def test_work_after_a_fallback_onto_5_5_is_blocked(self):
        self.assertEqual(self._kind(self.fell), "block")

    def test_job54_restores_it_as_a_proven_fallback(self):
        v = self._verdict(self.fell)
        self.assertIsNotNone(v)
        self.assertEqual((v["kind"], v["managed"], v["proven"]), ("model", OPUS56 + "[1m]", True))

    def test_a_typed_model_command_makes_5_5_the_owners_choice(self):
        typed = self.fell + [_model_cmd("claude-opus-5-5")]
        self.assertIsNone(self._verdict(typed))
        self.assertIsNone(self._verdict(typed + [_assistant("claude-opus-5-5", uuid="c")]))


class Footer(unittest.TestCase):
    """The footer agrees with the gate about a session on Opus 5.5."""
    GREEN = "\033[38;5;40mopus5.5\033[0m"
    RED = "\033[38;5;196mopus5.5 FALLBACK\033[0m"

    def _seg(self, **payload):
        return statusbar.model_segment({"model": {"id": "claude-opus-5-5[1m]"}, **payload},
                                       managed_model=airuleset.MANAGED_MODEL)

    def test_a_running_5_5_session_is_green(self):
        self.assertEqual(self._seg(transcript_path=_write(self, [_assistant("claude-opus-5-5")])),
                         self.GREEN)
        self.assertEqual(self._seg(cwd="/home/x/devel/proj"), self.GREEN)

    def test_a_fallback_onto_5_5_is_red(self):
        p = _write(self, [_assistant(OPUS56), _marker(frm=OPUS56, to="claude-opus-5-5"),
                          _assistant("claude-opus-5-5", uuid="b")])
        self.assertEqual(self._seg(transcript_path=p), self.RED)

    def test_an_unreadable_transcript_keeps_the_footer(self):
        self.assertEqual(self._seg(transcript_path="/nope/x.jsonl"), self.GREEN)


class DesignByGate(unittest.TestCase):
    def _ok(self, stamp):
        return dd.check_issue(1504, "owner/repo", "/repo",
                              fetch=lambda slug, number, cwd: [stamp])[0]

    def test_a_design_stamped_by_opus_5_6_passes(self):
        self.assertTrue(self._ok("Design-by: main claude-opus-5-6"))

    def test_a_design_stamped_by_a_running_opus_5_5_main_passes(self):
        self.assertTrue(self._ok("Design-by: main claude-opus-5-5"))

    def test_a_worker_stamp_is_still_refused(self):
        self.assertFalse(self._ok("Design-by: worker claude-opus-5-6"))


class BannedModelHook(unittest.TestCase):
    def _rc(self, model):
        r = subprocess.run(["bash", str(BANNED_HOOK)],
                           input=json.dumps({"tool_name": "Agent", "tool_input": {"model": model}}),
                           capture_output=True, text=True,
                           env={**os.environ, "HOME": MODULE_HOOK_HOME})
        return r.returncode

    def test_dispatch_on_opus_5_6_and_sonnet_5_6_is_allowed(self):
        self.assertEqual(self._rc(OPUS56), 0)
        self.assertEqual(self._rc(SONNET56), 0)

    def test_dispatch_on_opus_5_is_still_blocked(self):
        self.assertEqual(self._rc("claude-opus-5"), 2)


if __name__ == "__main__":
    unittest.main()
