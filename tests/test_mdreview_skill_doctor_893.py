"""/mdreview reads /skill-doctor for what the audit artifact does not have, and
never retires a skill on its per-machine usage columns (#893, reworded #1505)."""

from pathlib import Path
from unittest import TestCase, main

ROOT = Path(__file__).resolve().parent.parent
SKILL = " ".join((ROOT / "skills" / "mdreview" / "SKILL.md")
                 .read_text(encoding="utf-8").split())


class TestSkillDoctor(TestCase):
    def test_invocation_and_signals(self):
        self.assertIn("echo '/skill-doctor' | claude -p", SKILL)
        self.assertIn("what each skill costs per turn, duplicate sources and "
                      "the state of plugins", SKILL)

    def test_usage_columns_do_not_retire_a_skill(self):
        self.assertIn("cover one machine and 7 days, so they are no reason to "
                      "retire a skill; `zero_caller_skills` is", SKILL)


if __name__ == "__main__":
    main()
