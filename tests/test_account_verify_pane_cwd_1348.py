"""#1348 — `accounts verify` passed while the pz-server pane ran in ``~``.

The tmux session existed before ``project_dir`` was declared, so the pane
stayed in the home; the launcher's ``claude -c`` continues the conversation of
its cwd, found none there and started fresh (owner 4.12.2026). The ``tmux``
check now fails a pane (or its running child) outside the project dir.
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from test_accounts_verify_1201 import _Base   # noqa: E402


class TestPaneCwd(_Base):

    def test_a_pane_in_the_project_dir_passes(self):
        self.assertEqual(self.verify(), 0, self.out + self.err)
        self.assertIn(" OK — ", self.line("tmux"))

    def test_a_pane_in_the_home_fails(self):
        self.w.pane_cwd = self.w.home
        self.assertEqual(self.verify(), 1, self.out)
        self.assertIn(" FAIL — ", self.line("tmux"))
        self.assertIn("outside the project dir", self.line("tmux"))
        self.assertIn("respawn-pane", self.line("tmux"))

    def test_a_subdir_of_the_project_passes(self):
        sub = self.w.project / "src"
        sub.mkdir()
        self.w.pane_cwd = sub
        self.assertEqual(self.verify(), 0, self.out + self.err)

    def test_a_sibling_with_the_same_prefix_fails(self):
        sib = self.w.home / "devel" / "fohmixer-old"
        sib.mkdir(parents=True)
        self.w.pane_cwd = sib
        self.assertEqual(self.verify(), 1, self.out)
        self.assertIn("outside the project dir", self.line("tmux"))


if __name__ == "__main__":
    unittest.main()
