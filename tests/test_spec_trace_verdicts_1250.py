"""#1250 review round: which verdicts of a question's tickets hold it back."""
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from gates import spec_question
from test_spec_trace_acceptance_1250 import ACCEPT_MSG, TRACE_FAIL, TRACE_PASS, _c


class Verdicts(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="airuleset-1250-verdicts-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.log = self.tmp / "spec-trace-gate.log"

    def test_one_good_ticket_is_enough(self):
        """A question about #4242 that also mentions an older, never delivered or
        long closed ticket is a question about #4242."""
        def run(argv):
            if argv[0] != "gh":
                return 0, "https://github.com/o/r.git\n", ""
            body = TRACE_PASS if "/4242/" in " ".join(argv) else "READY-FOR-REVIEW no trace"
            return 0, json.dumps(_c(body, "2099-01-01T00:00:00Z")), ""
        for block, want in (("#4242, súvisí s #4300", 0), ("#4300", 2), ("#4300 a #4242", 0)):
            with self.subTest(block=block):
                rc, _ = spec_question.acceptance_check(
                    ACCEPT_MSG, str(self.tmp), block=block, runner=run, log_path=str(self.log))
                self.assertEqual(want, rc)

    def test_a_good_ticket_never_excuses_a_failed_row(self):
        def run(argv):
            if argv[0] != "gh":
                return 0, "https://github.com/o/r.git\n", ""
            body = TRACE_PASS if "/4242/" in " ".join(argv) else TRACE_FAIL
            return 0, json.dumps(_c(body, "2099-01-01T00:00:00Z")), ""
        rc, text = spec_question.acceptance_check(ACCEPT_MSG, str(self.tmp), block="#4242 a #4300", runner=run,
                                                  log_path=str(self.log))
        self.assertEqual(2, rc)
        self.assertIn("#4300", text)

    def test_a_ticket_nobody_could_read_may_be_the_good_one(self):
        def run(argv):
            if argv[0] != "gh":
                return 0, "https://github.com/o/r.git\n", ""
            if "/4242/" in " ".join(argv):
                return 1, "", "HTTP 502"
            return 0, json.dumps(_c("READY-FOR-REVIEW no trace", "2099-01-01T00:00:00Z")), ""
        rc, _ = spec_question.acceptance_check(ACCEPT_MSG, str(self.tmp), block="#4242 a #4300", runner=run,
                                               log_path=str(self.log))
        self.assertEqual(0, rc)

    def test_a_delivery_older_than_the_trace_rule_passes(self):
        """The handover text asks for a trace since 11.12.2026."""
        def run(argv):
            return 0, json.dumps(_c("READY-FOR-REVIEW no trace", "2026-12-11T20:00:00Z")) if argv[0] == "gh" \
                else "https://github.com/o/r.git\n", ""
        rc, _ = spec_question.acceptance_check(ACCEPT_MSG, str(self.tmp), runner=run, log_path=str(self.log))
        self.assertEqual(0, rc)
        self.assertIn("#4242 verdict=before-rule", self.log.read_text())

    def test_a_line_separator_in_a_comment_is_no_line_end(self):
        row = json.dumps(_c("READY-FOR-REVIEW no\x85trace", "2099-01-01T00:00:00Z"), ensure_ascii=False)
        rows, cause = spec_question._read_comments(4242, "o/r", str(self.tmp), lambda argv: (0, row + "\n", ""), 5)
        self.assertEqual((1, ""), (len(rows or []), cause))


    def _runner(self):
        calls = []

        def run(argv):
            calls.append(argv)
            if argv[0] == "gh":
                return 0, json.dumps(_c(TRACE_PASS, "2099-01-01T00:00:00Z")), ""
            return 0, "https://github.com/o/r.git\n", ""
        return run, calls

    def test_hook_start_reads_the_locale_comma(self):
        # bash's $EPOCHREALTIME uses the locale's decimal point (sk_SK: a comma)
        self.assertEqual(1734750000.5, spec_question._hook_start("1734750000,5"))
        self.assertEqual(1734750000.25, spec_question._hook_start("1734750000.25"))
        for bad in ("", "x", None, "nan", "inf", "-1"):
            self.assertIsNone(spec_question._hook_start(bad), bad)

    def test_capped_retry_logs_a_skip_and_reads_nothing(self):
        run, calls = self._runner()
        rc, _ = spec_question.acceptance_check(
            ACCEPT_MSG, str(self.tmp), runner=run, log_path=str(self.log), capped=True)
        self.assertEqual(0, rc)
        self.assertFalse([a for a in calls if a[0] == "gh"], calls)
        self.assertIn("#- verdict=skipped mode=enforce retry cap", self.log.read_text())

    def test_no_hook_start_no_time_field(self):
        run, _ = self._runner()
        spec_question.acceptance_check(
            ACCEPT_MSG, str(self.tmp), runner=run, log_path=str(self.log))
        self.assertNotIn(" t=+", self.log.read_text())


if __name__ == "__main__":
    unittest.main()
