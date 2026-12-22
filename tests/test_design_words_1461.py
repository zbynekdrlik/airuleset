"""#1461: a design in plain headings counts. 17.-22.12.2026 the commit gate refused 83 times on 52
accounts, mostly comments that had the content under other words, and nobody told the session the
required lines before the first refusal."""
import unittest
from pathlib import Path

from gates.design import classifiers

ROOT = Path(__file__).resolve().parent.parent
FILL = "The queue keeps the row after the answer, because the margin hides an answer that came within half a minute. "


class PlainHeadings(unittest.TestCase):
    def test_a_design_under_plain_headings_counts(self):
        for body in ("**Cause.** %s**Chosen.** Compare the typing time. **Rejected.** A shorter margin: it fails under load.",
                     "Príčina: %sZvolené: porovnať čas napísania. Zamietnuté: kratšia rezerva, pri záťaži zlyhá.",
                     "Cause: %sDecision: compare the typing time. Not chosen: a shorter margin, it fails under load.",
                     "Dôvod chyby: %sVolím porovnanie času. Odmietnuté: kratšia rezerva, pri záťaži zlyhá."):
            with self.subTest(body=body[:20]):
                self.assertEqual(classifiers.classify_design_comment(body % FILL), (True, "ok"))

    def test_status_reports_still_do_not(self):
        for body in ("Deployed to both boxes, all jobs green, the page shows the new version and the owner was told. " * 2,
                     "Pushed the fix. The test choices are listed below, the project chose nothing new here today. " * 2):
            with self.subTest(body=body[:20]):
                self.assertFalse(classifiers.classify_design_comment(body)[0])

    def test_the_rule_names_what_the_gate_reads(self):
        text = (ROOT / "modules/quality/autonomous-batch-issue-development.md").read_text(encoding="utf-8")
        for words in ("design-record", "Triage:", "Shared-benefit:", "Architektúra:"):
            self.assertIn(words, text)


if __name__ == "__main__":
    unittest.main()
