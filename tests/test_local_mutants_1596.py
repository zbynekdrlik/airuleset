"""A whole mutation run belongs to the project's CI, not to the shared computer (issue 1596).

28.12.2026: twelve projects ran `cargo mutants` by hand on dev1 at a load of 98, each beside
the same job in its CI on GitHub's free machines."""
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

import _guard_reach

REPO = Path(__file__).resolve().parent.parent
HOOK = REPO / "hooks" / "block-local-mutants.sh"
JOB = "jobs:\n  mutants:\n    runs-on: ubuntu-latest\n    steps:\n      - run: cargo mutants --in-diff pr.diff\n"


class TestLocalMutants(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.with_job = self.checkout("with", JOB)
        self.without = self.checkout("without", "jobs:\n  test:\n    steps:\n      - run: cargo test\n")

    def checkout(self, name, workflow):
        top = self.root / name
        (top / ".github" / "workflows").mkdir(parents=True)
        (top / ".git").mkdir()
        (top / "crates" / "a").mkdir(parents=True)
        (top / ".github" / "workflows" / "ci.yml").write_text(workflow)
        return top

    def ask(self, command, cwd=None):
        payload = json.dumps({"tool_name": "Bash", "tool_input": {"command": command}, "cwd": str(cwd or self.with_job)})
        return _guard_reach.run(["bash", str(HOOK)], input=payload, capture_output=True, text=True, timeout=30,
                                env={**os.environ, "HOME": str(self.root)})

    def test_a_run_over_the_diff_or_the_tree_is_refused(self):
        for command in ("cargo mutants --in-diff /tmp/m185.diff --baseline=skip --timeout 240 --jobs 3 -- --all-targets",
                        "cargo mutants",
                        "cargo +nightly mutants --jobs 2",
                        "cargo --locked mutants --in-diff x.diff",
                        "cargo-mutants mutants --in-diff x.diff",
                        "git diff origin/main... > x.diff && timeout 3400 cargo mutants --in-diff x.diff -o /tmp/out",
                        "nohup nice -n 10 cargo mutants --shard 1/4 > log 2>&1 &",
                        "bash -c 'cargo mutants --in-diff x.diff'",
                        "RUSTFLAGS=-g cargo mutants -p core"):
            with self.subTest(command=command):
                r = self.ask(command)
                self.assertEqual(r.returncode, 2, r.stderr)
                self.assertIn("ci.yml", r.stderr)
                self.assertIn("-f <file>", r.stderr)

    def test_the_folder_of_the_run_decides(self):
        self.assertEqual(self.ask("cargo mutants", self.with_job / "crates" / "a").returncode, 2)
        self.assertEqual(self.ask("cd %s && cargo mutants" % self.with_job, self.without).returncode, 2)
        self.assertEqual(self.ask("cargo mutants -d %s" % self.with_job, self.without).returncode, 2)
        self.assertEqual(self.ask("cd %s && cargo mutants" % self.without).returncode, 0)

    def test_a_project_without_the_job_runs_it_here(self):
        self.assertEqual(self.ask("cargo mutants --in-diff x.diff", self.without).returncode, 0)
        self.assertEqual(self.ask("cargo mutants", self.root).returncode, 0)            # no checkout at all

    def test_one_file_a_list_and_everything_else_pass(self):
        for command in ("cargo mutants -f src/lib.rs --re gain",
                        "cargo mutants --file=src/lib.rs",
                        "cargo mutants --in-diff x.diff --list",
                        "cargo mutants --version", "cargo mutants --help",
                        "cargo test --all-targets", "cargo install cargo-mutants",
                        "grep -n 'cargo mutants' .github/workflows/ci.yml",
                        "git commit -m 'ci: cargo mutants in four shards'",
                        "cat > notes.md <<'EOF'\ncargo mutants --in-diff x.diff\nEOF",
                        "cargo mutants --in-diff x.diff   # airuleset:local-mutants-ok the CI job is what I repair"):
            with self.subTest(command=command):
                r = self.ask(command)
                self.assertEqual(r.returncode, 0, r.stderr)

    def test_an_exception_needs_a_reason(self):
        self.assertEqual(self.ask("cargo mutants  # airuleset:local-mutants-ok").returncode, 2)

    def test_the_skill_says_where_the_run_belongs(self):
        text = (REPO / "skills/mutation-testing/SKILL.md").read_text(encoding="utf-8")
        self.assertIn("cargo mutants -f <file>", text)


if __name__ == "__main__":
    unittest.main()
