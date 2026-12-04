"""#1348 / #1432: `account-bootstrap --apply <acct>` runs the root bootstrap on its host.

On dev1/dev2 the supervisor pipes `--render` into `sudo bash` as `newlevel`.
subdev has no such account: root is reached only over the fleet admin row
(`cli_fleet.DISK_GUARD_ROOT_HOSTS`), and a hand-typed `ssh root@subdev` with that
key is refused by `block-subdev-ssh-misuse.sh`. `--apply` renders the script and
feeds it on stdin to `bash -s` over that one pinned route.
"""
import io
import os
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from types import SimpleNamespace
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)

import cli_account_bootstrap as bootstrap  # noqa: E402


def _apply_mod():
    import cli_account_root_apply
    return cli_account_root_apply


class _Run:
    def __init__(self, rc=0):
        self.calls, self.rc = [], rc

    def __call__(self, argv, **kw):
        self.calls.append((argv, kw))
        return mock.Mock(returncode=self.rc)


def _quiet(fn, *a, **kw):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        rc = fn(*a, **kw)
    return rc, out.getvalue(), err.getvalue()


class TestApplyRoute(unittest.TestCase):

    def test_subdev_goes_to_root_with_the_pinned_key_only(self):
        run = _Run()
        rc, _out, err = _quiet(_apply_mod().apply_bootstrap, "sn-patrik", run=run)
        self.assertEqual(rc, 0, err)
        self.assertEqual(len(run.calls), 1)
        argv, _kw = run.calls[0]
        self.assertEqual(argv[0], "ssh")
        self.assertIn("root@100.118.174.27", argv)
        self.assertIn(os.path.expanduser("~/.secrets/gatekeeper_access_ed25519"), argv)
        self.assertIn("BatchMode=yes", argv)
        self.assertIn("IdentitiesOnly=yes", argv)   # no agent/default key strikes fail2ban

    def test_the_script_is_the_remote_command_and_stdin_is_closed(self):
        # review 🟡: with `bash -s` a step that reads stdin (runuser, apt via
        # npx --with-deps) eats the rest of the script and bash exits 0
        import shlex
        import subprocess
        run = _Run()
        _quiet(_apply_mod().apply_bootstrap, "sn-patrik", run=run)
        argv, kw = run.calls[0]
        self.assertEqual(argv[-1], "bash -c " + shlex.quote(bootstrap.render_root_bootstrap("sn-patrik")))
        self.assertNotIn("input", kw)
        self.assertIs(kw.get("stdin"), subprocess.DEVNULL)

    def test_a_sudo_workstation_goes_through_sudo(self):
        run = _Run()
        rc, _out, _err = _quiet(_apply_mod().apply_bootstrap, "bazos", run=run)
        self.assertEqual(rc, 0)
        argv, _kw = run.calls[0]
        self.assertIn("newlevel@100.104.8.125", argv)
        self.assertTrue(argv[-1].startswith("sudo -n bash -c "), argv[-1][:40])

    def test_a_failed_remote_run_is_its_rc(self):
        rc, _out, err = _quiet(_apply_mod().apply_bootstrap, "sn-david", run=_Run(rc=3))
        self.assertEqual(rc, 3)
        self.assertIn("FAILED", err)

    def test_a_host_without_a_root_route_refuses_without_ssh(self):
        run = _Run()
        rc, _out, err = _quiet(_apply_mod().apply_bootstrap, "claudy", run=run)
        self.assertNotEqual(rc, 0)
        self.assertEqual(run.calls, [])
        self.assertIn("--render claudy", err)

    def test_an_invalid_declaration_refuses_without_ssh(self):
        run = _Run()
        bad = dict(bootstrap.SERVICE_ACCOUNTS["sn-patrik"], sudo=True)
        with mock.patch.dict(bootstrap.SERVICE_ACCOUNTS, {"sn-patrik": bad}):
            rc, _out, err = _quiet(_apply_mod().apply_bootstrap, "sn-patrik", run=run)
        self.assertNotEqual(rc, 0)
        self.assertEqual(run.calls, [])
        self.assertIn("ERROR", err)

    def test_an_unknown_account_refuses(self):
        run = _Run()
        rc, _out, _err = _quiet(_apply_mod().apply_bootstrap, "nobody-here", run=run)
        self.assertNotEqual(rc, 0)
        self.assertEqual(run.calls, [])

    def test_the_default_runner_is_refused_under_a_test(self):
        # never a real ssh, also under a plain unittest run (review 🟡)
        with mock.patch.dict(os.environ, {"PYTEST_CURRENT_TEST": "x"}), \
                mock.patch("subprocess.run", side_effect=AssertionError("real ssh")) as real:
            with self.assertRaises(RuntimeError):
                _apply_mod().apply_bootstrap("sn-patrik")
        real.assert_not_called()


class TestCli(unittest.TestCase):

    def test_render_still_prints_the_script(self):
        args = SimpleNamespace(render="sn-patrik", apply=None)
        rc, out, _err = _quiet(_apply_mod().cmd_account_bootstrap, args)
        self.assertEqual(rc, 0)
        self.assertIn("ACCOUNT='sn-patrik'", out)

    def test_apply_goes_to_apply_bootstrap(self):
        mod = _apply_mod()
        with mock.patch.object(mod, "apply_bootstrap", return_value=0) as ap:
            rc = mod.cmd_account_bootstrap(SimpleNamespace(render=None, apply="sn-david"))
        self.assertEqual(rc, 0)
        ap.assert_called_once_with("sn-david")

    def test_both_flags_refuse(self):
        rc, _out, err = _quiet(_apply_mod().cmd_account_bootstrap,
                               SimpleNamespace(render="sn-david", apply="sn-david"))
        self.assertNotEqual(rc, 0)

    def test_the_cli_wires_apply(self):
        import airuleset
        self.assertIs(airuleset.cmd_account_bootstrap, _apply_mod().cmd_account_bootstrap)


if __name__ == "__main__":
    unittest.main()
