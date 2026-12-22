"""Locks the /mdreview procedure: the review asks whether the current model
still needs a rule and whether it agrees with the code, never how long it is;
text needed only sometimes moves to a surface that loads on demand.

Also kills the stale claim ("current models do NOT drop instructions due to
length") that current official docs contradict, and the three-way size-target
contradiction (profile <800/<50KB vs rules-audit <400/<30KB vs mdreview
no-target).
"""

from pathlib import Path
from unittest import TestCase, main

ROOT = Path(__file__).resolve().parent.parent


def read(rel):
    return (ROOT / rel).read_text(encoding="utf-8")


class TestMdreviewContentAxes(TestCase):
    SKILL = "skills/mdreview/SKILL.md"

    def _text(self):
        return " ".join(read(self.SKILL).split())

    def test_content_is_the_indicator_not_line_count(self):
        t = self._text()
        self.assertIn("whether the current model still needs it and whether it "
                      "agrees with the code, not how long it is", t)
        self.assertIn("context_ratchet.json", t)

    def test_runs_prompt_audit_against_the_live_model(self):
        t = self._text()
        self.assertIn("Read the model name from this session's environment", t)
        self.assertIn("Run `prompt-audit` from the bundled skill", t)
        self.assertIn("the targets' own files from `target_governance`", t)

    def test_situational_text_is_moved_and_changes_need_a_source(self):
        t = self._text()
        self.assertIn("a `paths:` rule, a companion or a reference file, when "
                      "it is needed only sometimes", t)
        self.assertIn("A change needs a source", t)
        self.assertIn("Nothing is applied without the owner's answer", t)


class TestSizeTargetContradictionGone(TestCase):
    def test_rules_audit_is_stub(self):
        # v2 (#858): rules-audit is now a stub pointing to /mdreview
        t = read("skills/rules-audit/SKILL.md")
        self.assertNotIn("<400 lines", t)
        self.assertNotIn("<400/<30", t)
        # The stub references mdreview as the replacement
        self.assertIn("mdreview", t.lower())

    def test_universal_profile_has_no_size_target(self):
        t = read("profiles/universal.profile")
        self.assertNotIn("Target: <800", t)
        self.assertIn("metric, never a target", t)


class TestRuleIntakeGate(TestCase):
    def test_project_claude_md_carries_the_gate(self):
        t = read("CLAUDE.md")
        self.assertIn("Rule intake gate", t)
        self.assertIn("Mechanically checkable?", t)
        self.assertIn("Situational", t)
        self.assertIn("originating incident + date", t)


class TestReauditTrigger(TestCase):
    """#423/#858: rules and hook messages are re-audited on every new model
    generation and Claude Code release; the owner starts it by hand."""

    def test_trigger_and_invocation(self):
        t = " ".join(read("skills/mdreview/SKILL.md").split())
        self.assertIn("on every new model generation and after every Claude "
                      "Code release", t)
        self.assertIn("the messages that hooks and gates show to a session", t)
        self.assertIn("user-invocable: true", t)


if __name__ == "__main__":
    main()
