"""Terminal-answered ❓ pruning — the 'otazky' badge must be trustworthy.

2026-07-22 complaint: the statusline badge counted 14 machine-global questions
in a project with zero pending — and most of them were already answered by the
user TYPING DIRECTLY into the asking session (the map only dropped entries on
the Discord-reply route or at the 24h TTL). prune_answered_questions drops an
entry the moment its session's transcript shows a HUMAN prompt newer than the
❓ — machine-typed prompts (watchdog nudges/deliveries, auto-armed /goal,
harness task-notifications, slash-command echoes) and tool_result entries must
never count as an answer.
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
SID = "aaaabbbb-cccc-4ddd-8eee-ffff00001111"


def _iso(epoch):
    return datetime.fromtimestamp(epoch, tz=timezone.utc).strftime(
        "%Y-%m-%dT%H:%M:%S.000Z")


def _user(epoch, content):
    return {"type": "user", "timestamp": _iso(epoch),
            "message": {"role": "user", "content": content}}


class PruneAnsweredQuestions(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.qpath = str(Path(self.tmp.name) / "q.json")
        p = m.patch.object(notify, "_questions_path", lambda: self.qpath)
        p.start()
        self.addCleanup(p.stop)
        self.projects = Path(self.tmp.name) / "projects"
        self.now = time.time()
        self.qts = self.now - 3600                     # the ❓ pinged 1h ago

    def _record(self):
        notify.record_question("888001", "777001", SID, CWD, now=self.qts,
                               path=self.qpath, question="Ticket #9 — ako?")

    def _transcript(self, entries):
        d = self.projects / wd.encode_project_dir(CWD)
        d.mkdir(parents=True, exist_ok=True)
        (d / (SID + ".jsonl")).write_text(
            "\n".join(json.dumps(e) for e in entries) + "\n")

    def _prune(self):
        return wd.prune_answered_questions(self.now,
                                           projects_dir=str(self.projects))

    def test_human_prompt_after_question_prunes_the_entry(self):
        self._record()
        self._transcript([_user(self.qts + 600, "nejake otazky na mna?")])
        logs = self._prune()
        self.assertTrue(any("pruned" in ln for ln in logs), logs)
        self.assertNotIn("888001", notify.load_questions(self.qpath))

    def test_human_prompt_before_question_keeps_it(self):
        self._record()
        self._transcript([_user(self.qts - 600, "sprav to takto")])
        self.assertEqual(self._prune(), [])
        self.assertIn("888001", notify.load_questions(self.qpath))

    def test_machine_prompts_never_count_as_answers(self):
        self._record()
        self._transcript([
            _user(self.qts + 100, "continue"),
            _user(self.qts + 200, "stuck-check: tvrdíš ⏳ WORKING ale ..."),
            _user(self.qts + 300, "Priorita: prio:bounce #12 — rieš"),
            _user(self.qts + 400, "/goal MASTER LOOP — ..."),
            _user(self.qts + 500, "Odpoveď z Discordu: 2026-07-22 ..."),
            _user(self.qts + 600, "<task-notification>\n<task-id>x</task-id>"),
            _user(self.qts + 650, "<command-name>/compact</command-name>"),
            _user(self.qts + 700, [{"type": "tool_result", "content": "ok"}]),
            # #366 -- a "question-timeout:"-prefixed nudge is machine-typed,
            # not a human answer. #403 deleted `GOAL_QUESTION_PARK_TEXT`
            # (and the whole `_goal_question_park_nudge` mechanism that used
            # to produce it) wholesale -- nothing in the new callback-model
            # `watchdog/goal.py` ever types this text into a pane any more.
            # The literal "question-timeout:" prefix stays a real,
            # deliberately-kept entry in `_MACHINE_PROMPT_PREFIXES` (it
            # costs nothing to leave and is harmless if some future/manual
            # source ever produces it again), so this fixture is now a
            # hand-typed literal — a historically faithful reconstruction
            # of the deleted constant's own text, not a live reference.
            _user(self.qts + 750,
                 "question-timeout: 30 min bez odpovede na poslednu "
                 "otazku. Zaparkuj TENTO tiket a pokracuj na iny."),
        ])
        self.assertEqual(self._prune(), [])
        self.assertIn("888001", notify.load_questions(self.qpath))

    def test_compact_continuation_summary_never_counts_as_an_answer(self):
        # #366 -- ask-and-continue (❓ ASKED + ⏳ WORKING) keeps a session
        # working OTHER tickets; a ticket-boundary /compact (job 14, or the
        # synchronous #65 path) landing minutes later writes a REAL,
        # top-level `user`-typed entry (CC's own compact-continuation
        # summary) that is neither isMeta nor a <system-reminder> block --
        # _last_human_prompt_ts wrongly read it as "the user answered",
        # pruning the still-unanswered ❓ entry within minutes (the reported
        # incident's own timeline: ping delivered, entry gone a few minutes
        # later, footer shows no Q). Mirrors #350's own two-sided fix for
        # the sibling _goal_blocked_on_unanswered_question classifier:
        # the wording prefix AND CC's structural isCompactSummary flag.
        self._record()
        self._transcript([
            {"type": "user", "timestamp": _iso(self.qts + 120),
             "message": {"content":
                 "This session is being continued from a previous "
                 "conversation that ran out of context. The summary below "
                 "covers the earlier portion of the conversation.\n\n"
                 "Summary:\n1. Primary Request and Intent:\n..."}},
        ])
        self.assertEqual(self._prune(), [])
        self.assertIn("888001", notify.load_questions(self.qpath))

    def test_compact_continuation_summary_flagged_but_reworded_still_never_counts(self):
        # #350 round-2's own hardening: a future CC build could reword the
        # preamble -- the STRUCTURAL isCompactSummary flag must catch it
        # even when the wording no longer matches the known prefix at all.
        self._record()
        self._transcript([
            {"type": "user", "timestamp": _iso(self.qts + 120),
             "isCompactSummary": True,
             "message": {"content":
                 "A future CC build's totally reworded compact preamble "
                 "that shares no words with the old prefix at all."}},
        ])
        self.assertEqual(self._prune(), [])
        self.assertIn("888001", notify.load_questions(self.qpath))

    def test_the_prompt_that_started_the_asking_turn_keeps_it(self):
        # #1511: a quick answer counts, so only the typing time decides
        self._record()
        self._transcript([_user(self.qts - 1, "ano")])
        self.assertEqual(self._prune(), [])

    def test_missing_transcript_keeps_the_entry(self):
        self._record()
        self.assertEqual(self._prune(), [])
        self.assertIn("888001", notify.load_questions(self.qpath))


class TranscriptFoundBySessionId(unittest.TestCase):
    """2026-07-22 montalu: the ❓ hook records the session's CURRENT dir
    (…/odoo/odoo-slovnormal) but CC keys the transcript by the LAUNCH dir
    (…/odoo) — prune looked in the cwd-encoded dir, found no transcript and
    kept 6 already-answered questions alive. The session id is unique across
    the projects tree, so the transcript must be found by SID GLOB when the
    cwd-encoded path misses."""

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

    def test_prunes_when_transcript_lives_under_the_launch_dir(self):
        sub = "/home/m/devel/odoo/odoo-slovnormal"      # recorded by the hook
        launch = "/home/m/devel/odoo"                    # CC transcript key
        notify.record_question("888001", "777001", SID, sub, now=self.qts,
                               path=self.qpath, question="Ticket #7 — ?")
        d = self.projects / wd.encode_project_dir(launch)
        d.mkdir(parents=True, exist_ok=True)
        (d / (SID + ".jsonl")).write_text(
            json.dumps(_user(self.qts + 600, "nejake otazky na mna?")) + "\n")
        logs = wd.prune_answered_questions(self.now,
                                           projects_dir=str(self.projects))
        self.assertTrue(any("pruned" in ln for ln in logs), logs)
        self.assertNotIn("888001", notify.load_questions(self.qpath))


# (#795: `GhostPairRepingsOnceAfterCollapse` was REMOVED with the daily
# re-ask it integration-tested — "run_once orders prune BEFORE reping, so a
# ghost pair produces exactly ONE daily re-ask" has no meaning once
# `reping_stale_questions` is a permanent no-op and run_once never calls it
# at all. `PruneCollapsesSupersededDuplicates` above still locks the
# collapse itself, which prune performs for its own #407 reasons.)


if __name__ == "__main__":
    unittest.main()
