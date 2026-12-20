"""#1483 — Claude Code's faint input-box hints read as a typed draft.

dev1, 14.12.2026: after an OAuth rotation the camera-box session showed
`❯ Once fixed, resend your message` in an EMPTY box (`ESC[2m`, faint). The
watchdog reads a colourless capture, so `_is_draft_head` called the hint a
draft and job 1 logged `auth: fresh credentials — pane holds a draft, defer
continue` on every sweep; the session stayed stopped.

The hint texts come from the Claude Code binaries: 2.1.347/2.1.348 write
`Once fixed, resend your message`, 2.1.352/2.1.353 `Once fixed, send a message`.
All three versions render the queued-messages hint as `Press up to edit queued
messages, Enter to send them now`, which the old anchored regex no longer
matched, so the #833 queued-message proof went blind too.
"""
import sys
from pathlib import Path
from unittest import TestCase

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import watchdog  # noqa: E402
from watchdog import pane_classify  # noqa: E402

SEP = "─" * 120
FOOT = "  ⏵⏵ auto mode on (shift+tab to cycle)"
ERR = "  ⎿  OAuth token revoked · Please run /login\n\n"


def box(row, above="● ok\n\n" + ERR):
    return above + SEP + "\n❯\xa0" + row + "\n" + SEP + "\n" + FOOT + "\n"


RUNNING = "❯ nudge: x\n  ctrl+x ctrl+s to send now\n\n✶ Flowing…\n\n"
ERROR_HINTS = ("Once fixed, resend your message", "Once fixed, send a message")
QUEUED_HINTS = ("Press up to edit queued messages, Enter to send them now",
                "Press up to edit 2 queued messages, Enter to send them now",
                "Press up to edit queued messages")


class ErrorHintIsAnEmptyBox(TestCase):
    def test_each_error_hint_reads_as_an_idle_bare_prompt(self):
        for hint in ERROR_HINTS:
            cap = box(hint)
            self.assertTrue(watchdog.pane_at_idle_prompt(cap), hint)
            self.assertEqual(watchdog._classify_boundary(cap), ("input", ""), hint)
            self.assertTrue(watchdog._has_free_prompt(cap, bare_only=True), hint)
            self.assertEqual(watchdog._input_line_text(cap), "", hint)

    def test_the_hint_is_matched_whatever_its_case(self):
        self.assertTrue(watchdog.pane_at_idle_prompt(box("ONCE FIXED, RESEND YOUR MESSAGE")))


class QueuedHintIsAnEmptyBox(TestCase):
    def test_each_queued_hint_reads_bare_and_proves_a_queue(self):
        for hint in QUEUED_HINTS:
            cap = box(hint, above=RUNNING)
            self.assertEqual(watchdog._classify_boundary(cap), ("input", ""), hint)
            self.assertTrue(pane_classify._pane_shows_queued_messages_hint(cap), hint)

    def test_an_error_hint_is_no_queue_proof(self):
        self.assertFalse(pane_classify._pane_shows_queued_messages_hint(box(ERROR_HINTS[0])))


class TypedTextStaysADraft(TestCase):
    """Only the WHOLE row equal to a hint is a hint; anything else was typed."""

    DRAFTS = ("Once fixed, resend your message please",
              "ok. Once fixed, send a message",
              "Once fixed, resend your",
              "Press up to edit queued messages, Enter to send them now and then",
              "Press up to edit queued messages, Enter")

    def test_a_draft_holding_hint_words_is_still_a_draft(self):
        for text in self.DRAFTS:
            cap = box(text)
            self.assertFalse(watchdog.pane_at_idle_prompt(cap), text)
            self.assertEqual(watchdog._classify_boundary(cap), ("input", text), text)
            self.assertFalse(pane_classify._pane_shows_queued_messages_hint(cap), text)


class TheErrorHintIsPinnedWordForWord(TestCase):
    """Review: a `once fixed, .* message` pattern passed every test above, so a
    typed `Once fixed, <anything> message` would have read as an empty box and
    the watchdog would have typed over it. Only the two known texts are hints."""

    DRAFTS = ("Once fixed, push the message",
              "Once fixed, resend my message",
              "Once fixed, send a short message")

    def test_other_words_between_are_a_draft(self):
        for text in self.DRAFTS:
            cap = box(text)
            self.assertFalse(watchdog.pane_at_idle_prompt(cap), text)
            self.assertEqual(watchdog._classify_boundary(cap), ("input", text), text)
