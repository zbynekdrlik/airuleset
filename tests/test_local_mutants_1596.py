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
JOB = "on: [push, pull_request]\njobs:\n  mutants:\n    runs-on: ubuntu-latest\n    steps:\n      - run: cargo mutants --in-diff pr.diff\n"


class TestLocalMutants(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.with_job = self.checkout("with", JOB)
        self.without = self.checkout("without", "on: push\njobs:\n  test:\n    steps:\n      - run: cargo test\n")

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
                        "RUSTFLAGS=-g cargo mutants -p core --features fast --regression x",
                        "cargo mutants --in-diff x.diff -- --file x",
                        "cargo mutants --in-diff x.diff 2>&1 | grep -f words",
                        "cargo mutants --in-diff <(git diff origin/main) --jobs 2",
                        "setsid nice cargo mutants --in-diff x.diff &> log",
                        "systemd-run --user --scope -p MemoryMax=2G cargo mutants",
                        "(cd crates/a && cargo mutants)"):
            with self.subTest(command=command):
                r = self.ask(command)
                self.assertEqual(r.returncode, 2, r.stderr)
                self.assertIn("ci.yml", r.stderr)
                self.assertIn("-f <file>", r.stderr)

    def test_the_folder_of_the_run_decides(self):
        self.assertEqual(self.ask("cargo mutants", self.with_job / "crates" / "a").returncode, 2)
        self.assertEqual(self.ask("cd %s && cargo mutants" % self.with_job, self.without).returncode, 2)
        self.assertEqual(self.ask("cargo mutants -d %s" % self.with_job, self.without).returncode, 2)
        self.assertEqual(self.ask("cargo mutants --manifest-path %s/Cargo.toml" % self.with_job, self.without).returncode, 2)
        for elsewhere in ("cd %s && cargo mutants", "pushd %s && cargo mutants", "cargo mutants -d%s", "cargo mutants --dir=%s",
                          "cargo mutants --manifest-path %s/Cargo.toml", "(cd %s && cargo mutants)"):
            with self.subTest(elsewhere=elsewhere):
                self.assertEqual(self.ask(elsewhere % self.without).returncode, 0)
        self.assertEqual(self.ask("(cd %s && git pull); cargo mutants" % self.with_job, self.without).returncode, 0)

    def test_a_folder_nobody_can_read_passes(self):
        for command in ('cd "$OTHER" && cargo mutants', "cd $(mktemp -d) && cargo mutants", "cd - && cargo mutants",
                        "popd; cargo mutants", "cargo mutants -d $D", "(cd ../without && x=$(git log) && cargo mutants)"):
            with self.subTest(command=command):
                self.assertEqual(self.ask(command).returncode, 0)

    def test_only_a_job_of_every_push_counts(self):
        for name, workflow in (("by hand", JOB.replace("on: [push, pull_request]", "on: workflow_dispatch")),
                               ("a name", "on: push\njobs:\n  a:\n    name: no cargo mutants here yet\n"),
                               ("a comment", "on: push\njobs:\n  a:\n    steps: []   # cargo mutants runs by hand\n")):
            with self.subTest(name=name):
                self.assertEqual(self.ask("cargo mutants", self.checkout(name, workflow)).returncode, 0)

    def test_a_project_without_the_job_runs_it_here(self):
        self.assertEqual(self.ask("cargo mutants --in-diff x.diff", self.without).returncode, 0)
        self.assertEqual(self.ask("cargo mutants", self.root).returncode, 0)            # no checkout at all

    def test_one_file_a_list_and_everything_else_pass(self):
        for command in ("cargo mutants -f src/lib.rs --re gain",
                        "cargo mutants --file=src/lib.rs",
                        "timeout 400 cargo mutants --in-diff x.diff -F 'in Line::(pong|takes)' --jobs 1",
                        "cargo mutants --in-diff x.diff --re 'in gain'",
                        "cargo mutants --in-diff x.diff --list",
                        "cargo mutants --version", "cargo mutants --help", "cargo mutants --emit-schema config",
                        "cargo mutants --in-diff <(git diff origin/main) -f src/lib.rs", "cargo mutants -vf src/lib.rs",
                        "cargo mutants 2>&1 --re gain", "cargo mutants --in-diff pr#12.diff -f src/lib.rs",
                        "cargo test --all-targets  # the full gate (cargo mutants runs in CI)",
                        "# unit tests only; cargo mutants is the CI's job\ncargo test",
                        "# don't push yet\ngit commit -m 'ci: shards; cargo mutants in four'",
                        "echo it\\'s; git commit -m 'a; cargo mutants b'",
                        "cat > n.md <<'END-OF-NOTE'\ncargo mutants\nEND-OF-NOTE",
                        "cat <<A - <<B\nx\nA\ncargo mutants\nB",
                        "cargo test --all-targets", "cargo install cargo-mutants",
                        "grep -n 'cargo mutants' .github/workflows/ci.yml",
                        "git commit -m 'ci: cargo mutants in four shards'",
                        "cat > notes.md <<'EOF'\ncargo mutants --in-diff x.diff\nEOF",
                        "cargo mutants 'never closed"):
            with self.subTest(command=command):
                r = self.ask(command)
                self.assertEqual(r.returncode, 0, r.stderr)

    def test_an_exception_counts_wherever_it_stands_and_needs_a_reason(self):
        ok = "  # airuleset:local-mutants-ok the CI job is what I repair"
        for command in ("cargo mutants --in-diff x.diff", "cargo mutants 2>&1 | tail -5", "cargo mutants > log 2>&1",
                        "cargo mutants && echo done", "nohup cargo mutants &", "bash -c 'cargo mutants'",
                        "(cd crates && cargo mutants)"):
            with self.subTest(command=command):
                self.assertEqual(self.ask(command + ok).returncode, 0)
                self.assertEqual(self.ask(ok.strip() + "\n" + command).returncode, 0)
                self.assertEqual(self.ask(command + "  # airuleset:local-mutants-ok").returncode, 2)

    def test_a_guard_without_its_reader_refuses_nothing(self):
        lone = self.root / "hooks" / HOOK.name
        lone.parent.mkdir()
        lone.write_text(HOOK.read_text())
        payload = json.dumps({"tool_name": "Bash", "tool_input": {"command": "cargo mutants"}, "cwd": str(self.with_job)})
        done = subprocess.run(["bash", str(lone)], input=payload, capture_output=True, text=True, timeout=30,
                              env={**os.environ, "HOME": str(self.root)})
        self.assertEqual(done.returncode, 0)

    def test_the_skill_says_where_the_run_belongs(self):
        text = (REPO / "skills/mutation-testing/SKILL.md").read_text(encoding="utf-8")
        self.assertIn("cargo mutants -f <file>", text)


if __name__ == "__main__":
    unittest.main()
