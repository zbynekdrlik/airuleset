"""#1348 / #1432 (owner 4.12.2026): project accounts on subdev.

dev1 is the owner's private dev server, so the Slovnormal accounts (pz-server,
pz-forecast, sn-patrik, sn-david) are declared on subdev, the shared stream box.
These locks prove such an account renders a root bootstrap, stays out of every
unattended path while pending, and is never classified as a stream (which would
bring stream provisioning, the per-user quota and the stream slice caps).
"""
import os
import subprocess
import sys
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)

import cli_account_bootstrap as bootstrap  # noqa: E402
import cli_aliases  # noqa: E402
import cli_box_class  # noqa: E402
import cli_fleet  # noqa: E402
import cli_webterm_only  # noqa: E402

SUBDEV_ACCOUNTS = ("pz-server", "pz-forecast", "sn-patrik", "sn-david")


def _pending():
    """REMOTE_HOSTS with the four subdev accounts pending again (the state
    before their root bootstrap, 4.12.), so the skip paths keep their coverage."""
    from unittest import mock
    return mock.patch.object(cli_fleet, "REMOTE_HOSTS", [
        dict(h, pending=True) if h.get("user") in SUBDEV_ACCOUNTS else h
        for h in cli_fleet.REMOTE_HOSTS])
SUBDEV_IP = "100.118.174.27"


class TestDeclaredOnSubdev(unittest.TestCase):

    def test_every_slovnormal_account_is_declared_on_subdev(self):
        for acct in SUBDEV_ACCOUNTS:
            self.assertEqual(bootstrap.account_spec(acct)["host"], "subdev", acct)
            remote = bootstrap.account_remote(acct)
            self.assertEqual(remote["name"], "%s@subdev" % acct)
            self.assertEqual(remote["host"], SUBDEV_IP)

    def test_none_is_declared_on_dev1(self):
        # owner 4.12.: "dev1 je nas sukromny vyvojovy server"
        self.assertFalse([h["name"] for h in cli_fleet.REMOTE_HOSTS
                          if h.get("user") in SUBDEV_ACCOUNTS
                          and not h["name"].endswith("@subdev")])

    def test_the_pending_patch_marks_all_four(self):
        # live since 4.12. (tests/test_subdev_flip_1432.py); the pending-path
        # tests below keep their coverage through this REMOTE_HOSTS patch
        with _pending():
            for acct in SUBDEV_ACCOUNTS:
                self.assertTrue(bootstrap.is_pending(acct), acct)

    def test_the_declarations_validate(self):
        for acct in SUBDEV_ACCOUNTS:
            self.assertEqual(bootstrap.validate_account(acct, bootstrap.SERVICE_ACCOUNTS[acct]), [], acct)

    def test_business_accounts_are_repo_less_issues_only_without_sudo_or_secrets(self):
        for acct in ("sn-patrik", "sn-david"):
            spec = bootstrap.account_spec(acct)
            self.assertIs(spec["repo_less"], True)
            self.assertIs(spec["github_app"], True)
            self.assertIs(spec["sudo"], False)
            self.assertEqual(list(spec["secrets"]), [])
            self.assertNotIn("repo", spec)


class TestBootstrapRenders(unittest.TestCase):

    def test_render_sn_patrik_rc0_on_subdev(self):
        r = subprocess.run([sys.executable, os.path.join(REPO, "airuleset.py"),
                            "account-bootstrap", "--render", "sn-patrik"],
                           capture_output=True, text=True, timeout=120)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("Run as root on subdev.", r.stdout)
        self.assertIn("ACCOUNT='sn-patrik'", r.stdout)
        self.assertIn("$ACCOUNT@%s true" % SUBDEV_IP, r.stdout)
        self.assertIn("tmux new-session -d -s sn-patrik", r.stdout)

    def test_every_subdev_account_renders(self):
        for acct in SUBDEV_ACCOUNTS:
            self.assertIn("Run as root on subdev.", bootstrap.render_root_bootstrap(acct))

    def test_retired_grants_sweep_names_only_subdev_accounts(self):
        # step 3d-rg removes grants of accounts NOT declared on the host: on
        # subdev it must keep exactly the subdev project accounts
        script = bootstrap.render_root_bootstrap("sn-david")
        for acct in SUBDEV_ACCOUNTS:
            self.assertIn(acct, script)


class TestPendingSkippedByUnattendedPaths(unittest.TestCase):

    def test_peer_root_leg_leaves_pending_accounts_out(self):
        from unittest import mock
        import cli_peer_channel
        registry = [{"name": a, "account": a, "host": "subdev",
                     "path": "/home/%s/devel/%s" % (a, a)} for a in SUBDEV_ACCOUNTS]
        links = {"hosts": {"subdev": {"links": [["sn-patrik", "sn-david"]]}}}
        with mock.patch.object(cli_peer_channel, "idle_users", return_value=set()):
            with _pending():
                got = cli_peer_channel.accounts_for_host("subdev", links_doc=links, registry=registry)
            live = cli_peer_channel.accounts_for_host("subdev", links_doc=links, registry=registry)
        self.assertEqual(got, [])
        self.assertEqual(live, ["sn-david", "sn-patrik"])   # the fixture really links them

    def test_mint_all_skips_them_loudly(self):
        import io
        from contextlib import redirect_stdout
        from unittest import mock
        import cli_project_ci_sync as ci_sync
        import cli_project_gh_token as pgt
        self.assertTrue(set(SUBDEV_ACCOUNTS) <= set(pgt.github_app_accounts()))
        out = io.StringIO()
        with mock.patch.object(pgt, "mint_account", return_value=0) as m, \
                mock.patch.object(ci_sync, "run_after_mint", return_value=0), \
                _pending(), redirect_stdout(out):
            pgt.cmd_project_gh_token(mock.Mock(action="mint", account=None, all=True,
                                               dry_run=False, key=None))
        minted = {c.args[0] for c in m.call_args_list}
        self.assertFalse(minted & set(SUBDEV_ACCOUNTS))
        for acct in SUBDEV_ACCOUNTS:
            self.assertIn("%s: SKIPPED" % acct, out.getvalue())


class TestNeverAStream(unittest.TestCase):

    def test_not_in_any_stream_table(self):
        for acct in SUBDEV_ACCOUNTS:
            self.assertNotIn(acct, cli_fleet.AUTHORITY_BY_USER)
            self.assertNotIn(acct, cli_fleet.WEBTERM_ONLY_USERS)
            self.assertNotIn(acct, cli_fleet.WEBTERM_OBSERVER_USERS)
            self.assertIn(acct, cli_fleet.FULL_AUTHORITY_USERS)

    def test_box_class_is_workstation_not_a_stream(self):
        # the stream env and the swap policy key on the `shared-stream` marker
        # this classifier writes; the quota reaches project accounts through the
        # root-owned adoption marker instead (tests/test_quota_project_accounts_1432.py)
        for acct in SUBDEV_ACCOUNTS:
            self.assertEqual(cli_box_class.box_class_for_user(acct, cli_fleet.AUTHORITY_BY_USER),
                             "workstation", acct)

    def test_slovnormal_has_no_client_board(self):
        # #1258: the Slovnormal client uses no Odoo project board
        import cli_odoo_board
        for acct in SUBDEV_ACCOUNTS:
            self.assertFalse(cli_odoo_board.board_enabled(acct), acct)

    def test_a_stream_name_is_refused_as_a_project_account(self):
        self.assertTrue(bootstrap._fleet_account_conflict("david3", "subdev"))

    def test_aliases_do_not_collide_with_the_david_family(self):
        self.assertEqual(cli_aliases.short_target_alias("sn-david", "subdev"), "sn-david")
        self.assertEqual(cli_aliases.short_target_alias("sn-patrik", "subdev"), "sn-pat")
        self.assertIsNone(cli_aliases.stream_number("sn-david"))
        self.assertEqual(cli_aliases.short_target_alias("david1", "subdev"), "d1")


class TestSubdevAccountsConf(unittest.TestCase):

    def test_project_accounts_carry_the_push_key(self):
        conf = dict(line.split("\t") for line in
                    cli_webterm_only.render_subdev_accounts_conf().strip().splitlines())
        for acct in SUBDEV_ACCOUNTS:
            self.assertEqual(conf[acct], "airuleset_push_ed25519", acct)
        self.assertEqual(conf["david1"], "gatekeeper_access_ed25519")


class TestDropLanes(unittest.TestCase):

    def test_fixed_ports_on_subdev(self):
        import cli_drop_gateway
        want = {"pz-server": 8920, "pz-forecast": 8921, "sn-patrik": 8922, "sn-david": 8923}
        for acct, port in want.items():
            lane = cli_drop_gateway.DROP_LANES[("subdev", acct)]
            self.assertEqual(lane.port, port)
            self.assertEqual(lane.host, "drop-subdev-%s.newlevel.media" % acct)
            self.assertNotIn(("dev1", acct), cli_drop_gateway.DROP_LANES)

    def test_existing_subdev_lanes_did_not_move(self):
        import cli_drop_gateway
        lanes = cli_drop_gateway.DROP_LANES
        self.assertEqual((lanes[("subdev", "david1")].port, lanes[("subdev", "david1")].host),
                         (8870, "drop-david.newlevel.media"))
        self.assertEqual(lanes[("subdev", "miva1")].port, 8882)
        self.assertEqual(lanes[("subdev", "david8")].port, 8914)


if __name__ == "__main__":
    unittest.main()
