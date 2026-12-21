# tests/test_playbook.py
import sys
from pathlib import Path
from unittest import TestCase
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import airuleset


REPO = airuleset.REPO_DIR

class TestPlaybookRuleModule(TestCase):
    def test_module_exists_and_in_profile(self):
        mod = REPO / "modules" / "core" / "project-playbook-maintenance.md"
        self.assertTrue(mod.exists(), "rule module missing")
        entries = airuleset.parse_profile(airuleset.UNIVERSAL_PROFILE)
        self.assertIn("modules/core/project-playbook-maintenance.md", entries)


class TestPlaybookReviewSkill(TestCase):
    def test_skill_present_and_registered(self):
        skill = REPO / "skills" / "playbook-review" / "SKILL.md"
        self.assertTrue(skill.exists(), "playbook-review SKILL.md missing")
        self.assertIn("playbook-review", airuleset.SKILL_NAMES)


class TestPlaybookCleanupSkill(TestCase):
    def test_present_and_registered(self):
        self.assertTrue((REPO / "skills" / "playbook-cleanup" / "SKILL.md").exists())
        self.assertIn("playbook-cleanup", airuleset.SKILL_NAMES)


class TestAutopilotAndDocs(TestCase):
    def test_autopilot_worker_runs_playbook_review(self):
        t = (REPO / "agents" / "autopilot-worker.md").read_text()
        self.assertIn("playbook-review", t)
