"""Situational rules live in on-demand skills; the module at the old path is a
short stub that points at its skill (#37). The skill text is free to change
(#1505): these tests lock that the skill exists, is managed, is hidden from the
slash menu, and that the stub still leads to it.
"""

from pathlib import Path
from unittest import TestCase, main

import sys
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import airuleset

ROOT = Path(__file__).resolve().parent.parent


def read(rel):
    return (ROOT / rel).read_text(encoding="utf-8")


# skill name -> module stub that points at it
NEW_SKILLS = {
    "verify-issue-still-valid": "modules/quality/verify-issue-still-valid.md",
    "investigate-existing-first": "modules/quality/investigate-existing-first.md",
    "post-deploy-verification": "modules/deploy/post-deploy-verification.md",
    "regression-test-first": "modules/quality/regression-test-first.md",
    "ci-push-discipline": "modules/core/ci-push-discipline.md",
    "comprehensive-logging": "modules/quality/comprehensive-logging.md",
    "verify-launched-work-liveness": "modules/quality/verify-launched-work-liveness.md",
    "pr-merge-policy": "modules/core/pr-merge-policy.md",
    "deliver-files-as-urls": "modules/core/deliver-files-as-urls.md",
}


class TestWave2SkillConversions(TestCase):
    def test_skills_exist_and_are_managed(self):
        for name in NEW_SKILLS:
            self.assertTrue(
                (ROOT / "skills" / name / "SKILL.md").exists(), name)
            self.assertIn(name, airuleset.SKILL_NAMES)

    def test_skills_are_background_knowledge_not_slash_commands(self):
        for name in NEW_SKILLS:
            head = read(f"skills/{name}/SKILL.md")[:700]
            self.assertIn("user-invocable: false", head, name)
            self.assertIn("name: " + name, head, name)

    def test_stub_remains_at_old_path_short_and_points_to_the_skill(self):
        profile = read("profiles/universal.profile")
        for name, stub in NEW_SKILLS.items():
            self.assertTrue((ROOT / stub).exists(), stub)
            t = read(stub)
            self.assertIn(name, t, f"{stub} must point to skill {name}")
            self.assertLess(len(t.splitlines()), 12,
                             f"{stub} must stay a stub, was {len(t.splitlines())} lines")
            # never deleted from the profile — same import path, now a stub
            self.assertIn(stub, profile)

    def test_stub_never_shorter_than_a_bare_pointer_would_allow_content_loss(self):
        # Sanity: a stub must not be EMPTY / a single line with nothing else —
        # it should carry at minimum the heading + pointer paragraph.
        for name, stub in NEW_SKILLS.items():
            t = read(stub)
            self.assertGreater(len(t.strip()), 80, stub)

    # --- Light-lock guards that pre-date this ticket: the stub must keep the
    # specific phrases OTHER tests already assert against the module path. ---

    def test_pr_merge_policy_stub_keeps_authority_phrase_and_drops_ping_line(self):
        t = read("modules/core/pr-merge-policy.md")
        self.assertIn("airuleset.py authority", t)
        self.assertNotIn("Send the milestone ping", t)

    def test_deliver_files_stub_keeps_cross_reference(self):
        t = read("modules/core/deliver-files-as-urls.md")
        self.assertIn("receive-files-via-upload-url", t)


class TestDeliberatelyKeptInlineCandidates(TestCase):
    """Documents (and locks) the candidates from the #37 table that were
    evaluated and deliberately NOT converted, because on-demand loading
    would weaken enforcement that other tests already depend on."""

    def test_claude_code_tooling_stays_inline(self):
        self.assertIn("modules/core/claude-code-tooling.md",
                       read("profiles/universal.profile"))
        self.assertNotIn("claude-code-tooling", airuleset.SKILL_NAMES)

    def test_ci_monitoring_stays_inline(self):
        self.assertIn("modules/core/ci-monitoring.md",
                       read("profiles/universal.profile"))
        self.assertNotIn("ci-monitoring", airuleset.SKILL_NAMES)

    def test_salvage_before_discarding_work_stays_inline(self):
        self.assertIn("modules/core/salvage-before-discarding-work.md",
                       read("profiles/universal.profile"))
        self.assertNotIn("salvage-before-discarding-work", airuleset.SKILL_NAMES)

    def test_durable_decisions_to_tickets_stays_inline(self):
        self.assertIn("modules/quality/durable-decisions-to-tickets.md",
                       read("profiles/universal.profile"))
        self.assertNotIn("durable-decisions-to-tickets", airuleset.SKILL_NAMES)


if __name__ == "__main__":
    main()
