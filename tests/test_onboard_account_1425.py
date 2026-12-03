"""#1425: onboard-project on a project ACCOUNT (`--host mikrotik-nlm@dev1`).

Live run 3.12.2026: `gh repo create` ran over ssh as the account (no gh login
there, and an App bot cannot create an owner repo), the CI gap ticket was
reported `filed` although `gh issue create` failed, the onboarding commits
failed for lack of a git identity, and the registry row got
`host: mikrotik-nlm@dev1` instead of the box `dev1`.
"""
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import cli_onboard as ob  # noqa: E402

ACCT_HOST = "mikrotik-nlm@dev1"


class Fake:
    """gh answers per handler; ssh is recorded and answers rc 0."""

    def __init__(self, gh=None):
        self.calls = []
        self._gh = gh

    def __call__(self, argv, **kw):
        self.calls.append(list(argv))
        if argv[0] == "gh":
            return self._gh(argv) if self._gh else subprocess.CompletedProcess(argv, 0, "", "")
        if argv[0] == "ssh":
            return subprocess.CompletedProcess(argv, 0, "", "")
        return subprocess.run(argv, **kw)

    def ssh_text(self):
        return [" ".join(c) for c in self.calls if c[0] == "ssh"]


def _repo(path, identity=True):
    subprocess.run(["git", "-C", str(path), "init", "-q", "-b", "main"], check=True)
    if identity:
        subprocess.run(["git", "-C", str(path), "config", "user.email", "t@t.t"], check=True)
        subprocess.run(["git", "-C", str(path), "config", "user.name", "t"], check=True)


class FoundationTicketResult(unittest.TestCase):
    def test_a_failed_issue_create_is_not_reported_filed(self):
        def gh(argv):
            if "list" in argv:
                return subprocess.CompletedProcess(argv, 0, "[]", "")
            return subprocess.CompletedProcess(argv, 1, "", "could not resolve repository")
        with TemporaryDirectory() as d:
            _repo(d)
            st = ob.step_foundation_tickets(d, "nope", run=Fake(gh))
        self.assertNotEqual(st["status"], "applied", st)
        self.assertIn("could not resolve repository", st["detail"])


class AccountRemote(unittest.TestCase):
    def test_repo_is_created_here_and_origin_set_on_the_account(self):
        run = Fake()
        st = ob.step_remote("/home/mikrotik-nlm/devel/mikrotik", "mikrotik-nlm",
                            host=ACCT_HOST, run=run, account="mikrotik-nlm")
        gh = [c for c in run.calls if c[0] == "gh"]
        self.assertTrue(any(c[1:5] == ["repo", "create", "zbynekdrlik/mikrotik-nlm", "--private"]
                            for c in gh), gh)
        self.assertFalse(any("--source" in c for c in gh), "never pushes from this box")
        ssh = run.ssh_text()
        self.assertFalse(any(" gh " in s or s.endswith(" gh") for s in ssh), ssh)
        self.assertTrue(any("remote add origin https://github.com/zbynekdrlik/mikrotik-nlm.git" in s
                            for s in ssh), ssh)
        self.assertIn(st["status"], ("applied", "applied-unpushed"), st)

    def test_a_host_login_remote_keeps_the_old_path(self):
        run = Fake()
        ob.step_remote("/home/newlevel/devel/x", "x", host="dev2", run=run)
        self.assertTrue(any("gh repo create" in s for s in run.ssh_text()))


class AccountRegistryHost(unittest.TestCase):
    def test_the_row_records_the_box_not_the_ssh_target(self):
        with TemporaryDirectory() as d:
            _repo(d)
            e = ob.build_registry_entry(d, d, ACCT_HOST, "mikrotik-nlm", [], None,
                                        run=Fake(), account="mikrotik-nlm")
        self.assertEqual(e["host"], "dev1")
        self.assertEqual(e["account"], "mikrotik-nlm")


class CommitIdentity(unittest.TestCase):
    def test_onboarding_commits_without_a_repo_identity(self):
        with TemporaryDirectory() as d, TemporaryDirectory() as home:
            _repo(d, identity=False)
            env_home = {"HOME": home, "GIT_CONFIG_GLOBAL": "/dev/null",
                        "GIT_CONFIG_NOSYSTEM": "1"}
            import os
            from unittest import mock
            with mock.patch.dict(os.environ, env_home):
                os.environ.pop("GIT_AUTHOR_EMAIL", None)
                os.environ.pop("EMAIL", None)
                st = ob.step_claude_md(d, "x", run=Fake())
                log = subprocess.run(["git", "-C", d, "log", "-1", "--format=%ae"],
                                     capture_output=True, text=True)
        self.assertEqual(st["status"], "applied", st)
        self.assertTrue(log.stdout.strip().endswith("@users.noreply.github.com"), log.stdout)


if __name__ == "__main__":
    unittest.main()
