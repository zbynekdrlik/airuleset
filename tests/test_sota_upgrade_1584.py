"""#1584: `/sota-upgrade`, one command for the whole project. What of it other code or the owner relies on."""
import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(REPO), str(REPO / "tests")]

import airuleset  # noqa: E402
import cli_usage  # noqa: E402
from _hook_state_cleanup import hermetic_hook_env  # noqa: E402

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
        for repository, model in (("wall-songs", "claude-opus-5-6"), ("zbynekdrlik/wall-songs", "claude-opus-5-6[1m]")):
            title = form.replace("<repository>", repository).replace("<model id>", model).replace("<YYYY-MM-DD>", "2026-12-27")
            self.assertNotIn("<", title)
            self.assertEqual(cli_usage.upgraded(lambda argv: (0, json.dumps([{"title": title}])), "claude-opus-5-6"), {"wall-songs"})
            self.assertEqual(cli_usage.upgraded(lambda argv: (0, json.dumps([{"title": title}])), "claude-opus-5"), set())

    def test_the_report_passes_the_gate_for_new_tickets(self):
        lines = [re.search(r"`(%s: [^`]+)`" % k, TEXT.split("## 6.")[1]).group(1) for k in ("Scope-gate", "Dedup-checked", "Impact")]
        for body, wanted in (("\n".join(lines), 0), ("no lines at all", 2)):
            with tempfile.TemporaryDirectory() as d:
                Path(d, "report.md").write_text(body)
                command = 'gh issue create -R zbynekdrlik/airuleset --title "sota-upgrade: app, m, 2026-12-27" --body-file %s/report.md' % d
                r = subprocess.run(["bash", str(REPO / "hooks/block-ungated-issue-filing.sh")], capture_output=True, text=True, env=hermetic_hook_env(self),
                                   input=json.dumps({"session_id": "t1584", "cwd": d, "tool_name": "Bash", "tool_input": {"command": command}}))
            self.assertEqual(r.returncode, wanted, r.stderr[-400:])

    def test_the_owner_says_yes_before_anything_changes(self):
        self.assertIn("Until the owner says yes nothing in the project changes", FLAT)

    def test_a_project_keeps_its_language(self):
        self.assertIn("The project keeps its language and its stack", FLAT)

    def test_every_shared_stack_of_the_house_is_named(self):
        shared = (REPO / "rules/house-stack.md").read_text(encoding="utf-8").split("#### Shared parts")[1].split("####")[0]
        for stack in set(re.findall(r"`([a-z]+stack)`", shared)):
            self.assertIn("`%s`" % stack, TEXT)


if __name__ == "__main__":
    unittest.main()
