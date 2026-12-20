"""#1479/#1480 — the CI ruff pin may live in a script a workflow runs.

odoo-erp pins ruff in `scripts/ci/ruff-lint.sh` (`pip install ruff==0.15.22`) and
`ci.yml` only runs `bash scripts/ci/ruff-lint.sh`. The hook read the pin from
workflow files alone, saw none, and blocked stream pushes on findings of a newer
local ruff that CI never evaluates (odoo-erp #11294, #11414).
"""
import json
import os
import shutil
import signal
import subprocess
import tempfile
from pathlib import Path
from unittest import TestCase, main

from test_pre_push_lint_version_pin import _GIT_ENV, HOOK, MODULE_HOOK_HOME, _git


def _run_hook(cwd, timeout=60):
    """The hook with a git-push payload, in its own session: a hang ends as
    rc 124 and the whole process group is killed (a `cat` of a device would
    outlive the bash it was started by)."""
    env = {**os.environ, "HOME": MODULE_HOOK_HOME, **_GIT_ENV}
    payload = json.dumps({"tool_input": {"command": "git push origin main"}})
    proc = subprocess.Popen(["bash", str(HOOK)], cwd=str(cwd), env=env, text=True,
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, start_new_session=True)
    try:
        out, err = proc.communicate(payload, timeout=timeout)
    except subprocess.TimeoutExpired:
        os.killpg(proc.pid, signal.SIGKILL)
        out, err = proc.communicate()
        return subprocess.CompletedProcess(proc.args, 124, out, err)
    return subprocess.CompletedProcess(proc.args, proc.returncode, out, err)


class _Repo(TestCase):
    WORKFLOW = "jobs:\n  lint:\n    steps:\n      - run: bash scripts/ci/ruff-lint.sh\n"
    SCRIPT = "#!/usr/bin/env bash\nset -euo pipefail\npip install ruff==99.0.0\nruff check .\n"
    SCRIPT_PATH = "scripts/ci/ruff-lint.sh"

    def setUp(self):
        tmp = Path(tempfile.mkdtemp(prefix="airuleset-pplint-1479-"))
        self.addCleanup(shutil.rmtree, tmp, True)
        _git(tmp, "init", "-q", "-b", "main", str(tmp / "repo"))
        self.repo = tmp / "repo"
        # no `select =`: the unpinned branch, with a rule outside E4,E7,E9,F switched on
        (self.repo / "pyproject.toml").write_text(
            '[project]\nname = "x"\n\n[tool.ruff.lint]\nextend-select = ["I"]\n')
        (self.repo / ".github" / "workflows").mkdir(parents=True)
        (self.repo / ".github" / "workflows" / "ci.yml").write_text(self.WORKFLOW)
        if self.SCRIPT_PATH:
            script = self.repo / self.SCRIPT_PATH
            script.parent.mkdir(parents=True, exist_ok=True)
            script.write_text(self.SCRIPT)
        (self.repo / "clean.py").write_text("X = 1\n")
        _git(self.repo, "add", "-A")
        _git(self.repo, "commit", "-q", "-m", "init")

    def push(self, name, text):
        (self.repo / name).write_text(text)
        _git(self.repo, "add", name)
        _git(self.repo, "commit", "-q", "-m", "change")
        r = _run_hook(self.repo)
        return r.returncode, r.stdout + r.stderr


UNSORTED = "import sys\nimport os\nprint(os.getcwd())\nprint(sys.version)\n"


class TestPinInAScript(_Repo):
    def test_a_finding_ci_does_not_evaluate_is_allowed(self):
        rc, out = self.push("style.py", UNSORTED)
        self.assertEqual(rc, 0, out)
        self.assertIn("CI pin 99.0.0", out)

    def test_a_core_finding_still_blocks(self):
        rc, out = self.push("bad.py", "import os\n")
        self.assertEqual(rc, 2, out)
        self.assertIn("BLOCKED", out)


class TestUvxPin(_Repo):
    SCRIPT = "#!/usr/bin/env bash\nuvx ruff@99.0.0 check .\n"

    def test_a_uvx_pin_counts(self):
        rc, out = self.push("style.py", UNSORTED)
        self.assertEqual(rc, 0, out)
        self.assertIn("CI pin 99.0.0", out)


class TestScriptNotRunByCi(_Repo):
    WORKFLOW = "jobs:\n  lint:\n    steps:\n      - run: ruff check .\n"
    SCRIPT_PATH = "scripts/old/ruff-lint.sh"

    def test_a_pin_in_a_script_no_workflow_runs_is_ignored(self):
        rc, out = self.push("style.py", UNSORTED)
        self.assertEqual(rc, 2, out)
        self.assertNotIn("99.0.0", out)


class TestScriptOutsideTheRepo(_Repo):
    WORKFLOW = "jobs:\n  lint:\n    steps:\n      - run: bash ../outside/ruff-lint.sh\n"
    SCRIPT_PATH = None

    def setUp(self):
        super().setUp()
        outside = self.repo.parent / "outside"
        outside.mkdir()
        (outside / "ruff-lint.sh").write_text(self.SCRIPT)

    def test_a_path_leaving_the_repo_is_never_read(self):
        rc, out = self.push("style.py", UNSORTED)
        self.assertEqual(rc, 2, out)
        self.assertNotIn("99.0.0", out)


LOCAL_RUFF = subprocess.run(["ruff", "--version"], capture_output=True,
                            text=True).stdout.split()[-1]


class _Layout(_Repo):
    """A repo built from FILES ({path: text}) and LINKS ({path: target})."""
    FILES = {}
    LINKS = {}
    SCRIPT_PATH = None

    def setUp(self):
        super().setUp()
        for path, text in self.FILES.items():
            (self.repo / path).parent.mkdir(parents=True, exist_ok=True)
            (self.repo / path).write_text(text)
        for path, target in self.LINKS.items():
            (self.repo / path).parent.mkdir(parents=True, exist_ok=True)
            os.symlink(target, self.repo / path)
        _git(self.repo, "add", "-A")
        _git(self.repo, "commit", "-q", "-m", "layout")


PIN_SCRIPT = "#!/usr/bin/env bash\npip install ruff==99.0.0\nruff check .\n"


class TestSubprojectSelectStillBlocks(_Layout):
    """Review 🟡: odoo-erp services/*/pyproject.toml pin `select =`; the re-check
    with E4,E7,E9,F must not override a subproject's own rule set."""
    SCRIPT_PATH = "scripts/ci/ruff-lint.sh"
    FILES = {"services/agent/pyproject.toml":
             '[project]\nname = "agent"\n\n[tool.ruff.lint]\nselect = ["E", "F", "I"]\n'}

    def test_a_finding_of_the_subproject_rule_set_blocks(self):
        rc, out = self.push("services/agent/probe.py", UNSORTED)
        self.assertEqual(rc, 2, out)
        self.assertIn("BLOCKED", out)

    def test_a_file_deeper_in_the_subproject_still_blocks(self):
        """Review 2: odoo-erp's code sits in services/agent/src/..., not next to
        the subproject's pyproject.toml, so the walk must reach every ancestor."""
        (self.repo / "services/agent/src").mkdir(parents=True, exist_ok=True)
        rc, out = self.push("services/agent/src/deep.py", UNSORTED)
        self.assertEqual(rc, 2, out)
        self.assertIn("BLOCKED", out)

    def test_a_root_file_keeps_the_concession(self):
        rc, out = self.push("style.py", UNSORTED)
        self.assertEqual(rc, 0, out)


class TestEverySelectSpellingPins(_Layout):
    """Review 2: ruff also reads `lint.select`, an inline `lint = { select }`
    table, and inherits rules through `extend = <config>`; each must pin."""
    SCRIPT_PATH = "scripts/ci/ruff-lint.sh"
    FILES = {"a/ruff.toml": 'lint.select = ["E", "F", "I"]\n',
             "b/pyproject.toml": '[tool.ruff]\nlint.select = ["E", "F", "I"]\n',
             "c/pyproject.toml": '[tool.ruff]\nlint = { select = ["E", "F", "I"] }\n',
             "base.toml": '[lint]\nselect = ["E", "F", "I"]\n',
             "d/ruff.toml": 'extend = "../base.toml"\n'}

    def check(self, folder):
        rc, out = self.push(folder + "/probe.py", UNSORTED)
        self.assertEqual(rc, 2, out)
        self.assertIn("BLOCKED", out)

    def test_dotted_key_in_ruff_toml(self):
        self.check("a")

    def test_dotted_key_under_tool_ruff(self):
        self.check("b")

    def test_inline_lint_table(self):
        self.check("c")

    def test_an_extended_config(self):
        self.check("d")


class TestCiScriptBeatsAnotherWorkflowsInlinePin(_Layout):
    """Review 2: a formatter step `uvx ruff@<local> format` in another workflow
    took precedence over the pin in the script ci.yml runs."""
    SCRIPT_PATH = "scripts/ci/ruff-lint.sh"
    FILES = {".github/workflows/docs-format.yml":
             "jobs:\n  f:\n    steps:\n      - run: uvx ruff@%s format .\n" % LOCAL_RUFF}

    def test_the_script_ci_runs_gives_the_pin(self):
        rc, out = self.push("style.py", UNSORTED)
        self.assertEqual(rc, 0, out)
        self.assertIn("CI pin 99.0.0", out)


class TestTrailingComments(_Repo):
    """A pin in a trailing comment is no pin; a `working-directory:` with a
    trailing comment still names the directory."""
    SCRIPT = "pip install ruff  # later: ruff==0.5.0\nruff check .\n"

    def test_a_pin_in_a_trailing_comment_is_ignored(self):
        rc, out = self.push("style.py", UNSORTED)
        self.assertEqual(rc, 2, out)
        self.assertNotIn("0.5.0", out)


class TestWorkingDirectoryWithComment(_Repo):
    WORKFLOW = ("jobs:\n  lint:\n    steps:\n      - working-directory: tools  # lint dir\n"
                "        run: bash lint.sh\n")
    SCRIPT_PATH = "tools/lint.sh"

    def test_the_directory_is_read_without_the_comment(self):
        rc, out = self.push("style.py", UNSORTED)
        self.assertEqual(rc, 0, out)
        self.assertIn("CI pin 99.0.0", out)


class TestFifoAsAWorkflow(_Repo):
    """A FIFO inside the repo resolves inside it; only a regular file is read."""

    def test_a_fifo_named_as_a_workflow_is_never_read(self):
        os.mkfifo(self.repo / ".github" / "workflows" / "pipe.yml")
        rc, out = self.push("style.py", UNSORTED)   # a hang reads rc 124
        self.assertEqual(rc, 0, out)


class TestCommentedScriptIgnored(_Layout):
    WORKFLOW = ("jobs:\n  lint:\n    steps:\n      # retired: bash scripts/old/ruff-lint.sh\n"
                "      - run: ruff check .\n")
    FILES = {"scripts/old/ruff-lint.sh": PIN_SCRIPT}

    def test_a_script_named_only_in_a_comment_gives_no_pin(self):
        rc, out = self.push("style.py", UNSORTED)
        self.assertEqual(rc, 2, out)
        self.assertNotIn("99.0.0", out)


class TestPinAfterAComment(_Repo):
    SCRIPT = "# bumped from ruff==0.5.0\npip install ruff==99.0.0\n"

    def test_the_comment_pin_is_skipped(self):
        rc, out = self.push("style.py", UNSORTED)
        self.assertEqual(rc, 0, out)
        self.assertIn("CI pin 99.0.0", out)
        self.assertNotIn("0.5.0", out)


class TestOtherPackageIsNoPin(_Repo):
    SCRIPT = "pip install pytest-ruff==0.4.1\nruff check .\n"

    def test_a_ruff_plugin_version_is_not_the_ruff_pin(self):
        rc, out = self.push("style.py", UNSORTED)
        self.assertEqual(rc, 2, out)
        self.assertNotIn("0.4.1", out)


class TestCiScriptWinsOverAnotherWorkflow(_Layout):
    """The script ci.yml runs pins the local version, so there is no mismatch;
    a script another workflow runs (alphabetically first) must not win."""
    SCRIPT = "pip install ruff==%s\nruff check .\n" % LOCAL_RUFF
    SCRIPT_PATH = "scripts/ci/ruff-lint.sh"
    FILES = {".github/workflows/docs.yml":
             "jobs:\n  docs:\n    steps:\n      - run: bash scripts/build-legacy-docs.sh\n",
             "scripts/build-legacy-docs.sh": "pip install ruff==0.5.0\n"}

    def test_the_pin_of_the_script_ci_runs_wins(self):
        rc, out = self.push("style.py", UNSORTED)
        self.assertEqual(rc, 2, out)
        self.assertNotIn("0.5.0", out)


class TestWorkflowSymlinkToDevice(_Layout):
    SCRIPT_PATH = "scripts/ci/ruff-lint.sh"
    LINKS = {".github/workflows/zero.yml": "/dev/zero"}

    def test_a_device_named_as_a_workflow_is_never_read(self):
        rc, out = self.push("style.py", UNSORTED)   # a hang reads rc 124
        self.assertEqual(rc, 0, out)
        self.assertIn("CI pin 99.0.0", out)


class TestScriptSymlinkOutOfTheRepo(_Layout):
    WORKFLOW = "jobs:\n  lint:\n    steps:\n      - run: bash scripts/ci/lint.sh\n"
    LINKS = {"scripts/ci/lint.sh": "../../../outside/secret.sh"}

    def setUp(self):
        outside = Path(tempfile.mkdtemp(prefix="airuleset-pplint-out-"))
        self.addCleanup(shutil.rmtree, outside, True)
        self.LINKS = {"scripts/ci/lint.sh": str(outside / "secret.sh")}
        (outside / "secret.sh").write_text(PIN_SCRIPT)
        super().setUp()

    def test_a_link_leaving_the_repo_is_never_read(self):
        rc, out = self.push("style.py", UNSORTED)
        self.assertEqual(rc, 2, out)
        self.assertNotIn("99.0.0", out)


class TestWorkspacePrefixedScript(_Repo):
    WORKFLOW = ('jobs:\n  lint:\n    steps:\n'
                '      - run: bash "$GITHUB_WORKSPACE/scripts/ci/ruff-lint.sh"\n')

    def test_a_workspace_path_is_resolved_in_the_repo(self):
        rc, out = self.push("style.py", UNSORTED)
        self.assertEqual(rc, 0, out)
        self.assertIn("CI pin 99.0.0", out)


class TestInlineUvxPin(_Repo):
    WORKFLOW = "jobs:\n  lint:\n    steps:\n      - run: uvx ruff@99.0.0 check .\n"
    SCRIPT_PATH = None

    def test_a_uvx_pin_in_the_workflow_counts(self):
        rc, out = self.push("style.py", UNSORTED)
        self.assertEqual(rc, 0, out)
        self.assertIn("CI pin 99.0.0", out)


class TestWorkingDirectoryScript(_Repo):
    WORKFLOW = ("jobs:\n  lint:\n    steps:\n      - working-directory: tools\n"
                "        run: bash lint.sh\n")
    SCRIPT_PATH = "tools/lint.sh"

    def test_a_script_under_the_working_directory_counts(self):
        rc, out = self.push("style.py", UNSORTED)
        self.assertEqual(rc, 0, out)
        self.assertIn("CI pin 99.0.0", out)


if __name__ == "__main__":
    main()
