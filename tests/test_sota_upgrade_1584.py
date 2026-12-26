"""#1584: `/sota-upgrade`, one command for the whole project. What of it other code or the owner relies on."""
import re
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

import airuleset  # noqa: E402
import cli_usage  # noqa: E402

TEXT = (REPO / "skills/sota-upgrade/SKILL.md").read_text(encoding="utf-8")
FLAT = " ".join(TEXT.split())


class SotaUpgrade(unittest.TestCase):

    def test_only_the_owner_starts_it_and_it_is_where_projects_are_built(self):
        front = TEXT.split("---", 2)[1]
        self.assertIn("user-invocable: true", front)
        self.assertIn("disable-model-invocation: true", front)
        for user, has in (("wall-songs", True), ("newlevel", True), ("gatekeeper", True), ("david1", False), ("miva1", False)):
            self.assertEqual("sota-upgrade" in airuleset.skill_names_for_user(user), has, user)

    def test_the_title_of_the_report_is_the_one_the_monthly_review_reads(self):
        form = re.search(r'gh issue create -R zbynekdrlik/airuleset --title "([^"]+)"', TEXT).group(1)
        title = form.replace("<repository>", "wall-songs").replace("<model id>", "claude-opus-5-6").replace("<YYYY-MM-DD>", "2026-12-27")
        self.assertNotIn("<", title)
        import json
        self.assertEqual(cli_usage.upgraded(lambda argv: (0, json.dumps([{"title": title}])), "claude-opus-5-6"), {"wall-songs"})

    def test_the_report_passes_the_gate_for_new_tickets(self):
        for line in ("Scope-gate: separate-work", "Dedup-checked: ", "Impact: "):
            self.assertIn("`" + line, TEXT)

    def test_the_owner_says_yes_before_anything_changes(self):
        self.assertIn("Until his yes nothing in the project changes", FLAT)

    def test_every_shared_stack_of_the_house_is_named(self):
        shared = (REPO / "rules/house-stack.md").read_text(encoding="utf-8").split("#### Shared parts")[1].split("####")[0]
        for stack in set(re.findall(r"`([a-z]+stack)`", shared)):
            self.assertIn("`%s`" % stack, TEXT)


if __name__ == "__main__":
    unittest.main()
