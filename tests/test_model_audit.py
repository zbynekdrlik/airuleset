"""#871 — what the hourly model audit (watchdog job 41) reads: the newest served
model of a transcript, the recent subagent transcripts, and the ban list. The
job itself is in test_model_float_audit_job.py.
"""
import json
import sys
from pathlib import Path
from unittest import TestCase, main

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import airuleset  # noqa: E402
from watchdog.model_audit_job import subagent_transcripts  # noqa: E402
from watchdog.transcripts import transcript_last_assistant_model  # noqa: E402


def _write_transcript(path, model, extra_after=None):
    """A minimal CC-shaped jsonl: a user turn, then an assistant turn carrying
    `message.model`. `extra_after` (a model id) appends a LATER assistant turn
    so we can prove the NEWEST wins (the float case)."""
    lines = [
        {"type": "user", "message": {"role": "user", "content": "hi"}},
        {"type": "assistant",
         "message": {"role": "assistant", "model": model,
                     "content": [{"type": "text", "text": "ok"}]}},
    ]
    if extra_after:
        lines.append({"type": "assistant",
                      "message": {"role": "assistant", "model": extra_after,
                                  "content": [{"type": "text", "text": "later"}]}})
    path.write_text("\n".join(json.dumps(x) for x in lines) + "\n",
                    encoding="utf-8")


class TestLastAssistantModel(TestCase):
    def test_reads_model(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "t.jsonl"
            _write_transcript(p, "claude-fable-5-1")
            self.assertEqual(transcript_last_assistant_model(p), "claude-fable-5-1")

    def test_newest_assistant_wins_the_float(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "t.jsonl"
            # launched on 5.0, floated to 5.1 mid-session
            _write_transcript(p, "claude-fable-5-1", extra_after="claude-fable-5-1")
            self.assertEqual(transcript_last_assistant_model(p), "claude-fable-5-1")

    def test_missing_or_empty(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "empty.jsonl"
            p.write_text("", encoding="utf-8")
            self.assertEqual(transcript_last_assistant_model(p), "")

    def test_skips_a_trailing_synthetic_entry(self):
        # #871 adversarial review 🔴3b: a trailing synthetic/bookkeeping
        # assistant record (sentinel/empty text) carrying a placeholder
        # model must be SKIPPED — the walk continues back to the last REAL
        # served model, same as transcript_last_assistant_text's own
        # sentinel-skip semantics.
        import json
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "t.jsonl"
            lines = [
                {"type": "user", "message": {"role": "user", "content": "hi"}},
                {"type": "assistant",
                 "message": {"role": "assistant", "model": "claude-fable-5-1",
                             "content": [{"type": "text", "text": "ok"}]}},
                # trailing synthetic entry: sentinel (empty) text, a
                # placeholder model id that is NOT a real served model.
                {"type": "assistant",
                 "message": {"role": "assistant", "model": "<synthetic>",
                             "content": [{"type": "text", "text": ""}]}},
            ]
            p.write_text("\n".join(json.dumps(x) for x in lines) + "\n",
                        encoding="utf-8")
            self.assertEqual(transcript_last_assistant_model(p), "claude-fable-5-1")


class TestSubagentRecencyWindow(TestCase):
    """#871 RED: a live pane's `subagents/` dir accumulates EVERY
    subagent ever dispatched in that session's whole lifetime (weeks) --
    `subagent_transcripts` must consider only those written within
    `MODEL_AUDIT_SUBAGENT_RECENCY_S` seconds of now. A
    long-dead historical subagent (banned model, from before the ban even
    existed) is not a live FLOAT risk and must not be reported."""

    def _session_dir(self, tmpdir):
        import os as _os
        main_path = _os.path.join(tmpdir, "sess.jsonl")
        subdir = _os.path.join(tmpdir, "sess", "subagents")
        os_makedirs = _os.makedirs
        os_makedirs(subdir, exist_ok=True)
        return main_path, subdir

    def test_subagent_transcripts_helper_filters_by_mtime(self):
        import os
        import tempfile
        import time

        with tempfile.TemporaryDirectory() as d:
            main_path, subdir = self._session_dir(d)
            recent = os.path.join(subdir, "recent.jsonl")
            old = os.path.join(subdir, "old.jsonl")
            Path(recent).write_text("{}\n", encoding="utf-8")
            Path(old).write_text("{}\n", encoding="utf-8")
            now = time.time()
            os.utime(recent, (now, now))
            os.utime(old, (now - 3 * 86400, now - 3 * 86400))

            out = subagent_transcripts(main_path, now=now)
            self.assertEqual(out, [recent])


class TestAuditBanListPredicate(TestCase):
    """#991: the Job-41 audit predicate is BAN-LIST (Opus 5 only), tolerating a
    served dated-snapshot / provider prefix. A pane on any allowlisted tier
    (sonnet/haiku/fable/opus-4-8) is never flagged — the working model may
    legitimately float there natively."""

    def test_opus5_banned_by_audit_predicate(self):
        self.assertTrue(airuleset.is_banned_model_for_audit("claude-opus-5"))

    def test_dated_opus5_banned_by_audit_predicate(self):
        self.assertTrue(
            airuleset.is_banned_model_for_audit("claude-opus-5-20260514"))

    def test_provider_prefixed_opus5_banned_by_audit_predicate(self):
        self.assertTrue(
            airuleset.is_banned_model_for_audit("us.anthropic.claude-opus-5"))

    def test_opus_alias_banned_by_audit_predicate(self):
        self.assertTrue(airuleset.is_banned_model_for_audit("opus"))

    def test_dated_haiku_not_banned_by_audit_predicate(self):
        self.assertFalse(
            airuleset.is_banned_model_for_audit("claude-haiku-4-5-20251001"))

    def test_retired_opus_4_6_not_banned_by_audit_predicate(self):
        # #991: a retired-but-not-banned tier (opus 4.6) is NOT flagged by the
        # audit (#1248 moved Fable 5.0 onto the ban-list, so it is no example).
        self.assertFalse(airuleset.is_banned_model_for_audit("claude-opus-4-6"))

    def test_sonnet_not_banned_by_audit_predicate(self):
        self.assertFalse(airuleset.is_banned_model_for_audit("claude-sonnet-5"))

    def test_every_allowlisted_id_clears_audit_predicate(self):
        for ok in airuleset.MODEL_TIERS.values():
            self.assertFalse(airuleset.is_banned_model_for_audit(ok), ok)

    def test_empty_value_not_banned_by_audit_predicate(self):
        self.assertFalse(airuleset.is_banned_model_for_audit(""))


if __name__ == "__main__":
    main()
