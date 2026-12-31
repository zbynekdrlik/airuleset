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

import notify                                             # noqa: E402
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


    def test_a_marker_in_a_heading_is_kept(self):
        self.assertEqual(self.block("## ❓ ASKED: **Otázka — projekt demo (x):** nasadiť?"), "❓ **Otázka — projekt demo (x):** nasadiť?")
        self.assertEqual(self.block(HEAD + "\n\n### ❓ ASKED: ktorá? (sledované na #42, téma)\n\n⏳ WORKING: x"),
                         HEAD + "\n\n❓ ktorá? (sledované na #42, téma)")
        self.assertEqual(self.block("#42 (karaoke) ❓ ASKED: Otázka — projekt demo: áno?"), "#42 (karaoke) ❓ ASKED: Otázka — projekt demo: áno?")
        self.assertEqual(qf.question_of("Text.\n\n### ❓ NEEDS YOU: nasadiť?")[0], "nasadiť?")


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

    def test_a_lost_entry_is_recorded_again(self):
        self.stop(FULL)
        (self.home / ".claude" / "discord-questions.json").unlink()
        self.stop(FULL)
        self.assertEqual(len(self.entries()), 1)

    def test_it_was_asked_when_the_turn_ended(self):
        """The hook waits for the gates; an answer typed meanwhile is newer than the question."""
        t = time.time()
        self.stop(FULL, settle="2")
        self.assertLess(self.entries()[0]["ts"], t + 1.5)

    def test_the_gate_knows_the_repeat_in_spite_of_spaces_at_the_end(self):
        self.stop("Text.\n\n❓ NEEDS YOU: nasadiť verziu 5 na produkciu?  ")
        for tail in ("  ", ""):
            r = subprocess.run(["bash", str(ROOT / "hooks" / "stop-check-question-quality.sh")], text=True, capture_output=True, timeout=60,
                               input=json.dumps({"last_assistant_message": "❓ NEEDS YOU: nasadiť verziu 5 na produkciu?" + tail,
                                                 "session_id": self.sid, "cwd": str(self.cwd)}),
                               env={**os.environ, "HOME": str(self.home), "TMUX_PANE": ""})
            self.assertEqual((r.returncode, '"block"' in r.stdout), (0, False), (tail, r.stdout, r.stderr))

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
        (self.home / ".claude" / "discord-questions.json.lock").mkdir()
        r = self.stop(FULL)
        self.assertIn("could not be recorded", r.stderr)
        self.assertIn("not-recorded", self.log())
        self.assertFalse(self.last.exists(), "the next turn has to try again")

    def test_whatever_goes_wrong_leaves_a_line(self):
        self.last.mkdir()
        self.addCleanup(self.last.rmdir)
        self.stop(FULL)
        self.assertEqual(len(self.entries()), 1)
        self.assertIn("recorded kind=question", self.log())
        self.stop("", raw=json.dumps({"last_assistant_message": ["❓ NEEDS YOU: x?"], "session_id": self.sid, "cwd": "/p"}))
        self.assertIn("not-recorded", self.log())
        self.assertRegex(self.log(), "reason=[A-Za-z]*Error")

    def test_a_character_no_file_can_hold(self):
        r = self.stop("", raw='{"last_assistant_message": "❓ NEEDS YOU: x \\ud83d y?", "session_id": "%s", "cwd": "/p"}' % self.sid)
        self.assertEqual((len(self.entries()), self.last.read_text(), r.stderr), (1, "x ? y?", ""))

    def test_without_a_session_nothing_could_take_it_out_again(self):
        self.stop("", raw=json.dumps({"last_assistant_message": FULL, "cwd": str(self.cwd)}))
        self.assertEqual(self.entries(), [])
        self.assertIn("reason=no-session", self.log())

    def test_a_payload_nobody_can_read(self):
        r = self.stop("", raw='{"last_assistant_message": "❓ NEEDS YOU: x?"')
        self.assertIn("unreadable", r.stderr)

    def test_a_crafted_session_id_stays_in_its_place(self):
        self.stop("", raw=json.dumps({"last_assistant_message": FULL, "session_id": "../../x/" + self.sid, "cwd": str(self.cwd)}))
        self.addCleanup(Path("/tmp/claude-discord-lastq-....x" + self.sid).unlink, missing_ok=True)
        self.assertEqual([e["session"] for e in self.entries()], ["....x" + self.sid])


class TheMap(unittest.TestCase):
    """What `notify.record_question` keeps, for how long, and what it survives."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = os.path.join(tmp.name, "a", "q.json")

    def test_both_forms_are_kept_within_their_caps(self):
        text = "Úvod s ž.\n\n1. Prvá\n" + "č" * 3000 + "\n❓ ktorá? (sledované na #12, téma)"
        self.assertTrue(notify.record_question("s1", "/p", text, now=100, path=self.path))
        (key, e), = notify.load_questions(self.path).items()
        self.assertEqual((key, e["session"], e["cwd"], e["ts"], e["tracked"]), ("suppressed:s1", "s1", "/p", 100, 12))
        self.assertTrue(e["block"].startswith("Úvod s ž.\n\n1. Prvá\nč"))
        self.assertTrue(e["question"].startswith("Úvod s ž. 1. Prvá č"))
        self.assertEqual((len(e["block"]), len(e["question"])), (1800, 1200))

    def test_age_alone_takes_nothing_away(self):
        notify.record_question("old", "/p", "x", now=1, path=self.path)
        notify.record_question("new", "/p", "y", now=10 ** 9, path=self.path)
        self.assertEqual(set(notify.load_questions(self.path)), {"suppressed:old", "suppressed:new"})

    def test_the_cap_drops_the_oldest(self):
        for n in range(notify._QUESTIONS_MAX + 3):
            notify.record_question("s%d" % n, "/p", "x", now=1000 + n, path=self.path)
        left = notify.load_questions(self.path)
        self.assertEqual(len(left), notify._QUESTIONS_MAX)
        self.assertFalse({"suppressed:s0", "suppressed:s1", "suppressed:s2"} & set(left))

    def test_an_entry_of_the_discord_time_goes_with_the_next_question(self):
        os.makedirs(os.path.dirname(self.path))
        Path(self.path).write_text(json.dumps({"111": {"session": "s", "cwd": "/p", "channel": "9", "ts": 1}, "222": "garbage",
                                               "333": {"session": "other", "cwd": "/p", "channel": "9", "ts": 1}}))
        notify.record_question("s", "/p", "x", path=self.path)
        self.assertEqual(set(notify.load_questions(self.path)), {"suppressed:s", "333"})

    def test_no_session_no_entry(self):
        self.assertFalse(notify.record_question("", "/p", "x", path=self.path))

    def test_a_broken_map_is_put_aside_not_written_over(self):
        os.makedirs(os.path.dirname(self.path))
        Path(self.path).write_text('{"suppressed:s1": {"session"')
        self.assertEqual(notify.load_questions(self.path), {})
        self.assertTrue(notify.record_question("s2", "/p", "x", path=self.path))
        self.assertEqual(list(notify.load_questions(self.path)), ["suppressed:s2"])
        self.assertEqual(Path(self.path + ".broken").read_text(), '{"suppressed:s1": {"session"')

    def test_a_time_that_is_no_number_does_not_stop_the_next_question(self):
        os.makedirs(os.path.dirname(self.path))
        Path(self.path).write_text(json.dumps({"a": {"session": "a", "cwd": "/p", "ts": "včera"}}))
        self.assertTrue(notify.record_question("s", "/p", "x", path=self.path))
        self.assertEqual(len(notify.load_questions(self.path)), 2)

    def test_two_that_write_at_once_lose_nothing(self):
        code = ("import sys, notify\n"
                "ok = [notify.record_question('%s-%d' % (sys.argv[2], n), '/p', 'x', path=sys.argv[1]) for n in range(40)]\n"
                "sys.exit(not all(ok))")
        runs = [subprocess.Popen([sys.executable, "-c", code, self.path, who], cwd=ROOT) for who in "abc"]
        self.assertEqual([p.wait(60) for p in runs], [0, 0, 0])
        self.assertEqual(len(notify.load_questions(self.path)), 120)
        self.assertEqual(sorted(os.listdir(os.path.dirname(self.path))), ["q.json", "q.json.lock"])

    def test_only_the_entry_that_was_judged_is_dropped(self):
        notify.record_question("s", "/p", "stará", now=1, path=self.path)
        (old,) = notify.load_questions(self.path).values()
        notify.record_question("s", "/p", "nová", now=2, path=self.path)
        self.assertFalse(notify.drop_question("suppressed:s", self.path, only=old))
        self.assertEqual(len(notify.load_questions(self.path)), 1)

    def test_drop(self):
        notify.record_question("s", "/p", "x", path=self.path)
        self.assertEqual([notify.drop_question("suppressed:s", self.path) for _ in range(2)], [True, False])


class OnlyThisHookIsLeft(unittest.TestCase):
    def test_the_settings_start_it_and_the_old_ones_are_gone(self):
        text = (ROOT / "settings" / "hooks.json").read_text()
        self.assertIn("hooks/question-to-footer.sh", text)
        self.assertNotIn("notify-discord", text)
        self.assertEqual(sorted(p.name for p in (ROOT / "hooks").glob("notify-discord*")), [])


if __name__ == "__main__":
    unittest.main()
