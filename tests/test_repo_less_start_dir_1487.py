"""#1487: a repo_less project account (bazos) has no .git in its project dir, so
the webterm forced command fell back to $HOME and `claude` there could neither
resume nor start (trust dialog default "No, exit"). Its declared project_dir is
its start dir; git accounts keep the .git predicate (#1202)."""
import os
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import cli_session_cwd as sc  # noqa: E402


def _resolve(user, chain, home_dirs):
    chain_t, fb = sc.session_chain_for(user, chain)
    shell = sc.render_webterm_cwd_shell(chain_t, fb)
    with tempfile.TemporaryDirectory() as home:
        for d in home_dirs:
            os.makedirs(os.path.join(home, d))
        r = subprocess.run(["sh", "-c", shell + 'printf %s "$C"'], capture_output=True,
                           text=True, env={"HOME": home, "PATH": os.environ["PATH"]})
        return os.path.relpath(r.stdout, home)


class RepoLessStartDir(unittest.TestCase):
    def test_bazos_opens_in_its_project_dir(self):
        self.assertEqual(_resolve("bazos", ["devel/bazos"], ["devel/bazos"]), "devel/bazos")

    def test_git_account_without_checkout_still_gets_home(self):
        # #1202: a non-repo dir is never a git account's start dir
        self.assertEqual(_resolve("tally", ["devel/tally"], ["devel/tally"]), ".")

    def test_git_account_with_checkout(self):
        self.assertEqual(_resolve("tally", ["devel/tally"], ["devel/tally/.git"]), "devel/tally")


if __name__ == "__main__":
    unittest.main()
