"""#472 — cross-stream + governing-design validation before dispatch.

A ticket valid against CURRENT MERGED code can still collide with (a) an
in-flight branch/PR of ANOTHER stream, or (b) a governing epic / frozen
design decision the working ticket doesn't know about. Origin: montalu
subdev 2026-08-14 (three streams' open PRs bumped one shared addon to the
same manifest version with colliding migrations/<version>/ dirs; a merge
past a frozen governing decision).

These lock the check on the two surfaces that carry it — the
`verify-issue-still-valid` skill (the protocol) and the `autopilot` supervisor
Step 1b (what follows from a conflict). Teeth: each asserts a distinctive statement that a revert
of the content would remove.
"""
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VERIFY_SKILL = ROOT / "skills" / "verify-issue-still-valid" / "SKILL.md"
AUTOPILOT = ROOT / "skills" / "autopilot" / "SKILL.md"


def read(p):
    return p.read_text(encoding="utf-8")


def norm(s):
    """Collapse markdown line-wraps so a multi-line phrase still matches."""
    return " ".join(s.split())


class TestAutopilotActsOnBothConflicts(unittest.TestCase):
    def test_step_1b_says_what_follows(self):
        t = read(AUTOPILOT)
        step = norm(t[t.index("1b. **Validate"):t.index("1c. **Write")])
        self.assertIn("another stream's work — drop it even if it is valid", step)
        self.assertIn("contradicts a governing decision — drop it and ask", step)
        self.assertIn("follows one — keep it and carry that decision", step)


class TestVerifySkillDocumentsTheProtocol(unittest.TestCase):
    def setUp(self):
        self.t = read(VERIFY_SKILL)
        self.n = norm(self.t)

    def test_the_verdict_comes_before_the_work(self):
        self.assertIn("gives every ticket one of four words before it is worked", self.n)
        for word in ("STILL_VALID", "PARTIAL", "OVERCOME", "UNCLEAR"):
            self.assertIn(word, self.t)

    def test_overcome_needs_a_proof(self):
        self.assertIn("a merged PR that solved it, or a reproduction you ran", self.n)
        self.assertIn("What you only infer is a question for the owner", self.n)

    def test_cross_stream_section_present_and_scoped(self):
        self.assertIn("Repos with several streams (`stream:*` labels)", self.t)
        self.assertIn("Other streams' work in flight", self.n)

    def test_a_conflict_holds_a_valid_ticket(self):
        self.assertIn("governing epic", self.n)
        self.assertIn("A conflict in either holds the ticket even when it is "
                      "otherwise STILL_VALID", self.n)


if __name__ == "__main__":
    unittest.main()
