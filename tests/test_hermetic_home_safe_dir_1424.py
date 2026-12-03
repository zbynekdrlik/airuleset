"""#1424: a hermetic hook HOME keeps the caller's git ``safe.directory`` trust.

CI runs as root on a workspace owned by the runner uid, and the workflow marks
it safe in root's GLOBAL gitconfig. ``hermetic_hook_env`` points HOME at a fresh
empty dir, so every git call in the hook then failed with "dubious ownership":
the airuleset checkout read as an unregistered repo and the house-stack rule
was injected (test_house_stack_triggers_1333 red on main since 30.11.2026).
"""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _hook_state_cleanup import hermetic_hook_env  # noqa: E402


def _git_safe_dirs(env):
    r = subprocess.run(["git", "config", "--get-all", "safe.directory"],
                       env=env, capture_output=True, text=True, timeout=20)
    return r.stdout.split()


class SafeDirectoryForwarded(unittest.TestCase):
    def test_global_safe_directory_survives_the_hermetic_home(self):
        with tempfile.TemporaryDirectory() as caller:
            Path(caller, ".gitconfig").write_text(
                "[safe]\n\tdirectory = /w/one\n\tdirectory = /w/two\n")
            with mock.patch.dict(os.environ, {"HOME": caller}):
                env = hermetic_hook_env(self)
            self.assertNotEqual(env["HOME"], caller)
            self.assertEqual(_git_safe_dirs(env), ["/w/one", "/w/two"])

    def test_no_global_entries_adds_nothing(self):
        with tempfile.TemporaryDirectory() as caller:
            with mock.patch.dict(os.environ, {"HOME": caller}):
                os.environ.pop("GIT_CONFIG_COUNT", None)   # restored by patch.dict
                env = hermetic_hook_env(self)
            self.assertEqual(_git_safe_dirs(env), [])
            self.assertNotIn("GIT_CONFIG_COUNT", env)


if __name__ == "__main__":
    unittest.main()
