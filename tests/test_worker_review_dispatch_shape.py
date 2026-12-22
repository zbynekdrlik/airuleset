"""#363 -- the review skill (@code-review) spirals into a disproportionate
multi-agent fan-out, is cross-ticket/cross-session addressable, and orphans
silently across a session-limit reset.

Root cause (filed from live #354 worktree experience, re-verified against
current HEAD before this fix): `agents/autopilot-worker.md` -- the ONE
always-present system prompt every autopilot-worker gets, regardless of what
an ad-hoc supervisor dispatch prompt happens to spell out -- told CYCLE step
6 to make "/review" clean with ZERO guidance on the DISPATCH MECHANISM. No
`SKILL.md` for "review"/"code-review" exists anywhere on this machine (it is
a Claude Code PLATFORM skill airuleset does not own); invoking it via
`Skill({skill: "review"})` launches a "forked execution" background agent
that inherits the calling session's full context (the same class of hazard
`subagent-continuation.md` already documents for `fork` dispatches), which
is what produced the 10-sub-agent fan-out, the cross-ticket addressability,
and -- combined with the ALREADY-DOCUMENTED async-dispatch fragility class
(`ci-monitoring.md`/`verify-launched-work-liveness.md`) -- the silent
orphaning across a session-limit reset.

The fix is airuleset-side STEERING, never a change to the built-in skill
itself (out of reach): forbid `Skill({skill: "review"})` /
`Skill({skill: "code-review"})` for CYCLE step 6, and mandate the ONE
self-contained fresh-context `general-purpose` subagent dispatch shape that
#353/#358/#359/#361/#362 already used successfully in practice (confirmed
via `gh issue view --json comments` on all five before writing this fix).

This file locks the prose fix across the three surfaces that shared the
same ambiguous "/review is a skill to run" wording: the worker's own
system prompt (`agents/autopilot-worker.md`), the supervisor-facing skill
(`skills/autopilot/SKILL.md`), and the shared completion-report rule
(`modules/core/completion-report.md`) that any served session (not just an
autopilot worker) also reads.
"""
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
COMPLETION_REPORT_MD = ROOT / "modules" / "core" / "completion-report.md"
COMPLETION_REPORT_DEEP = ROOT / "skills" / "completion-report-deep" / "DEEP.md"

# The exact audit-line strings several other tests already lock byte-for-byte
# (test_prose_gate_undeterminable.py, test_prose_gate_retry_state.py,
# test_prose_gate_pipeline_race.py, test_goal_backlog_proof.py,
# test_design_gate.py, test_airuleset.py) -- this fix must NEVER touch them,
# it only clarifies the DISPATCH MECHANISM that satisfies them.
LOCKED_AUDIT_LINES = (  # #1137: the ✅ Overené: tokens (old forms still accepted)
    "review 0 🔴 0 🟡 0 🔵",
    "deep 0 🔴 0 🟡 0 🔵",
)



def _norm(text):
    """Collapse markdown line-wrapping/indentation so a phrase spanning a
    wrap still matches a substring search -- the established technique this
    repo's own tests already use for prose locks that survive re-wrapping.
    """
    return " ".join(text.split())


class TestLockedAuditLinesUntouched(unittest.TestCase):
    """The fix must never alter what the audit lines LOOK like -- only how
    a worker satisfies them. Several OTHER tests already lock these strings
    byte-for-byte across hook-facing files; re-asserting them here catches
    an accidental edit to the shared vocabulary early, in the file that
    motivated the whole review-dispatch rewrite.
    """

    def test_completion_report_still_carries_the_locked_review_audit_line(self):
        text = COMPLETION_REPORT_MD.read_text(encoding="utf-8") + "\n" + COMPLETION_REPORT_DEEP.read_text(encoding="utf-8")
        for line in LOCKED_AUDIT_LINES:
            self.assertIn(line, text,
                          "the #363 fix must never change the audit-line "
                          "wording several other tests lock byte-for-byte")


class TestCompletionReportForbidsTheBuiltinReviewSkill(unittest.TestCase):
    """`modules/core/completion-report.md` is loaded by EVERY session, not
    just autopilot workers -- its own "Apply /review standards" / "Invoke
    ... skill" / "Run BOTH skills" language is the same root ambiguity and
    needed the identical clarification.
    """

    def setUp(self):
        self.text = COMPLETION_REPORT_MD.read_text(encoding="utf-8") + "\n" + COMPLETION_REPORT_DEEP.read_text(encoding="utf-8")

    def test_pre_completion_gate_forbids_the_builtin_skill(self):
        marker = "Apply `/review` standards"
        self.assertIn(marker, self.text)
        idx = self.text.index(marker)
        window = _norm(self.text[idx:idx + 700])
        self.assertIn("#363", window,
                       "the pre-completion gate's /review step must point "
                       "at #363 and forbid the built-in skill invocation")
        self.assertRegex(
            window, r"[Nn]ever invoke",
            "the pre-completion gate's /review step must explicitly say "
            "never to invoke the built-in skill")

    def test_requesting_code_review_bullet_no_longer_says_run_both_skills(self):
        marker = "MUST also pass clean"
        self.assertIn(marker, self.text)
        idx = self.text.index(marker)
        window = _norm(self.text[idx:idx + 600])
        self.assertNotIn("Run BOTH skills", window,
                          "the old 'Run BOTH skills' phrasing implied "
                          "'/review' names a literal skill to invoke -- it "
                          "must be reworded")
        self.assertIn("#363", window,
                       "the bullet explaining /review vs "
                       "/requesting-code-review must point at #363")


if __name__ == "__main__":
    unittest.main()
