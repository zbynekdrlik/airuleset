"""#1648: the Stop hook that puts a question to the owner into the footer's `U`, and nothing else."""
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import question_footer as qf                              # noqa: E402
import statusbar                                          # noqa: E402

HEAD = "**Otázka — projekt demo (ukážka):** Prvá veta o veci."
FULL = HEAD + "\n\n• **Áno (odporúčam)** — rýchle\n• **Nie** — pomalé\n\n❓ NEEDS YOU: áno alebo nie?"


class WhatIsAQuestion(unittest.TestCase):
    def found(self, text):
        got = qf.question_of(text)
        return got and got[0]

    def test_the_last_line_asks(self):
        self.assertEqual(self.found("Text.\n\n❓ NEEDS YOU: nasadiť?"), "nasadiť?")
        self.assertEqual(self.found("Text.\n\n**❓ NEEDS YOU:** nasadiť?\n\n"), "nasadiť?")
        self.assertEqual(self.found("❓ **Question:** nasadiť?"), "nasadiť?")

    def test_asked_counts_anywhere_and_the_last_one_wins(self):
        self.assertEqual(self.found("❓ ASKED: prvá?\nx\n❓ **ASKED:** druhá?\n\n⏳ WORKING: ďalej"), "druhá?")

    def test_what_is_no_question(self):
        for text in ("", "✅ DONE: Discord ❓ ping opravený", "Riadok `❓ ASKED: x` je príklad.\n\n⏳ WORKING: beh",
                     "❓ NEEDS YOU: kde?\n\nešte riadok pod otázkou", "⏳ WORKING: ❓ v texte"):
            self.assertIsNone(self.found(text), text)

    def test_the_prompt_to_arm_the_loop_is_none(self):
        self.assertIsNone(self.found("❓ NEEDS YOU: vlož /goal riadok vyššie a autopilot sa rozbehne"))


class TheBlock(unittest.TestCase):
    def block(self, text):
        return qf.question_of(text)[1]

    def test_from_the_head_to_the_marker(self):
        got = self.block("Správa o niečom inom.\n\n## Nadpis\n\n" + FULL)
        self.assertEqual(got, HEAD + "\n\n1. **Áno (odporúčam)** — rýchle\n2. **Nie** — pomalé\n\n❓ áno alebo nie?")

    def test_numbers_the_session_wrote_stay(self):
        got = self.block(HEAD + "\n\n1. Prvá\n2. Druhá\n\n❓ NEEDS YOU: ktorá?")
        self.assertIn("\n1. Prvá\n2. Druhá\n", got)

    def test_a_marker_without_a_head_takes_the_text_above(self):
        got = self.block("Dávno.\n\n---\n\nTicket čaká na schválenie.\n\n❓ NEEDS YOU: schváliš?")
        self.assertEqual(got, "Dávno.\nTicket čaká na schválenie.\n❓ schváliš?")

    def test_it_takes_no_more_than_three_paragraphs(self):
        got = self.block("\n\n".join("Odsek %d." % n for n in range(9)) + "\n\n❓ NEEDS YOU: čo?")
        self.assertEqual(got, "Odsek 6.\nOdsek 7.\nOdsek 8.\n❓ čo?")

    def test_a_long_paragraph_is_enough(self):
        got = self.block("Nepatrí sem.\n\n" + "ž" * 700 + "\n❓ NEEDS YOU: čo?")
        self.assertNotIn("Nepatrí", got)

    def test_too_long_a_block_keeps_the_decision(self):
        got = self.block(HEAD + " " + "č" * 5000 + "\n\n❓ NEEDS YOU: ktorá možnosť?")
        self.assertLessEqual(len(got), qf.BLOCK_MAX)
        self.assertTrue(got.startswith(HEAD) and got.endswith("❓ ktorá možnosť?"), got[-60:])

    def test_the_ticket_named_on_the_decision_line_survives(self):
        got = self.block(HEAD + " " + "č" * 5000 + "\n\n❓ ASKED: ktorá? (sledované na #7, téma)\n\n⏳ WORKING: x")
        self.assertTrue(got.endswith("(sledované na #7, téma)"))


class _Hook(unittest.TestCase):
    """The real hook, with a home of its own."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.cwd = self.home / "proj"
        (self.cwd / ".git").mkdir(parents=True)
        (self.home / ".claude").mkdir()
        self.sid = "t1648-" + uuid.uuid4().hex[:12]
        self.last = Path("/tmp/claude-discord-lastq-" + self.sid)
        self.markers = [Path("/tmp/airuleset-%s-%s" % (n, self.sid)) for n in
                        ("question-quality-pending", "question-quality-block", "owner-language-block")]
        for p in [self.last, *self.markers]:
            self.addCleanup(p.unlink, missing_ok=True)

    def stop(self, text, settle="0", raw=None, **env):
        payload = raw if raw is not None else json.dumps(
            {"last_assistant_message": text, "session_id": self.sid, "cwd": str(self.cwd)})
        r = subprocess.run(["bash", str(ROOT / "hooks" / "question-to-footer.sh")], input=payload, text=True,
                           capture_output=True, timeout=60,
                           env={**os.environ, "HOME": str(self.home), "TMUX_PANE": "", "AIRULESET_QUESTION_SETTLE_S": settle, **env})
        self.assertEqual((r.returncode, r.stdout), (0, ""), r.stderr)
        return r

    def entries(self):
        p = self.home / ".claude" / "discord-questions.json"
        return list(json.loads(p.read_text()).values()) if p.exists() else []

    def log(self):
        p = self.home / ".claude" / "notify-delivery.log"
        return p.read_text() if p.exists() else ""


class IntoTheFooter(_Hook):
    def test_it_counts_in_u(self):
        self.stop(FULL)
        (e,) = self.entries()
        self.assertEqual((e["session"], e["cwd"]), (self.sid, str(self.cwd)))
        self.assertTrue(e["block"].startswith(HEAD))
        self.assertEqual(len(statusbar.ticketless_question_pings(str(self.cwd), home=str(self.home))), 1)
        self.assertEqual(self.last.read_text(), "áno alebo nie?")

    def test_a_newer_question_of_the_session_takes_its_place(self):
        self.stop(FULL)
        self.stop("❓ ASKED: iná vec?\n\n⏳ WORKING: beh")
        self.assertEqual([e["question"] for e in self.entries()], ["❓ iná vec?"])

    def test_the_bare_repeat_keeps_the_whole_block(self):
        self.stop(FULL)
        self.stop("❓ NEEDS YOU: áno alebo nie?")
        (e,) = self.entries()
        self.assertTrue(e["block"].startswith(HEAD))
        self.assertIn("reason=repeat", self.log())

    def test_a_turn_without_a_question_writes_nothing(self):
        for text in ("✅ DONE: hotové", "⏳ WORKING: beh", ""):
            self.stop(text)
        self.assertEqual((self.entries(), self.last.exists()), ([], False))

    def test_a_marker_that_is_not_the_last_line_is_logged(self):
        self.stop("❓ NEEDS YOU: kde?\n\nešte riadok")
        self.assertEqual(self.entries(), [])
        self.assertIn("reason=marker-not-on-last-line", self.log())

    def test_the_heartbeat_is_written_on_every_turn(self):
        self.stop("⏳ WORKING: beh", AIRULESET_SESSION_STATUS_DIR=str(self.home / "status"))
        self.assertEqual([p.name for p in (self.home / "status").iterdir()], [self.sid + ".json"])


class TheGatesDecideFirst(_Hook):
    def test_a_refused_draft_is_not_recorded(self):
        for marker in self.markers[1:]:
            marker.touch()
            self.stop(FULL)
            self.assertEqual(self.entries(), [], marker.name)
            marker.unlink()
        self.assertFalse(self.last.exists())
        self.assertIn("reason=question-quality-rewrite", self.log())
        self.stop(FULL)
        self.assertEqual(len(self.entries()), 1)

    def test_an_old_refusal_does_not_count(self):
        self.markers[1].touch()
        os.utime(self.markers[1], (time.time() - 60,) * 2)
        self.stop(FULL)
        self.assertEqual(len(self.entries()), 1)

    def test_it_waits_while_the_gate_still_reads(self):
        pending, refused = self.markers[:2]
        pending.touch()
        p = subprocess.Popen(["bash", "-c", "sleep 1.2; touch %s; rm %s" % (refused, pending)])
        self.addCleanup(p.wait)
        self.stop(FULL)
        self.assertEqual(self.entries(), [])

    def test_a_gate_that_died_or_a_foreign_link_does_not_hold_it(self):
        self.markers[0].symlink_to("/etc/hostname")
        t = time.monotonic()
        self.stop(FULL)
        self.markers[0].unlink()
        self.markers[0].touch()
        os.utime(self.markers[0], (time.time() - 60,) * 2)
        self.stop("❓ NEEDS YOU: druhá?")
        self.assertLess(time.monotonic() - t, 6)
        self.assertEqual([e["question"] for e in self.entries()], ["❓ druhá?"])


class ALostQuestionIsLoud(_Hook):
    def test_a_map_that_cannot_be_written(self):
        (self.home / ".claude" / "discord-questions.json").mkdir()
        r = self.stop(FULL)
        self.assertIn("could not be recorded", r.stderr)
        self.assertIn("not-recorded", self.log())
        self.assertFalse(self.last.exists(), "the next turn has to try again")

    def test_a_payload_nobody_can_read(self):
        r = self.stop("", raw='{"last_assistant_message": "❓ NEEDS YOU: x?"')
        self.assertIn("unreadable", r.stderr)

    def test_a_crafted_session_id_stays_in_its_place(self):
        self.stop("", raw=json.dumps({"last_assistant_message": FULL, "session_id": "../../x/" + self.sid, "cwd": str(self.cwd)}))
        self.addCleanup(Path("/tmp/claude-discord-lastq-....x" + self.sid).unlink, missing_ok=True)
        self.assertEqual([e["session"] for e in self.entries()], ["....x" + self.sid])


class OnlyThisHookIsLeft(unittest.TestCase):
    def test_the_settings_start_it_and_the_old_ones_are_gone(self):
        text = (ROOT / "settings" / "hooks.json").read_text()
        self.assertIn("hooks/question-to-footer.sh", text)
        self.assertNotIn("notify-discord", text)
        self.assertEqual(sorted(p.name for p in (ROOT / "hooks").glob("notify-discord*")), [])


if __name__ == "__main__":
    unittest.main()
