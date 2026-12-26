"""#1061 -- the ticket numbers a dispatch prompt names (`gates.designdispatch`
re-exports them from gates/ticketrefs.py). Who may stamp a design is tested in
test_audit_design_by_1061.py.
"""
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from gates import designdispatch as dd  # noqa: E402


# #1046: dd.* runs IN-PROCESS and reads model_lineup / airuleset via
# expanduser("~"). Point HOME at a fresh empty dir for the whole module
# (module-scoped save+restore — batch-31-safe).
_A1046_ORIG_HOME = None
_A1046_HOME = None


def setUpModule():
    global _A1046_ORIG_HOME, _A1046_HOME
    _A1046_ORIG_HOME = os.environ.get("HOME")
    _A1046_HOME = tempfile.mkdtemp(prefix="a1046-modhome-")
    os.environ["HOME"] = _A1046_HOME


def tearDownModule():
    if _A1046_ORIG_HOME is None:
        os.environ.pop("HOME", None)
    else:
        os.environ["HOME"] = _A1046_ORIG_HOME
    shutil.rmtree(_A1046_HOME, ignore_errors=True)

class TestIssueNumbers(unittest.TestCase):
    """#1061 review-3: the fleet's real prompts write the ticket WITHOUT `#`
    (the lane-overlap hook refuses `#N` outside its receipt). Parse `#N` AND bare
    `issue N` / `issues N, M` / `issue #N` / `issue-N`, guarding versions/dates,
    scoped to the lead line so a folded body ref never over-checks."""

    def test_bare_issue_word(self):
        self.assertEqual(
            dd.issue_numbers("Work airuleset issue 1061 (owner escalation)"),
            [1061])

    def test_batch_two_bare_issue_words(self):
        self.assertEqual(
            dd.issue_numbers(
                "Work airuleset issue 1056 lane L1 (with issue 1057 items 1, 2, 3, 5)"),
            [1056, 1057])

    def test_hash_form(self):
        self.assertEqual(dd.issue_numbers("Work issue #1048 FIX-FORWARD"), [1048])

    def test_comma_list_after_issues(self):
        self.assertEqual(dd.issue_numbers("Work issues 1056, 1057"), [1056, 1057])

    def test_hyphen_form(self):
        self.assertEqual(dd.issue_numbers("resume issue-1061 lane"), [1061])

    def test_version_and_date_are_not_tickets(self):
        self.assertEqual(
            dd.issue_numbers("bump to 0.1.326 on 2026-09-17, sha 44fc0045"), [])

    def test_no_ticket(self):
        self.assertEqual(dd.issue_numbers("do some infra work"), [])

    def test_folded_ref_on_a_later_line_is_ignored(self):
        # first-line scoping: a folded "issue 1046" on a body line must not
        # be checked as a worked ticket.
        self.assertEqual(
            dd.issue_numbers(
                "Work airuleset issue 1061 (owner escalation)\n"
                "5b. Stale-base wedge (folded from issue 1046, hit 3 lanes)"),
            [1061])

    def test_items_singledigits_not_captured(self):
        self.assertEqual(
            dd.issue_numbers("Work issue 1061 with items 1, 2, 3, 5"), [1061])


if __name__ == "__main__":
    unittest.main()
