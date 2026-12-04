"""#1432 review: a `toolchain: False` project account is not told to re-run the bootstrap.

Step 12 never installs Playwright for such an account, so the #1201 refusal
("re-run the root account bootstrap") pointed at a step that is skipped. It now
says the account declares no shared toolchain, and still installs nothing.
"""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import cli_playwright_mcp as pw  # noqa: E402
import cli_project_toolchain as toolchain  # noqa: E402


class TestToolchainOff(unittest.TestCase):

    def _ensure(self, toolchain_off):
        cache = Path(tempfile.mkdtemp(prefix="tc-pw-1432-")) / ".cache" / "ms-playwright"
        self.addCleanup(subprocess.run, ["rm", "-rf", str(cache.parent.parent)])
        calls = []
        with mock.patch("subprocess.run", side_effect=lambda *a, **k: calls.append(a)
                        or subprocess.CompletedProcess(a, 1, "", "")), \
                mock.patch.object(pw.shutil, "which", return_value="/usr/bin/npx"), \
                mock.patch("sys.stderr") as err:
            pw.ensure_playwright_browsers(cache_dir=cache, project_account=True,
                                          toolchain_off=toolchain_off,
                                          sleep=lambda s: None, sudo_ok=lambda: False,
                                          probe_rc=lambda p: None)
        return calls, "".join(c.args[0] for c in err.write.call_args_list)

    def test_an_opted_out_account_installs_nothing_and_names_the_declaration(self):
        calls, err = self._ensure(True)
        self.assertEqual(calls, [])
        self.assertIn("toolchain: False", err)
        self.assertNotIn("re-run the root account bootstrap", err)

    def test_a_normal_project_account_keeps_the_bootstrap_hint(self):
        calls, err = self._ensure(False)
        self.assertEqual(calls, [])
        self.assertIn("re-run the root account bootstrap", err)

    def test_the_default_reads_the_declaration(self):
        with mock.patch.object(toolchain, "_current_user", return_value="sn-patrik"):
            self.assertTrue(toolchain.runs_without_toolchain())
        with mock.patch.object(toolchain, "_current_user", return_value="fohmixer"):
            self.assertFalse(toolchain.runs_without_toolchain())
        with mock.patch.object(toolchain, "_current_user", return_value="newlevel"):
            self.assertFalse(toolchain.runs_without_toolchain())


if __name__ == "__main__":
    unittest.main()
