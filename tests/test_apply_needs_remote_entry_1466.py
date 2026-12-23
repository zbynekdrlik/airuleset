"""#1466: `account-bootstrap --apply` must not create an account that is declared
but has no `cli_fleet.REMOTE_HOSTS` entry yet (camera-box on dev1, 9.12.2026: a
#1447 rollout loop created the unix user of a project that was never migrated)."""
import io
import os
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import cli_account_bootstrap as bootstrap  # noqa: E402
import cli_account_root_apply as apply  # noqa: E402
import cli_fleet  # noqa: E402


class _Run:
    def __init__(self):
        self.calls = []

    def __call__(self, argv, **kw):
        self.calls.append(argv)
        return mock.Mock(returncode=0)


def _quiet(fn, *a, **kw):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        rc = fn(*a, **kw)
    return rc, err.getvalue()


WITHOUT = [h for h in cli_fleet.REMOTE_HOSTS if h.get("user") != "nlvpn"]


class TestNeedsRemoteEntry(unittest.TestCase):
    def test_declared_without_entry_refuses_without_ssh(self):
        run = _Run()
        with mock.patch.object(cli_fleet, "REMOTE_HOSTS", WITHOUT):
            self.assertIsNone(bootstrap.account_remote("nlvpn"))
            rc, err = _quiet(apply.apply_bootstrap, "nlvpn", run=run)
        self.assertEqual(rc, 2)
        self.assertEqual(run.calls, [])
        self.assertIn("REMOTE_HOSTS", err)
        self.assertIn("pending", err)

    def test_a_pending_entry_is_enough(self):
        entry = {"name": "nlvpn@dev1", "user": "nlvpn", "host": "100.104.8.125", "pending": True}
        run = _Run()
        with mock.patch.object(cli_fleet, "REMOTE_HOSTS", WITHOUT + [entry]):
            rc, err = _quiet(apply.apply_bootstrap, "nlvpn", run=run)
        self.assertNotIn("REMOTE_HOSTS", err)
        self.assertEqual(len(run.calls), 1)

    def test_a_live_account_still_applies(self):
        run = _Run()
        rc, _ = _quiet(apply.apply_bootstrap, "bazos", run=run)
        self.assertEqual(rc, 0)
        self.assertEqual(len(run.calls), 1)


if __name__ == "__main__":
    unittest.main()
