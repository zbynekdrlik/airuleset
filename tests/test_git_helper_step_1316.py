"""#1316: bootstrap step 11b must survive an account whose ~/.gitconfig
already carries several github.com credential helpers.

`gh auth setup-git` writes TWO values for the key (an empty reset line, then
`!gh auth git-credential`). A plain `git config --global <key> <value>` then
fails with "cannot overwrite multiple values with a single value" (rc 5), and
under the bootstrap's `set -euo pipefail` that aborts the root render. claudy
(controller) has exactly that gitconfig, so its first github_app render would
stop at step 11b. The step now leaves ONE value: the gh-app-shim helper."""
import shlex
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import cli_project_gh_token as pgt  # noqa: E402

KEY = "credential.https://github.com.helper"
GH_SETUP_GIT = (
    '[credential "https://github.com"]\n'
    "\thelper = \n"
    "\thelper = !/usr/bin/gh auth git-credential\n"
)


def _step_11b():
    step = pgt.render_bootstrap_step({"github_app": True})
    line = step.split("# 11b.", 1)[1].splitlines()[1]
    return shlex.split(line.split(' -c ', 1)[1])[0]


class TestHelperStep(unittest.TestCase):

    def _run(self, gitconfig):
        with tempfile.TemporaryDirectory() as home:
            if gitconfig is not None:
                Path(home, ".gitconfig").write_text(gitconfig)
            env = {"HOME": home, "PATH": "/usr/bin:/bin",
                   "GIT_CONFIG_NOSYSTEM": "1"}
            r = subprocess.run(["bash", "-euo", "pipefail", "-c", _step_11b()],
                               capture_output=True, text=True, env=env)
            got = subprocess.run(["git", "config", "--global", "--get-all", KEY],
                                 capture_output=True, text=True, env=env)
            return r, got.stdout.splitlines()

    def test_two_existing_helpers_leave_one_shim_helper(self):
        r, values = self._run(GH_SETUP_GIT)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(len(values), 1, values)
        self.assertTrue(values[0].endswith("/.local/bin/gh-app-shim auth git-credential"), values)

    def test_a_fresh_home_gets_the_shim_helper(self):
        r, values = self._run(None)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(len(values), 1, values)
        self.assertIn("gh-app-shim auth git-credential", values[0])

    def test_a_rerun_is_idempotent(self):
        with tempfile.TemporaryDirectory() as home:
            env = {"HOME": home, "PATH": "/usr/bin:/bin", "GIT_CONFIG_NOSYSTEM": "1"}
            for _ in range(2):
                r = subprocess.run(["bash", "-euo", "pipefail", "-c", _step_11b()],
                                   capture_output=True, text=True, env=env)
                self.assertEqual(r.returncode, 0, r.stderr)
            got = subprocess.run(["git", "config", "--global", "--get-all", KEY],
                                 capture_output=True, text=True, env=env)
            self.assertEqual(len(got.stdout.splitlines()), 1, got.stdout)


if __name__ == "__main__":
    unittest.main()
