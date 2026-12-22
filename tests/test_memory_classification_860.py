"""Content-lock tests for #860 memory-as-rules classification.

Verifies that the PROMOTE entries from the montalu3/gk memory audit
actually landed in their target managed modules.
"""
import pathlib
import unittest

REPO = pathlib.Path(__file__).resolve().parent.parent


class TestDedupByCodeAreaPromoted(unittest.TestCase):
    """The dedup-by-code-area discipline from montalu3 memory must be
    present in the no-dropped-work companion (#860 PROMOTE, #859 batch 4a
    re-tiered the detail to skills/no-dropped-work-deep/DEEP.md)."""

    def setUp(self):
        self.text = (REPO / "skills" / "no-dropped-work-deep" / "DEEP.md").read_text()

    def test_grep_mechanism_mentioned(self):
        """The operative instruction (grep the codebase area) must be present."""
        self.assertIn("grep the relevant codebase area", self.text)

    def test_reason_against_title_only_dedup(self):
        """Why a title search alone is not enough must be stated."""
        self.assertIn("titles name symptoms differently", self.text)


def _lines_with(text, finder):
    """Return physical lines containing finder token."""
    return [ln for ln in text.splitlines() if finder in ln]


class TestWorkflowJoinByIndexPromoted(unittest.TestCase):
    """The join-by-INDEX anti-pattern from gk memory must be
    present in modules/core/claude-code-tooling.md (#860 PROMOTE, gk #14).
    Per-line teeth (#500) so a partial revert of the operative clause
    is caught even if a sibling bullet quotes the same phrase."""

    def setUp(self):
        # #859 batch 3: Workflow detail moved to companion
        self.text = (REPO / "skills" / "claude-code-workflows" / "DEEP.md").read_text()

    def test_index_join_line_carries_all_tokens(self):
        """The one line that forbids joining by title also says why."""
        hits = _lines_with(self.text, "Join results by index, not by title")
        self.assertTrue(hits, "the join-by-index line is missing")
        self.assertIn("looks like a clean verdict", hits[0])


if __name__ == "__main__":
    unittest.main()
