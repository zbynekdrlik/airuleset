"""#1479/#1480 — the CI ruff pin may live in a script a workflow runs.

odoo-erp pins ruff in `scripts/ci/ruff-lint.sh` (`pip install ruff==0.15.22`) and
`ci.yml` only runs `bash scripts/ci/ruff-lint.sh`. The hook read the pin from
workflow files alone, saw none, and blocked stream pushes on findings of a newer
local ruff that CI never evaluates (odoo-erp #11294, #11414).
"""
import shutil
import tempfile
from pathlib import Path
from unittest import TestCase, main

from test_pre_push_lint_version_pin import _git, _run_hook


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


if __name__ == "__main__":
    main()
