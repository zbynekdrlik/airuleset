"""Where a new rule goes, and that the length of the rules is a measure, never a target."""

from pathlib import Path
from unittest import TestCase, main

ROOT = Path(__file__).resolve().parent.parent


def read(rel):
    return (ROOT / rel).read_text(encoding="utf-8")


class TestRuleIntakeGate(TestCase):
    def test_universal_profile_has_no_size_target(self):
        t = read("profiles/universal.profile")
        self.assertNotIn("Target: <800", t)
        self.assertIn("metric, never a target", t)

    def test_project_claude_md_carries_the_gate(self):
        t = read("CLAUDE.md")
        self.assertIn("Rule intake gate", t)
        self.assertIn("A script can check it", t)
        self.assertIn("hooks/situational-triggers.conf", t)

    def test_the_rules_are_read_again_for_every_model(self):
        self.assertIn("On every new model generation go through the rules again with the `prompt-audit`", read("CLAUDE.md"))


if __name__ == "__main__":
    main()
