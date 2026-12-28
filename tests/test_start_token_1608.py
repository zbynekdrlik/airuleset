"""#1608: the CI of one project may start a workflow of another one, and nothing else
there. The controller mints the token every half hour and keeps it as a secret of the
caller's repository, so nobody makes a personal token for it.

An ENVIRONMENT secret, not a repository one: GitHub reads a repository secret when the
run is queued, and restreamer's gate job starts over two hours later, when an hour-long
token is dead. An environment's secrets are read when the job starts, and only `main` gets
into it."""
import json
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import cli_account_bootstrap as bootstrap  # noqa: E402
import cli_account_policy as policy  # noqa: E402
import cli_project_gh_token as tok  # noqa: E402
import cli_project_gh_token_retry as retry  # noqa: E402
import cli_project_start_token as start  # noqa: E402

RIG = "zbynekdrlik/dcontroller"
TOKEN = "ghs_" + "x" * 36
MINTED = {"token": TOKEN, "expires_at": "2030-01-01T01:00:00Z"}


class TestMint(unittest.TestCase):

    def _mint(self, targets, *, mint=None, rc=0, stderr=b"", environment=True, refuse=None):
        self.minted, self.ran = [], []

        def fake_mint(installation, repo, jwt, *, permissions=None, extra=(), urlopen=None):
            self.minted.append((installation, repo, permissions, tuple(extra)))
            if mint and repo in mint:
                raise mint[repo]
            return MINTED

        def run(argv, **kw):
            self.ran.append((argv, kw.get("input")))
            if argv[:2] == ["gh", "api"]:
                missing = len(argv) == 3 and environment is False
                have = [{"name": n, "type": k} for n, k in ((("main", "branch"),) if environment is True else environment or ())]
                refused = refuse is not None and refuse in argv
                return SimpleNamespace(returncode=int(missing or refused), stdout=json.dumps({"branch_policies": have}).encode(),
                                       stderr=b"gh: Not Found (HTTP 404)" if missing else b"gh: HTTP 403" if refused else b"")
            return SimpleNamespace(returncode=rc, stdout=b"", stderr=stderr)
        out, err = StringIO(), StringIO()
        with mock.patch.object(tok, "mint_token", fake_mint), redirect_stdout(out), redirect_stderr(err):
            got = start.mint_start_tokens("restreamer", "zbynekdrlik/restreamer", 7, "jwt", 0, targets=targets, run=run)
        self.out, self.err = out.getvalue(), err.getvalue()
        self.assertNotIn(TOKEN, self.out + self.err + repr(got) + repr([a for a, _i in self.ran]))
        return got

    def test_a_token_that_only_starts_runs_becomes_a_secret_of_the_caller(self):
        rc, records = self._mint([RIG])
        self.assertEqual(rc, 0)
        self.assertEqual(self.minted, [(7, RIG, {"actions": "write", "metadata": "read"}, ())])
        self.assertEqual(self.ran, [(["gh", "api", "repos/zbynekdrlik/restreamer/environments/start-runs/deployment-branch-policies"], None),
                                    (["gh", "secret", "set", "START_DCONTROLLER_TOKEN", "-R", "zbynekdrlik/restreamer", "--env", "start-runs"], TOKEN.encode())])
        self.assertEqual(records, {RIG: {"ok": True, "name": "START_DCONTROLLER_TOKEN", "expires_at": MINTED["expires_at"], "minted_at": tok._iso(0)}})
        self.assertIn("restreamer: START_DCONTROLLER_TOKEN set", self.out)

    def test_a_missing_environment_is_made_first_and_only_main_gets_in(self):
        self.assertEqual(self._mint([RIG], environment=False)[0], 0)
        base = "repos/zbynekdrlik/restreamer/environments/start-runs"
        asked = [(argv[2:], json.loads(body) if body else None) for argv, body in self.ran if argv[:2] == ["gh", "api"]]
        self.assertEqual(asked, [
            ([base + "/deployment-branch-policies"], None),
            (["-X", "PUT", base, "--input", "-"], {"deployment_branch_policy": {"protected_branches": False, "custom_branch_policies": True}}),
            (["-X", "POST", base + "/deployment-branch-policies", "--input", "-"], {"name": "main", "type": "branch"})])
        self.assertEqual(self.ran[-1][0][:3], ["gh", "secret", "set"])         # the secret last: never in an open environment

    def test_a_half_made_environment_is_finished(self):
        self.assertEqual(self._mint([RIG], environment=())[0], 0)
        self.assertEqual([json.loads(body)["name"] for argv, body in self.ran if "POST" in argv], ["main"])

    def test_another_door_keeps_the_secret_out(self):
        for doors in ((("main", "branch"), ("*", "branch")), (("main", "tag"),), (("v*", "tag"), ("main", "branch"))):
            with self.subTest(doors=doors):
                rc, _records = self._mint([RIG], environment=doors)
                self.assertEqual(rc, 1)
                self.assertIn("also lets in", self.err)
                self.assertEqual([argv for argv, _b in self.ran if argv[1] == "secret" or "-X" in argv], [])

    def test_a_refused_change_of_the_environment_keeps_the_secret_out(self):
        for verb in ("PUT", "POST"):
            with self.subTest(verb=verb):
                self.assertEqual(self._mint([RIG], environment=False, refuse=verb)[0], 1)
                self.assertIn("environments/start-runs", self.err)
                self.assertEqual([argv for argv, _b in self.ran if argv[1] == "secret"], [])

    def test_an_unreadable_environment_sets_no_secret(self):
        def run(argv, **kw):
            self.assertEqual(argv[:2], ["gh", "api"])
            return SimpleNamespace(returncode=1, stdout=b"", stderr=b"gh: HTTP 502")
        with mock.patch.object(tok, "mint_token", return_value=MINTED), redirect_stderr(StringIO()) as err:
            rc, _records = start.mint_start_tokens("restreamer", "zbynekdrlik/restreamer", 7, "jwt", 0, targets=[RIG], run=run)
        self.assertEqual(rc, 1)
        self.assertIn("HTTP 502", err.getvalue())

    def test_nothing_is_asked_without_the_row(self):
        self.assertEqual(self._mint([]), (0, {}))
        self.assertEqual((self.minted, self.ran), ([], []))

    def test_one_failure_is_loud_and_does_not_stop_the_other(self):
        for broken in (tok.MintError("HTTP 422"), RuntimeError("secret text " + TOKEN)):
            with self.subTest(broken=type(broken).__name__):
                rc, records = self._mint(["zbynekdrlik/a.b", RIG], mint={"zbynekdrlik/a.b": broken})
                self.assertEqual(rc, 1)
                self.assertEqual({t: r["ok"] for t, r in records.items()}, {"zbynekdrlik/a.b": False, RIG: True})
                self.assertIn("restreamer: FAILED START_A_B_TOKEN", self.err)

    def test_a_refused_secret_is_a_failure_without_the_value(self):
        rc, records = self._mint([RIG], rc=1, stderr=b"HTTP 403 " + TOKEN.encode())
        self.assertEqual((rc, records[RIG]["ok"]), (1, False))
        self.assertIn("HTTP 403", self.err)

    def test_every_name_is_one_github_takes(self):
        for repo, name in ((RIG, "START_DCONTROLLER_TOKEN"), ("zbynekdrlik/camera-box", "START_CAMERA_BOX_TOKEN")):
            self.assertEqual(start.secret_name(repo), name)
            self.assertTrue(policy.is_secret_name(name))


class TestAFailureIsSeen(unittest.TestCase):

    OK = {"ok": True, "expires_at": "2030-01-01T01:00:00Z", "starts": {RIG: {"ok": True, "expires_at": "2030-01-01T01:00:00Z"}}}

    def test_a_failed_or_old_start_token_is_minted_again_within_five_minutes(self):
        import calendar
        now = calendar.timegm((2030, 1, 1, 0, 5, 0))
        self.assertFalse(retry.is_due(self.OK, now))
        self.assertTrue(retry.is_due(dict(self.OK, starts={RIG: {"ok": False}}), now))
        self.assertTrue(retry.is_due(dict(self.OK, starts={RIG: {"ok": True, "expires_at": "2030-01-01T00:10:00Z"}}), now))

    def test_the_status_names_it(self):
        with mock.patch.object(tok, "read_state", return_value=self.OK):
            self.assertEqual(start.status_line("restreamer"), "starts runs in: 1 OK")
            self.assertEqual(start.status_line("restreamer", now=1_900_000_000), "starts runs in: 0 OK; FAILED: zbynekdrlik/dcontroller (expired)")
        with mock.patch.object(tok, "read_state", return_value={"starts": {RIG: {"ok": False, "error": "HTTP 403"}}}):
            self.assertEqual(start.status_line("restreamer"), "starts runs in: 0 OK; FAILED: zbynekdrlik/dcontroller (HTTP 403)")
        with mock.patch.object(tok, "read_state", return_value={"ok": True}):
            self.assertEqual(start.status_line("restreamer"), "")

    def test_a_failed_mint_of_the_account_keeps_the_record(self):
        with mock.patch.object(tok, "read_state", return_value=self.OK), mock.patch.object(tok, "_write_state") as state, redirect_stderr(StringIO()):
            tok._fail("restreamer", "zbynekdrlik/restreamer", "down", 0, False, None)
        self.assertEqual(state.call_args.args[1]["starts"], self.OK["starts"])


class TestAccount(unittest.TestCase):

    def test_the_mint_of_an_account_hands_its_row_over(self):
        seen = {}

        def starts(account, repo, installation, jwt, now, *, targets=(), urlopen=None, run=None):
            seen.update(account=account, repo=repo, targets=list(targets), run=run)
            return 1, {RIG: {"ok": False}}
        spec = dict(bootstrap.SERVICE_ACCOUNTS["restreamer"], starts_runs_in=[RIG])
        with mock.patch.object(bootstrap, "account_spec", return_value=spec), \
                mock.patch.object(tok, "build_jwt", return_value="jwt"), mock.patch.object(tok, "find_installation", return_value=7), \
                mock.patch.object(tok, "mint_token", return_value=MINTED), mock.patch.object(tok, "deliver"), \
                mock.patch.object(tok, "mint_issues_token", return_value=(0, {})), mock.patch.object(tok, "mint_peer_tokens", return_value=(0, {})), \
                mock.patch.object(tok, "mint_start_tokens", starts), mock.patch.object(tok, "_write_state") as state, redirect_stdout(StringIO()):
            self.assertEqual(tok.mint_account("restreamer", run="run"), 1)       # loud, and the account's own token is live
        self.assertEqual(seen, {"account": "restreamer", "repo": "zbynekdrlik/restreamer", "targets": [RIG], "run": "run"})
        self.assertEqual(state.call_args.args[1]["starts"], {RIG: {"ok": False}})

    def test_who_may_start_what(self):
        rows = {a: s["starts_runs_in"] for a, s in bootstrap.SERVICE_ACCOUNTS.items() if s.get("starts_runs_in")}
        self.assertEqual(rows, {"mediabox": [RIG], "restreamer": [RIG]})
        for a in rows:
            self.assertEqual(bootstrap.validate_account(a, bootstrap.SERVICE_ACCOUNTS[a]), [])

    def test_a_wrong_row_is_refused(self):
        spec = dict(bootstrap.SERVICE_ACCOUNTS["restreamer"])
        for bad in ("zbynekdrlik/dcontroller", ["other/rig"], ["zbynekdrlik/Rig"], ["zbynekdrlik/airuleset"],
                    ["zbynekdrlik/restreamer"], [RIG, RIG], [None], ["zbynekdrlik/a-b", "zbynekdrlik/a.b"]):
            with self.subTest(bad=bad):
                errors = bootstrap.validate_account("restreamer", dict(spec, starts_runs_in=bad))
                self.assertIn("starts_runs_in", "; ".join(errors))
        self.assertTrue(policy.validate_starts_runs({"repo": "zbynekdrlik/a", "starts_runs_in": [RIG]}))      # no App, no token


if __name__ == "__main__":
    unittest.main()
