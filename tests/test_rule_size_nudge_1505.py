"""#1505: editing a rule file Claude cannot read to the end says so, to Claude.

`nudge-module-context-cost.sh` printed to stderr, which Claude never sees from a
PreToolUse hook that exits 0 (code.claude.com/docs/en/hooks.md, "Exit code 0").
The documented channel is JSON on stdout with
`hookSpecificOutput.additionalContext`.
"""
import json
import os
import subprocess
import tempfile
import unittest

from _hook_state_cleanup import hermetic_hook_env

REPO_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HOOK = os.path.join(REPO_DIR, "hooks", "nudge-module-context-cost.sh")


class RuleSizeNudge(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="rule-nudge-")
        self.addCleanup(tmp.cleanup)
        self.repo = os.path.join(tmp.name, "my project")
        os.makedirs(os.path.join(self.repo, ".git"))
        self.env = hermetic_hook_env(self)

    def write(self, rel, text):
        path = os.path.join(self.repo, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        return path

    def fire(self, path, tool="Edit"):
        payload = json.dumps({"tool_name": tool, "tool_input": {"file_path": path}})
        r = subprocess.run(["bash", HOOK], input=payload, capture_output=True, text=True,
                           timeout=30, env=self.env)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r

    def told(self, path, tool="Edit"):
        """What Claude reads: the additionalContext of the hook's JSON, or ''."""
        out = self.fire(path, tool).stdout
        if not out.strip():
            return ""
        spec = json.loads(out)["hookSpecificOutput"]
        self.assertEqual(spec["hookEventName"], "PreToolUse")
        self.assertNotIn("permissionDecision", spec, "the nudge must not decide about the edit")
        return spec["additionalContext"]

    def test_a_rule_over_the_limit_names_size_loss_and_command(self):
        text = self.told(self.write(".claude/rules/sub/area.md", "x" * 40001))
        self.assertIn("40,001 characters", text)
        self.assertIn("40,000", text)
        self.assertIn("150,000", text)
        self.assertIn("airuleset.py rules-split '%s' --apply" % self.repo, text)
        self.assertLess(len(text), 600)

    def test_characters_are_counted_not_bytes(self):
        self.assertEqual(self.told(self.write(".claude/rules/area.md", "ž" * 40000)), "")
        self.assertIn("40,001", self.told(self.write(".claude/rules/area.md", "ž" * 40001)))

    def test_other_files_are_quiet(self):
        for rel in (".claude/rules-reference/area.md", ".claude/rules/area.txt", "docs/area.md"):
            r = self.fire(self.write(rel, "x\n" * 50000))
            self.assertEqual((rel, r.stdout, r.stderr), (rel, "", ""))

    def test_a_new_file_is_quiet(self):
        r = self.fire(os.path.join(self.repo, ".claude", "rules", "new.md"), "Write")
        self.assertEqual((r.stdout, r.stderr), ("", ""))

    def test_a_long_project_claude_md(self):
        self.assertEqual(self.told(self.write("CLAUDE.md", "line\n" * 200)), "")
        text = self.told(self.write("CLAUDE.md", "line\n" * 201))
        self.assertIn("201 lines", text)
        self.assertIn("playbook-cleanup", text)
        self.assertNotIn("rules-split", text)

    def test_a_claude_md_below_the_project_root_is_quiet(self):
        self.assertEqual(self.told(self.write("docs/CLAUDE.md", "line\n" * 500)), "")

    def test_a_worktree_root_counts_as_a_project_root(self):
        self.write("wt/.git", "gitdir: elsewhere\n")
        self.assertIn("300 lines", self.told(self.write("wt/CLAUDE.md", "line\n" * 300)))

    def test_no_airuleset_call_for_these_paths(self):
        """It runs on every edit: a slow `airuleset.py` start is for modules/ only."""
        path = self.write(".claude/rules/area.md", "x" * 50000)
        payload = json.dumps({"tool_input": {"file_path": path}})
        r = subprocess.run(["bash", "-x", HOOK], input=payload, capture_output=True, text=True,
                           timeout=30, env=self.env)
        self.assertIn("50,000", r.stdout)
        self.assertNotIn("context-baseline", r.stderr)

    def test_the_module_cost_reaches_claude_and_stays_on_stderr(self):
        path = os.path.join(REPO_DIR, "modules", "core", "statusline-vocabulary.md")
        self.assertIn("Context-cost:", self.told(path))
        self.assertIn("Context-cost:", self.fire(path).stderr)

    def test_over_the_ceiling_it_says_so_instead_of_breaking(self):
        """`context-baseline --check` exits 1 there; the hook then read two numbers and died (24.12.2026)."""
        hook = self.write("hooks/nudge-module-context-cost.sh", open(HOOK, encoding="utf-8").read())
        self.write("profiles/universal.profile", "")
        self.write("tests/context_ratchet.json", json.dumps({"ceilings": {"modules_resolved_bytes": 100}}))
        self.write("airuleset.py", "print('OVER: modules_resolved_bytes = 117 > ceiling 100')\nraise SystemExit(1)\n")
        payload = json.dumps({"tool_input": {"file_path": self.write("modules/core/x.md", "text\n")}})
        r = subprocess.run(["bash", hook], input=payload, capture_output=True, text=True, timeout=30, env=self.env)
        self.assertEqual((r.returncode, "117 B / 100 B ceiling (headroom: -17 B)" in r.stdout), (0, True), r.stderr)

    def test_a_modules_folder_of_another_project_does_not_reach_claude(self):
        self.assertEqual(self.told(self.write("modules/pos/README.md", "text\n")), "")


if __name__ == "__main__":
    unittest.main()
