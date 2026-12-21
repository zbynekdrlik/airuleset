"""Locks the autopilot question-asking policy + the main-context-hygiene module.

User instruction (2026-07-02): a genuine per-ticket question is ASKED the moment
the ticket needs it AND it ALWAYS pings the phone (the user does not watch the
terminal). During waking hours the loop picks one of two honest forms — BLOCK
(`❓ NEEDS YOU`, wait, when nothing else is workable) or ASK-AND-CONTINUE
(`❓ ASKED` + track on the issue with a `needs-answer` comment, then work other
answer-independent tickets, ending `⏳ WORKING`). A question is NEVER suppressed,
NEVER buried (continue only AFTER the ping fired), and an unanswered pinged
question is NEVER a reason to stop the loop or reproach the user. The sleep window
00:00-05:59 Europe/Bratislava defers ONLY while other work exists; a NECESSARY
question (nothing else workable) pings even at night. And a general rule
mandates delegating heavy reading to subagents to keep the main thread thin.

These asserts guard against a regression that silently reinstates either the old
"defer the per-ticket question and keep grinding" default OR the old "ask-and-HOLD,
block the whole loop, moving to another ticket is banned" default — both are now
superseded by ask-and-continue-with-a-guaranteed-ping.
"""

from pathlib import Path
from unittest import TestCase, main

ROOT = Path(__file__).resolve().parent.parent


def read(rel):
    return (ROOT / rel).read_text(encoding="utf-8")


class TestQuestionPolicy(TestCase):


    def test_autopilot_skill_ask_and_continue_with_ping(self):
        t = read("skills/autopilot/SKILL.md")
        # New model: ASK NOW (it pings) + ask-and-continue OR block.
        self.assertIn("ASK NOW", t)
        self.assertIn("ASK-AND-CONTINUE", t)
        self.assertIn("❓ ASKED", t)
        self.assertIn("needs-answer", t)
        # #791: NO night/day difference — 24/7, no sleep window, no hour gate.
        self.assertIn("24/7", t)
        self.assertNotIn("sleep window", t)
        self.assertNotIn("00..05", t)
        # The reproach / false-stop must be explicitly banned.
        self.assertIn("čakajú na tvoje odpovede", t)
        # The old "ASK NOW and HOLD, block the whole loop" wording must be gone.
        self.assertNotIn("ASK NOW and HOLD", t)
        self.assertNotIn("loop nemá stáť na čakaní", t)

    def test_worker_asks_the_moment_and_pings(self):
        t = read("agents/autopilot-worker.md")
        self.assertIn("ASK THE MOMENT", t)
        self.assertIn("MUST ping the phone", t)
        self.assertIn("❓ ASKED", t)
        # #791: NO night/day difference — 24/7, no sleep window, no hour gate.
        self.assertIn("24/7", t)
        self.assertNotIn("sleep window", t)
        self.assertNotIn("00..05", t)


if __name__ == "__main__":
    main()


class TestNoNightDayDifference(TestCase):
    """#791 (owner directive 2026-09-01: "Nech nie je rozdiel medzi nocou a
    dnom. Claude ma robit 24/7"). ALL night/sleep-window restrictions are
    REMOVED — a question is asked the moment it arises 24/7, there is no
    sleep window, no night-hour cutoff, and no question-deferral queue tied
    to the time of day. These asserts guard against a silent re-introduction
    of any night gate. Live failure that motivated it: Claude derived from
    the old sleep-window text that it should rest at night and did NOT work."""

    NIGHT_TOKENS = ("sleep window", "sleep-window", "00..05", "00:00-05:59",
                    "00:00–05:59", "even at night", "05:59")

    def _assert_no_night_gate(self, rel):
        t = read(rel)
        for tok in self.NIGHT_TOKENS:
            self.assertNotIn(tok, t, f"{rel}: night gate token {tok!r} must be gone (#791)")
        self.assertIn("24/7", t, f"{rel}: must state the 24/7 doctrine")


    def test_autopilot_skill_no_night_gate(self):
        t = read("skills/autopilot/SKILL.md")
        for tok in ("00..05", "00:00-05:59", "even at night"):
            self.assertNotIn(tok, t, f"night gate token {tok!r} must be gone (#791)")
        self.assertIn("24/7", t)
        # The idle-park ban survives, now decoupled from night.
        self.assertIn("idle-park", t)

    def test_worker_no_night_gate(self):
        self._assert_no_night_gate("agents/autopilot-worker.md")


    def test_master_skill_no_night_gate(self):
        # The autopilot-master LANE 4 must not carry a sleep-window deferral;
        # the airuleset:release-window DEPLOY window (a repo deploy-timing
        # param, out of scope) legitimately keeps TZ=Europe/Bratislava.
        t = read("skills/autopilot-master/SKILL.md")
        for tok in ("sleep window", "sleep-window", "00:00-06:00", "even at night"):
            self.assertNotIn(tok, t, f"night gate token {tok!r} must be gone (#791)")
        self.assertIn("24/7", t)


class TestUnansweredQuestionReaskedFull(TestCase):
    """#45 (user, 2026-07-25): an unanswered question must never be referenced
    by allusion after an intervening conversation ("pýtal som sa skôr") — it
    is asked NANOVO A CELÁ (the full self-contained block again). This is a
    DIFFERENT branch from the pre-existing VERBATIM-repeat re-poke exception
    (no user input since the last ask) documented in message-status-marker.md
    — the two must never be confused."""


    def test_hook_documents_and_implements_the_reference_check(self):
        h = read("hooks/stop-check-question-quality.sh")
        self.assertIn("HISTORY ALLUSION", h)
        self.assertIn('VIOLATION="reference"', h)
        self.assertIn("pýtal som sa skôr", h)
