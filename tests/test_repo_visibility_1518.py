"""#1518 (owner 22.12.2026): a new repository is public or private because the
owner said so, never by a default, and a private project never asks for
GitHub's paid machines."""
import json
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import cli_onboard as ob  # noqa: E402
import cli_onboard_visibility as vis  # noqa: E402
from test_onboard_account_1425 import ACCT_HOST, Fake, _repo  # noqa: E402

ACCOUNT = {"host": ACCT_HOST, "account": "mikrotik-nlm"}
HOST_LOGIN = {"host": "dev2"}


def _created(run):
    return [c for c in (" ".join(c) for c in run.calls) if "repo create" in c]


class NewRepository(unittest.TestCase):
    def test_without_a_choice_nothing_is_created_and_the_step_says_to_ask(self):
        for where in (ACCOUNT, HOST_LOGIN):
            for choice in (None, "", "internal"):
                run = Fake()
                st = ob.step_remote("/home/x/devel/x", "x", run=run, visibility=choice, **where)
                self.assertEqual((_created(run), st["status"]), ([], "skipped"), (where, choice))
                self.assertIn("ask the owner", st["detail"])
                self.assertIn("--visibility public|private", st["detail"])

    def test_the_choice_reaches_github(self):
        for where in (ACCOUNT, HOST_LOGIN):
            for choice, other in (("public", "--private"), ("private", "--public")):
                run = Fake()
                ob.step_remote("/home/x/devel/x", "x", run=run, visibility=choice, **where)
                (cmd,) = _created(run)
                self.assertIn("--" + choice, cmd)
                self.assertNotIn(other, cmd)

    def test_an_existing_repository_of_the_other_kind_is_never_used(self):
        for answer in ((0, '{"visibility": "PUBLIC"}'), (1, "")):
            def gh(argv, answer=answer):
                rc, out = answer if "view" in argv else (1, "")
                return subprocess.CompletedProcess(argv, rc, out, "Name already exists on this account")
            run = Fake(gh)
            st = ob.step_remote("/home/x/devel/x", "x", run=run, visibility="private", **ACCOUNT)
            self.assertEqual(st["status"], "skipped", st)
            self.assertIn("ask the owner", st["detail"])
            self.assertFalse([s for s in run.ssh_text() if "remote add" in s])

    def test_the_refusal_names_the_declared_repository(self):
        st = ob.step_remote("/home/x/devel/mikrotik", "mikrotik", run=Fake(), **ACCOUNT)
        self.assertIn("zbynekdrlik/mikrotik-nlm not created", st["detail"])

    def test_an_existing_remote_needs_no_choice(self):
        with TemporaryDirectory() as d:
            _repo(d)
            subprocess.run(["git", "-C", d, "remote", "add", "origin",
                            "https://github.com/zbynekdrlik/x.git"], check=True)
            self.assertEqual(ob.step_remote(d, "x", run=Fake())["status"], "satisfied")

    def test_the_command_takes_only_the_two_words(self):
        cmd = [sys.executable, str(Path(ob.__file__).with_name("airuleset.py")),
               "onboard-project", "/nonexistent-1518", "--visibility", "internal"]
        r = subprocess.run(cmd, capture_output=True, text=True)
        self.assertEqual(r.returncode, 2)
        self.assertIn("'public', 'private'", r.stderr.replace("public, private", "'public', 'private'"))


class OutsideRuns(unittest.TestCase):
    URL = "https://github.com/zbynekdrlik/x.git"

    def test_a_new_public_repository_asks_for_each_outside_run(self):
        for where in (ACCOUNT, HOST_LOGIN):
            for choice, want in (("public", 1), ("private", 0)):
                run = Fake()
                ob.step_remote("/home/x/devel/x", "x", run=run, visibility=choice, **where)
                sets = [c for c in run.calls if "approval_policy=all_external_contributors" in c]
                self.assertEqual(len(sets), want, (where, choice))

    def test_a_refused_setting_is_said(self):
        def gh(argv):
            return subprocess.CompletedProcess(argv, int("PUT" in argv), "", "HTTP 403")
        st = ob.step_remote("/home/x/devel/x", "x", run=Fake(gh), visibility="public", **ACCOUNT)
        self.assertIn("NOT SET", st["detail"])

    def _drift(self, answer, workflow="    runs-on: [self-hosted, dev1-x]\n"):
        run = Fake(lambda argv: subprocess.CompletedProcess(argv, *answer, ""))
        with TemporaryDirectory() as d:
            w = Path(d) / ".github" / "workflows"
            w.mkdir(parents=True)
            (w / "ci.yml").write_text(workflow)
            return vis.approval_drift(d, self.URL, run=run)

    def test_the_audit(self):
        self.assertIsNone(self._drift((0, '{"approval_policy": "all_external_contributors"}')))
        self.assertIsNone(self._drift((1, '{"errors": "Fork PR approval is not allowed for private repos"}')))
        self.assertIsNone(self._drift((1, "unused"), "    runs-on: ubuntu-latest\n"))
        for answer in ((0, '{"approval_policy": "first_time_contributors"}'), (1, "{}")):
            self.assertEqual(self._drift(answer)["kind"], "outside-runs-unapproved")


class PaidMachines(unittest.TestCase):
    URL = "https://github.com/zbynekdrlik/x.git"

    def _drift(self, workflow, visibility="PRIVATE", rc=0):
        def gh(argv):
            return subprocess.CompletedProcess(argv, rc, json.dumps({"visibility": visibility}), "no")
        run = Fake(gh)
        with TemporaryDirectory() as d:
            w = Path(d) / ".github" / "workflows"
            w.mkdir(parents=True)
            (w / "ci.yml").write_text(workflow)
            return vis.audit_drift(d, self.URL, run=run), run

    def test_a_private_project_on_githubs_machines_is_reported(self):
        for line in ("    runs-on: ubuntu-latest", "    runs-on: [windows-2022]",
                     "        os: [ubuntu-latest, macos-15]", "    runs-on: 'macos-latest'",
                     "      - ubuntu-latest", '      - "windows-2022"  # x', "    runs-on: ubuntu-slim"):
            drift, _run = self._drift("jobs:\n  a:\n%s\n" % line)
            self.assertEqual(drift["kind"], "private-on-paid-runner", line)
            self.assertIn("ci.yml:3", drift["detail"])

    def test_own_runners_and_comments_are_fine_and_cost_no_question(self):
        drift, run = self._drift("jobs:\n  a:\n    runs-on: [self-hosted, dev2-ci]  # never ubuntu-latest\n"
                                 "    # runs-on: ubuntu-latest\n    runs-on: [self-hosted, ubuntu-22.04]\n"
                                 "    key: ubuntu-latest-cargo\n")
        self.assertIsNone(drift)
        self.assertEqual([c for c in run.calls if c[0] == "gh"], [])

    def test_a_public_project_may_use_them(self):
        self.assertIsNone(self._drift("    runs-on: ubuntu-latest\n", "PUBLIC")[0])

    def test_an_unreadable_visibility_is_said(self):
        self.assertEqual(self._drift("    runs-on: ubuntu-latest\n", rc=1)[0]["kind"],
                         "unverified-visibility")

    def test_no_workflows(self):
        with TemporaryDirectory() as d:
            self.assertIsNone(vis.audit_drift(d, self.URL, run=Fake()))


if __name__ == "__main__":
    unittest.main()
