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


def _s(*cwds, realhome=None):
    s = {"tmux": {"panecwd": ["%d %s" % (i, c) for i, c in enumerate(cwds)]}}
    if realhome:
        s["env"] = {"realhome": [realhome]}
    return s


class TestCwdRules(unittest.TestCase):
    """Review round 1 (#1348): the pure rule, without the fake world."""

    def probs(self, s, home="/home/a", project_dir="devel/a"):
        import cli_account_verify as v
        return v._cwd_problems(s, home, project_dir, "R")

    def test_a_deleted_subdir_fails(self):
        self.assertTrue(self.probs(_s("/home/a/devel/a/src (deleted)")))

    def test_a_symlinked_home_matches_its_resolved_path(self):
        self.assertEqual(self.probs(_s("/data/a/devel/a", realhome="/data/a")), [])

    def test_an_unreadable_cwd_is_not_a_wrong_cwd(self):
        self.assertEqual(self.probs(_s("")), [])

    def test_a_non_normal_project_dir_still_matches(self):
        self.assertEqual(self.probs(_s("/home/a/devel/a"), project_dir="./devel/a/"), [])


class TestRepoLessProjectDir(unittest.TestCase):
    """tmux `new-session -c <missing dir>` falls back to the home, so a
    repo-less account (sn-patrik, sn-david) got its pane in ~ (#1348)."""

    def test_the_render_creates_the_project_dir(self):
        import cli_account_bootstrap as b
        spec = dict(b.account_spec("sn-patrik"))
        self.assertFalse(spec.get("repo"))
        out = b._render_project_step(spec)
        self.assertIn('mkdir -p "$HOME/devel/sn-patrik"', out)
        self.assertLess(out.index("mkdir -p"), out.index("tmux new-session"))


if __name__ == "__main__":
    unittest.main()
