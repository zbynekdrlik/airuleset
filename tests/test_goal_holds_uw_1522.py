"""#1522 (owner 22.12.2026: "autopilot goal by nemal byt achieved dokial U W tiez
nie je 0"): the armed goal of every variant holds until I, U and W are all 0.
On 22.12.2026 dstack's loop ended as achieved with 16 waiting tickets.
"""
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import goal_registry as gr  # noqa: E402
from _goal_arm_helpers import _write_goal_marker  # noqa: E402
from gates import loopquestion  # noqa: E402
import test_goal_question_repoke as repoke  # noqa: E402
from watchdog import goal as wgoal  # noqa: E402
from watchdog.goal_mark_refresh import refresh_goal_mark  # noqa: E402

WAITER = "`python3 ~/devel/airuleset/airuleset.py stream-wait`"
LEFT = "`python3 ~/devel/airuleset/airuleset.py stream-wait --left`"


def variants(authority=None):
    return [((a, r), gr.render_goal_line(a, r)) for a, r in gr.variant_specs()
            if authority in (None, a)]


class EveryVariant(unittest.TestCase):
    def test_an_open_question_is_not_an_end(self):
        for key, line in variants():
            self.assertIn("AN OPEN QUESTION IS NOT AN END", line, key)
            self.assertIn("`❓ NEEDS YOU:`", line, key)
            for old in ("BLOCKED ON MY ANSWER", "NEVER continue me past", "EITHER holds",
                        "Also stop for", "never blocks 🏁", "(A)", "(B)"):
                self.assertNotIn(old, line, (key, old))

    def test_one_background_waiter_while_it_waits(self):
        for key, line in variants():
            self.assertIn("exactly ONE background " + WAITER, line, key)
            self.assertIn("relaunch it if gone", line, key)

    def test_what_only_the_owner_can_settle_is_a_question(self):
        for key, line in variants():
            self.assertIn("genuinely-irreversible", line, key)
            self.assertIn("is a question to me", line, key)

    def test_every_variant_still_arms(self):
        self.assertEqual(gr.variant_check(), [])


def _master_goal():
    skill = (ROOT / "skills" / "autopilot-master" / "SKILL.md").read_text(encoding="utf-8")
    return next(ln for ln in skill.splitlines() if ln.startswith("/goal "))


class Watchdog(repoke._Base):
    CWD = "/home/newlevel/devel/holds"

    def test_a_goal_that_holds_over_a_question_is_never_cleared(self):
        """Clearing it would end the autopilot the owner wants to hold until U is 0."""
        for payload, cleared in ((gr.render("full"), False), (_master_goal(), False),
                                 (gr.previous_goal_lines()["full/-"], True)):
            proj, sid = self._dir(), "sess-holds"
            tpath = _write_goal_marker(proj, self.CWD, sid, "Goal set: " + payload[6:])
            with open(tpath, "a", encoding="utf-8") as f:
                f.writelines(json.dumps(e) + "\n" for e in repoke._repoke_entries(9))
            for seen in (False, True):      # an earlier job of the sweep may have read the goal already
                state = {}
                if seen:                    # the record as production writes it (review)
                    refresh_goal_mark(state.setdefault("goal_mark", {}), sid, tpath, 0, "x")
                tmux = self._armed_tmux(tpath)
                logs = self._run_watch(proj, tmux, state)
                self.assertEqual("/goal clear" in tmux.typed_texts(), cleared, (seen, logs))


class QuestionGate(unittest.TestCase):
    """`❓ NEEDS YOU` as the last line of an armed autopilot: the goal is not met and nothing
    runs, so the evaluator would poke again at once, forever (review)."""
    MSG = "Otázka.\n\nDispatchable: 0 — čaká sa\n\n❓ NEEDS YOU: A alebo B?"

    def _decide(self, goal_text, msg=MSG, capture="  ◎ /goal active (12m)\n"):
        home = self.enterContext(tempfile.TemporaryDirectory())
        path = _write_goal_marker(home, "/repo/x", "sid", "Goal set: " + goal_text)
        return loopquestion.decide(json.dumps({"last_assistant_message": msg, "cwd": "/repo/x",
                                               "transcript_path": str(path)}), capture=capture, home=home)

    def test_a_goal_that_holds_never_ends_on_a_question(self):
        for key, line in variants() + [("master", _master_goal())]:
            block, reason = self._decide(line[6:])
            self.assertTrue(block, key)
            self.assertIn("stream-wait", reason)
            self.assertIn("❓ ASKED", reason)
            self.assertNotIn("Dispatchable: 0", reason)

    def test_a_goal_far_back_in_a_long_transcript_is_known_from_the_watchdog(self):
        """After 40 MB without a marker the scan finds nothing (review)."""
        mark = {"off": 1, "mark": {"state": "set", "payload": gr.render("full")[6:]}}
        with mock.patch("watchdog.goal_scan.seed_goal_marker", return_value=(0, None, "unknown-past-cap")), \
                mock.patch("watchdog.goal_scan.persisted_goal_mark", lambda sid: mark if sid == "sid" else None):
            self.assertTrue(self._decide("x")[0])

    def test_another_goal_or_none_may(self):
        self.assertFalse(self._decide("all tests pass")[0])
        self.assertFalse(self._decide(gr.render("full")[6:], capture="  ctx 12%\n")[0])

    def test_the_marker_hook_does_not_send_an_armed_loop_there(self):
        text = (ROOT / "hooks" / "stop-check-working-liveness.sh").read_text(encoding="utf-8")
        reason = re.sub(r"\\\n", "", text[text.index('REASON="'):])
        self.assertRegex(reason, r"armed /goal(?s:.{0,120})stream-wait")

    def test_no_text_says_a_waiting_ticket_does_not_hold_the_loop(self):
        for f in ("DEEP-1.md", "DEEP-2.md"):
            text = (ROOT / "skills" / "statusline-vocabulary-deep" / f).read_text(encoding="utf-8")
            self.assertNotRegex(text, r"(never blocks|does not block) the loop", f)
        roles = (ROOT / "skills" / "autopilot" / "references" / "role-windows.md").read_text(encoding="utf-8")
        self.assertIn("stream-wait --left", roles)


class FullProof(unittest.TestCase):
    def test_the_proof_is_all_three_counts(self):
        for key, line in variants("full"):
            self.assertIn(LEFT, line, key)
            self.assertIn("`I=0 U=0 W=0`", line, key)

    def test_waiting_tickets_are_never_called_parked(self):
        for key, line in variants("full"):
            self.assertNotIn("is parked", line, key)
            self.assertIn("core-quals --waiting", line, key)

    def test_the_daily_push_is_named(self):
        for key, line in variants("full"):
            self.assertIn("daily push", line, key)


class Recognition(unittest.TestCase):
    """A loop armed before this change is still ours, and so is its text left in a box."""

    def test_the_previous_release_is_stale_not_foreign(self):
        previous = json.loads((ROOT / "goal_lines_previous.json").read_text(encoding="utf-8"))
        self.assertEqual(len(previous), len(gr.variant_specs()))
        listed = gr.all_goal_line_variants()
        for key, old in previous.items():
            authority, role = key.split("/")
            now = gr.render_goal_line(authority, None if role == "-" else role)
            self.assertEqual(wgoal._classify_armed_condition(old, now), "stale", key)
            self.assertEqual(wgoal._classify_armed_condition(now, now), "current", key)
            self.assertIn(old, listed, key)

    def test_a_goal_typed_by_hand_stays_foreign(self):
        self.assertEqual(wgoal._classify_armed_condition(
            "/goal all tests pass", gr.render("full")), "foreign")

    def test_what_main_ships_today_is_listed(self):
        for ref in ("origin/main", "main"):
            r = subprocess.run(["git", "-C", str(ROOT), "show", ref + ":skills/autopilot/SKILL.md"],
                               capture_output=True, text=True, timeout=30)
            if r.returncode == 0:
                break
        shipped = gr.shipped_lines(r.stdout)
        self.assertEqual(set(shipped), set(gr.PROFILES))
        listed = gr.all_goal_line_variants()
        for profile, line in shipped.items():
            self.assertIn(line, listed, "%s: put the lines main ships into "
                          "goal_lines_previous.json when you change a clause" % profile)
        # the role variants are in no skill file: render them with main's own registry
        with tempfile.TemporaryDirectory() as tmp:
            subprocess.run("git -C '%s' archive %s 'goal_*' cli_concurrency.py | tar x -C '%s'"
                           % (ROOT, ref, tmp), shell=True, check=True, timeout=30)
            code = ("import json, goal_registry as g; print(json.dumps([g.render_goal_line(a, r) "
                    "for a, r in g.variant_specs()]))")
            r = subprocess.run([sys.executable, "-c", code], cwd=tmp, capture_output=True, text=True, timeout=30,
                               env=dict(os.environ, PYTHONPATH="%s:%s" % (tmp, ROOT)))
        for line in json.loads(r.stdout or r.stderr):
            self.assertIn(line, listed, line[:60])


if __name__ == "__main__":
    unittest.main()
