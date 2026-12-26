"""#1576: one CI run takes at most half of the machines all projects share.

26.12.2026: a pull request of fohmixer had 333 mutation shards and no `max-parallel`. It held all of the
account's 40 machines for three hours, and ten other projects waited.
"""
import json
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
HOOK = REPO / "hooks" / "pre-push-lint.sh"
sys.path.insert(0, str(REPO / "hooks"))
sys.path.insert(0, str(REPO / "tests"))

import ci_machine_share as share  # noqa: E402
from _hook_state_cleanup import hermetic_hook_env  # noqa: E402

DYNAMIC = """
  mutation%(n)s:
    runs-on: ubuntu-24.04
    strategy:
      fail-fast: false%(cap)s
      matrix:
        shard: ${{ fromJSON(needs.list.outputs.shards) }}
    steps: [{run: "true"}]
"""


def workflow(*jobs):
    return "name: CI\non: [pull_request]\njobs:\n  test:\n    runs-on: ubuntu-24.04\n    steps: [{run: 'true'}]\n" + "".join(jobs)


def dynamic(n="", cap=None):
    return DYNAMIC % {"n": n, "cap": "" if cap is None else "\n      max-parallel: %s" % cap}


def matrix(body, runs_on="ubuntu-latest", cap=None):
    return ("\n  many:\n    runs-on: %s\n    strategy:\n%s      matrix:\n%s    steps: [{run: 'true'}]\n"
            % (runs_on, "" if cap is None else "      max-parallel: %s\n" % cap,
               textwrap.indent(textwrap.dedent(body), " " * 8)))


class HowManyAtOnce(unittest.TestCase):
    def verdict(self, *jobs):
        return share.verdict(workflow(*jobs))

    def test_a_matrix_of_unknown_size_needs_a_limit(self):
        self.assertIn("mutation", self.verdict(dynamic()))
        self.assertIsNone(self.verdict(dynamic(cap=10)))

    def test_all_matrices_of_a_run_count_together(self):
        self.assertIsNone(self.verdict(dynamic("-a", 10), dynamic("-b", 10)))
        self.assertIsNotNone(self.verdict(dynamic("-a", 10), dynamic("-b", 11)))

    def test_the_number_it_names_fits_beside_the_small_matrices(self):
        """fohmixer: four browser tests beside two mutation matrices; twice 10 would be refused again."""
        browsers = matrix("project: [chromium, ipad]\nshard: [1, 2]\n")
        self.assertIn("max-parallel: 8`", self.verdict(browsers, dynamic("-a"), dynamic("-b")))
        self.assertIsNone(self.verdict(browsers, dynamic("-a", 8), dynamic("-b", 8)))
        self.assertIn("max-parallel: 10`", self.verdict(dynamic()))
        self.assertIn("max-parallel: 1`", self.verdict(*[dynamic("-%d" % i) for i in range(30)]))

    def test_without_room_beside_the_others_all_of_them_get_a_number(self):
        three = [dynamic("-a", 10), dynamic("-b", 10), dynamic("-c", 10)]
        for jobs in (three, three[:2] + [dynamic("-c", 50)]):
            self.assertRegex(self.verdict(*jobs), "max-parallel: 6`.*mutation-a, mutation-b, mutation-c")

    def test_a_long_list_needs_a_limit_a_short_one_does_not(self):
        numbers = "shard: %s\n" % list(range(200))
        self.assertIn("200", self.verdict(matrix(numbers)))
        self.assertIsNone(self.verdict(matrix(numbers, cap=10)))
        self.assertIsNone(self.verdict(matrix("shard: [0, 1, 2, 3, 4, 5, 6, 7]\n")))

    def test_the_axes_multiply_and_include_adds(self):
        self.assertIsNone(self.verdict(matrix("os: [a, b, c, d]\nshard: [1, 2, 3, 4, 5]\n")))
        self.assertIsNotNone(self.verdict(matrix("os: [a, b, c]\nshard: [1, 2, 3, 4, 5, 6, 7]\n")))
        self.assertIsNotNone(self.verdict(matrix("include: ${{ fromJSON(needs.x.outputs.y) }}\n")))
        self.assertIsNotNone(self.verdict(matrix("include: %s\n" % json.dumps([{"a": i} for i in range(21)]))))

    def test_exclude_takes_away_and_include_adds_or_extends_as_github_does(self):
        grid = "os: [a, b, c, d, e]\nshard: [1, 2, 3, 4, 5]\n"
        self.assertIn("25", self.verdict(matrix(grid)))
        self.assertIsNone(self.verdict(matrix(grid + "exclude: [{os: a}]\n")))
        self.assertIsNone(self.verdict(matrix("n: %s\ninclude: [{n: 0, x: 1}, {y: 2}]\n" % list(range(20)))))
        self.assertIn("21", self.verdict(matrix("n: %s\ninclude: [{n: 99}]\n" % list(range(20)))))
        self.assertIsNone(self.verdict(matrix("n: [1, 2]\ninclude: [x]\nexclude: [y]\n")))

    def test_the_whole_matrix_can_be_an_expression(self):
        job = ("\n  m:\n    runs-on: ubuntu-latest\n    strategy:\n      matrix: ${{ fromJSON(needs.x.outputs.m) }}\n"
               "    steps: [{run: 'true'}]\n")
        self.assertIsNotNone(self.verdict(job))

    def test_own_machines_are_not_counted(self):
        self.assertIsNone(self.verdict(dynamic().replace("ubuntu-24.04", "[self-hosted, dev2-ci]")))
        self.assertIsNone(self.verdict(dynamic().replace("runs-on: ubuntu-24.04", "runs-on:\n      labels: self-hosted")))
        by_stream = """${{ fromJSON(format('["self-hosted","shadow-{0}"]', matrix.shard)) }}"""     # odoo-erp
        self.assertIsNone(self.verdict(dynamic().replace("ubuntu-24.04", by_stream)))
        self.assertIsNotNone(self.verdict(dynamic().replace("ubuntu-24.04", "${{ matrix.os }}")))

    def test_every_kind_of_githubs_machines_is_counted(self):
        for label in ("windows-2025", "macOS-latest", "Ubuntu-latest", "[ubuntu-latest]"):
            self.assertIsNotNone(self.verdict(dynamic().replace("ubuntu-24.04", label)), label)
        called = "\n  m:\n    uses: ./.github/workflows/x.yml\n    strategy:\n      matrix: ${{ fromJSON(needs.x.outputs.m) }}\n"
        self.assertIsNotNone(self.verdict(called))
        self.assertIsNone(self.verdict(dynamic().replace("ubuntu-24.04", "devbridge-win")))

    def test_a_limit_that_is_no_number_is_no_limit(self):
        self.assertIsNotNone(self.verdict(dynamic(cap="${{ vars.SHARDS }}")))

    def test_what_is_no_workflow_is_let_through(self):
        for text in ("", "jobs: 3", "a: [", "jobs:\n  x: null\n", "jobs:\n  x: {strategy: 1}\n", "- 1\n", "a: 2026-13-45\n"):
            self.assertIsNone(share.verdict(text), text)


class AtThePush(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name)
        self.git("init", "-q", "-b", "dev")
        self.git("commit", "-q", "--allow-empty", "-m", "first")
        self.first = subprocess.run(["git", "rev-parse", "HEAD"], cwd=self.repo, capture_output=True, text=True).stdout.strip()

    def git(self, *a):
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", *a],
                       cwd=self.repo, check=True, capture_output=True)

    def push(self, text, name="ci.yml", cwd=None):
        d = self.repo / ".github" / "workflows"
        d.mkdir(parents=True, exist_ok=True)
        (d / name).write_text(text)
        self.git("add", "-A")
        self.git("commit", "-q", "--allow-empty", "-m", "x")
        payload = {"tool_input": {"command": "git push origin dev"}, "cwd": str(cwd or self.repo)}
        return subprocess.run(["bash", str(HOOK)], input=json.dumps(payload), cwd=cwd or self.repo,
                              capture_output=True, text=True, timeout=60, env=hermetic_hook_env(self))

    def test_the_push_is_refused_with_the_line_to_add(self):
        r = self.push(workflow(dynamic()))
        self.assertEqual(r.returncode, 2, r.stderr)
        for part in ("ci.yml", "mutation", "max-parallel: 10"):
            self.assertIn(part, r.stderr)

    def test_with_the_limit_it_goes_through(self):
        r = self.push(workflow(dynamic(cap=10)))
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_from_a_folder_below_the_root_too(self):
        (self.repo / "app").mkdir()
        self.assertEqual(self.push(workflow(dynamic()), "x.yaml", self.repo / "app").returncode, 2)

    def test_a_workflow_the_branch_did_not_change_is_not_its_matter(self):
        """A stream's push is not stopped by a file that came with the main branch."""
        old = self.push(workflow(dynamic()))
        self.assertEqual(old.returncode, 2)
        for ref in ("origin/main", "origin/develop", "upstream/main"):
            with self.subTest(ref):
                self.git("update-ref", "refs/remotes/origin/main", self.first)     # a base that is behind
                self.git("update-ref", "refs/remotes/" + ref, "HEAD")
                self.assertEqual(self.push(workflow(dynamic(cap=10)), "other.yml").returncode, 0)
                self.assertEqual(self.push(workflow(dynamic(), "# %s\n" % ref)).returncode, 2)

    def test_what_the_main_branch_did_meanwhile_does_not_count(self):
        self.push(workflow())
        self.git("branch", "work")
        self.push(workflow(dynamic()))
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")
        self.git("checkout", "-q", "work")
        self.assertEqual(self.push(workflow(), "other.yml").returncode, 0)

    def test_an_old_large_matrix_the_main_branch_has_mended_since_is_not_its_matter(self):
        self.push(workflow(dynamic()))
        self.git("branch", "work")
        self.push(workflow(dynamic(cap=10)))
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")
        self.git("checkout", "-q", "work")
        self.assertEqual(self.push(workflow(), "other.yml").returncode, 0)

    def test_the_commit_counts_not_the_file_on_the_disk(self):
        self.push(workflow(dynamic()), "\u010d.yml")
        (self.repo / ".github" / "workflows" / "\u010d.yml").write_text(workflow())
        r = subprocess.run([sys.executable, str(REPO / "hooks" / "ci_machine_share.py"), str(self.repo)],
                           capture_output=True, text=True, timeout=30, env=hermetic_hook_env(self))
        self.assertEqual(r.returncode, share.REFUSED, r.stdout + r.stderr)

    def test_a_check_that_breaks_stops_nobody(self):
        with tempfile.TemporaryDirectory() as d:
            hooks = Path(d, "hooks")
            shutil.copytree(REPO / "hooks", hooks)
            (hooks / "ci_machine_share.py").write_text("raise SystemExit(1)\n")
            self.push(workflow(dynamic()))
            payload = {"tool_input": {"command": "git push"}, "cwd": str(self.repo)}
            r = subprocess.run(["bash", str(hooks / "pre-push-lint.sh")], input=json.dumps(payload), cwd=self.repo,
                               capture_output=True, text=True, timeout=60, env=hermetic_hook_env(self))
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_a_repository_without_workflows_is_not_touched(self):
        r = subprocess.run([sys.executable, str(REPO / "hooks" / "ci_machine_share.py"), str(self.repo)],
                           capture_output=True, text=True, timeout=30, env=hermetic_hook_env(self))
        self.assertEqual((r.returncode, r.stdout, r.stderr), (0, "", ""))


if __name__ == "__main__":
    unittest.main()
