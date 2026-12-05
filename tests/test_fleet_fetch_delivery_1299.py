"""#1299 — the fleet fetch token reaches every deployable account as
`~/.secrets/cf-fleet-fetch` (0600) through the existing push-time per-account
delivery (`cli_remote._deliver_secret_to_hosts`, the Soniox shape).

Hermetic: a fake `run` records every ssh call; the source lives in a temp dir.
"""
import inspect
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import cli_fetch as cf
import cli_remote

HOSTS = [
    {"name": "newlevel@dev1", "user": "newlevel", "host": "100.64.0.1", "identity": "~/.ssh/k"},
    {"name": "devbridge@dev1", "user": "devbridge", "host": "100.64.0.2", "identity": "~/.ssh/k"},
    {"name": "fohmixer@dev1", "user": "fohmixer", "host": "100.64.0.2", "identity": "~/.ssh/k",
     "paused": "owner said so"},
]
# review (main session): the token opens every /s/ share link that bypasses Access, so
# it goes only to the owner's own accounts: never an external developer's stream
# (david*/miva1, reduced authority), a forestshop account (Marek's realm, Stepan) or
# a non-developer work account (sn-*)
NOT_OWNERS = [
    {"name": "david3@subdev", "user": "david3", "host": "100.64.0.3", "identity": "~/.ssh/k"},
    {"name": "stepan@forestshop-dev", "user": "stepan", "host": "100.64.0.4", "identity": "~/.ssh/k"},
    {"name": "admin@forestshop-dev", "user": "admin", "host": "100.64.0.4", "identity": "~/.ssh/k"},
    {"name": "sn-david@subdev", "user": "sn-david", "host": "100.64.0.3", "identity": "~/.ssh/k"},
]
FAKE = "fake-value-xyz"
VALUE = dict(client_id="id.access", **{"client_" + "secret": FAKE})


class Run:
    def __init__(self):
        self.calls = []

    def __call__(self, argv, **kw):
        self.calls.append((argv, kw))
        return mock.Mock(returncode=0, stdout="", stderr="")


class TestDelivery(unittest.TestCase):
    def setUp(self):
        self.src = Path(tempfile.mkdtemp()) / "cf-fleet-fetch"
        self.src.write_text(json.dumps(VALUE))
        self.src.chmod(0o600)   # the real source is 0600; a loose one is refused (review r1)

    def deliver(self, **kw):
        run = Run()
        with mock.patch("platform.node", return_value="controller-test"):
            failed = cf.provision_fleet_fetch_credential(
                hosts=HOSTS, run=run, source=self.src, **kw)
        return failed, run

    def test_every_deployable_account_gets_it_via_stdin_never_argv(self):
        failed, run = self.deliver()
        self.assertEqual(failed, [])
        targets = [argv[-2] for argv, _kw in run.calls]
        self.assertEqual(targets, ["newlevel@100.64.0.1", "devbridge@100.64.0.2"])   # paused skipped
        for argv, kw in run.calls:
            self.assertNotIn(FAKE, " ".join(argv))
            self.assertEqual(json.loads(kw["input"]), VALUE)
            cmd = argv[-1]
            self.assertIn("umask 077", cmd)
            self.assertIn("~/.secrets/cf-fleet-fetch", cmd)
            self.assertIn("chmod 600", cmd)

    def test_only_the_owners_accounts_get_it(self):
        run = Run()
        with mock.patch("platform.node", return_value="controller-test"):
            cf.provision_fleet_fetch_credential(hosts=HOSTS + NOT_OWNERS, run=run, source=self.src)
        targets = [argv[-2] for argv, _kw in run.calls]
        self.assertEqual(targets, ["newlevel@100.64.0.1", "devbridge@100.64.0.2"])

    def test_missing_source_is_pending_not_a_push_failure(self):
        self.src.unlink()
        err = io.StringIO()
        with mock.patch("sys.stderr", err):
            failed, run = self.deliver()
        self.assertEqual((failed, run.calls), ([], []))
        self.assertIn("PENDING", err.getvalue())

    def test_malformed_source_is_loud_failure_and_ships_nothing(self):
        self.src.write_text(json.dumps({"client_id": "only"}))
        with mock.patch("sys.stderr", io.StringIO()):
            failed, run = self.deliver()
        self.assertEqual(run.calls, [])
        self.assertEqual({n for n, _r in failed}, {"newlevel@dev1", "devbridge@dev1"})

    def test_known_auth_failure_is_skipped(self):
        with mock.patch("sys.stderr", io.StringIO()):
            failed, run = self.deliver(skip_names={"newlevel@dev1"})
        self.assertEqual([argv[-2] for argv, _ in run.calls], ["devbridge@100.64.0.2"])
        self.assertEqual(failed, [("newlevel@dev1", "skipped-known-auth-failure")])

    def test_inert_under_a_test_run_with_real_seams(self):
        with mock.patch.dict("os.environ", {"PYTEST_CURRENT_TEST": "x"}), \
                mock.patch.object(cf, "load_fetch_credentials",
                                  side_effect=AssertionError("real token read")):
            self.assertEqual(cf.provision_fleet_fetch_credential(hosts=HOSTS), [])

    def test_push_deploy_loop_calls_it(self):
        src = inspect.getsource(cli_remote._deploy_to_all_remotes)
        self.assertIn("provision_fleet_fetch_credential(skip_names=auth_failed", src)


if __name__ == "__main__":
    unittest.main()
