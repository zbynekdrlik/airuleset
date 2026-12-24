"""#1399 review: a REOPENED ticket whose fix is on main but not told live
(PENDING, M) must stay workable in I: the reopen says more work is owed."""
import json
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import cli_ticket_facts as tf  # noqa: E402
import cli_ticket_state as ts  # noqa: E402


class PendingReopened(unittest.TestCase):

    def test_reopened_pending_stays_i(self):
        facts = tf._facts((), {}, {}, {7: ts.PENDING, 8: ts.PENDING}, reopened={7})
        self.assertEqual(ts.classify({"labels": []}, facts.of(7), ts.Box(), number=7)[0], "I")
        self.assertEqual(ts.classify({"labels": []}, facts.of(8), ts.Box(), number=8)[0], "M")

    def test_reopened_is_read_for_pending_candidates(self):
        """Seen in the question that goes to GitHub, and in the verdict (#1559: it was read from the source text)."""
        asked = []

        def gh(args):
            asked.append(" ".join(args))
            if "stateReason" not in asked[-1]:
                return json.dumps({"data": {"repository": {"pullRequests": {"nodes": []}}}})
            return json.dumps({"data": {"repository": {"i7": {"stateReason": "REOPENED", "title": "t", "body": ""}}}})
        with TemporaryDirectory() as home:
            facts = tf.refresh("/repo", "o/r", {7}, home=home, gh_fn=gh, released_fn=lambda *a: {7: ["abc"]},
                               deploy_fn=lambda r, s: {"instances": [{"main_version": "1.0.1", "prod_version": None}]})
        self.assertEqual(facts.on_main, {7: ts.PENDING})
        self.assertTrue(any("i7:issue(number:7)" in q for q in asked))
        self.assertEqual(ts.classify({"labels": []}, facts.of(7), ts.Box(), number=7)[0], "I")


if __name__ == "__main__":
    unittest.main()
