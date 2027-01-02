"""#1267 (owner 29.10.2026): `wall-bridge` (new project, the SNV LED wall Spout
bridge) and `songplayer` (migrated out of `newlevel`) are #1184 project accounts
on dev1, declared BEFORE their root bootstrap runs.

A declared-but-not-bootstrapped account is `pending` in REMOTE_HOSTS. Two
unattended controller paths used to name every declared account anyway:

* the 30-min `project-gh-token mint --all` timer minted every `github_app`
  account, and `account_target` raises on a pending entry, so every run went
  rc 1 (the reason nlvpn/resolume/varos were declared without `github_app`);
* the peer root leg (`cli_peer_channel.render_root_script`) exits 3 on ANY
  missing linked account before changing anything, so a link naming
  wall-bridge would fail the whole dev1 leg on every push.

`cli_account_bootstrap.is_pending` is the one predicate both now honour.

Both bootstraps ran on dev1 on 29.10. (uid 1003/1004), so both entries are
LIVE now; the pending-path tests below re-mark them pending with `_pending()`.
"""
import io
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import cli_account_bootstrap as bootstrap  # noqa: E402
import cli_accounts  # noqa: E402
import cli_drop_gateway as dg  # noqa: E402
import cli_fleet  # noqa: E402
import cli_peer_channel as cpc  # noqa: E402
import cli_project_ci_sync as ci_sync  # noqa: E402
import cli_project_gh_token as pgt  # noqa: E402

NEW = ("wall-bridge", "songplayer")
DEV1 = "100.104.8.125"


def _entry(user):
    (h,) = [h for h in cli_fleet.REMOTE_HOSTS if h.get("user") == user]
    return h


def _pending():
    """REMOTE_HOSTS with both #1267 accounts marked pending again (the state
    before their root bootstrap), so the skip paths keep their coverage."""
    return mock.patch.object(cli_fleet, "REMOTE_HOSTS", [
        dict(h, pending=True) if h.get("user") in NEW else h
        for h in cli_fleet.REMOTE_HOSTS])


class TestDeclaration(unittest.TestCase):

    def test_the_table_stays_clean(self):
        self.assertEqual(bootstrap.validate_all(), {})

    def test_common_shape(self):
        for acct in NEW:
            spec = bootstrap.account_spec(acct)
            self.assertEqual(spec["host"], "dev1", acct)
            self.assertIs(spec["sudo"], False, acct)
            self.assertIs(spec["github_app"], True, acct)
            self.assertEqual(spec["repo"], "zbynekdrlik/" + acct)
            self.assertEqual(spec["project_dir"], "devel/" + acct)
            self.assertEqual(spec["tmux_session"], acct)
            self.assertEqual(spec["webterm_sessions"], {   # owner 30.10.: marek too
                h: {"preferred": acct, "start_dir_chain": ["devel/" + acct]}
                for h in ("zbynek", "marek")})
            # declared empty: `accounts verify` needs the allow-list declared
            self.assertEqual(spec["repo_secrets"], [], acct)
            self.assertNotIn("code_only", spec, acct)

    def test_wall_bridge_cross_builds_for_windows_and_holds_only_its_certificate_token(self):
        spec = bootstrap.account_spec("wall-bridge")
        self.assertEqual(list(spec["secrets"]), ["cloudflare-wbridgesnv-acme"])   # #1654
        self.assertEqual(spec["tools"], ["rust-target:x86_64-pc-windows-gnu"])

    def test_songplayer_secrets_and_pins(self):
        spec = bootstrap.account_spec("songplayer")
        self.assertEqual(list(spec["secrets"]),
                         ["songplayer_peer_api_key",
                          "songplayer_pp_cf_service_token.json",
                          "soniox-api-key",
                          "cloudflare-spsnv-acme", "cloudflare-sppp-acme"])   # #1489
        # the shared Cloudflare token and the unowned Resolume password stay
        # open questions on #1267, never declared here
        for name in ("cloudflare-newlevel-access", "resolume-snv-newlevel-password"):
            self.assertNotIn(name, spec["secrets"])
        self.assertEqual(spec["tools"], ["rust-target:wasm32-unknown-unknown",
                                         "playwright:1.59.1/chromium"])
        # no ruff pin: CI's 0.5.7 would clash with fohmixer's on dev1's ONE venv
        self.assertFalse([t for t in spec["tools"] if t.startswith("pipx:ruff")])

    def test_both_render(self):
        wb = bootstrap.render_root_bootstrap("wall-bridge")
        self.assertIn("ACCOUNT='wall-bridge'", wb)
        self.assertIn("x86_64-pc-windows-gnu", wb)
        self.assertIn("# 11. Project-account GitHub App token shim", wb)
        self.assertIn("tmux new-session -d -s wall-bridge", wb)
        sp = bootstrap.render_root_bootstrap("songplayer")
        self.assertIn("ACCOUNT='songplayer'", sp)
        self.assertIn("wasm32-unknown-unknown", sp)
        self.assertIn("playwright@1.59.1", sp)
        self.assertIn("git clone https://github.com/zbynekdrlik/songplayer.git", sp)


class TestFleet(unittest.TestCase):

    def test_live_push_targets_on_dev1(self):
        # flipped live after the 29.10. root bootstraps
        ident = "~/.sec" + "rets/airuleset_push_ed25519"
        for acct in NEW:
            h = _entry(acct)
            self.assertEqual(h["name"], acct + "@dev1")
            self.assertEqual(h["host"], DEV1)
            self.assertEqual(h["identity"], ident)
            self.assertIs(h["pending"], False, acct)
            self.assertFalse(bootstrap.is_pending(acct), acct)

    def test_live_project_accounts_unchanged(self):
        ident = "~/.sec" + "rets/airuleset_push_ed25519"
        self.assertEqual(_entry("fohmixer"), {
            "name": "fohmixer@dev1", "host": DEV1, "user": "fohmixer",
            "repo_path": "~/devel/airuleset", "identity": ident, "pending": False})
        self.assertEqual(_entry("varos"), {
            "name": "varos@dev1", "host": DEV1, "user": "varos",
            "repo_path": "~/devel/airuleset", "identity": ident, "pending": False})

    def test_full_authority(self):
        for acct in NEW:
            self.assertIn(acct, cli_fleet.FULL_AUTHORITY_USERS)

    def test_fixed_drop_lanes(self):
        for acct, port in (("songplayer", 8894), ("wall-bridge", 8895)):
            lane = dg.DROP_LANES[("dev1", acct)]
            self.assertEqual(lane.port, port)
            self.assertEqual(lane.host, "drop-dev1-%s.newlevel.media" % acct)
            self.assertEqual(lane.topology, "controller")

    def test_is_pending(self):
        with _pending():
            for acct in NEW:
                self.assertTrue(bootstrap.is_pending(acct), acct)
        # live accounts, a declared account with no fleet entry, the legacy
        # account and an unknown name are never pending
        for acct in ("fohmixer", "varos", "nlvpn", "newlevel", "nobody"):
            self.assertFalse(bootstrap.is_pending(acct), acct)

    def test_a_paused_account_is_never_contacted_either(self):
        paused = [dict(h, paused="dispute 29.10.") if h.get("user") == "fohmixer"
                  else h for h in cli_fleet.REMOTE_HOSTS]
        with mock.patch.object(cli_fleet, "REMOTE_HOSTS", paused):
            self.assertTrue(bootstrap.is_pending("fohmixer"))
            self.assertEqual(bootstrap.account_remote("fohmixer")["user"], "fohmixer")
        self.assertIsNone(bootstrap.account_remote("newlevel"))
        without = [h for h in cli_fleet.REMOTE_HOSTS if h.get("user") != "nlvpn"]
        with mock.patch.object(cli_fleet, "REMOTE_HOSTS", without):
            self.assertIsNone(bootstrap.account_remote("nlvpn"))

    def test_is_pending_reads_the_accounts_own_host(self):
        other = [dict(h, name="wall-bridge@dev2", pending=True)
                 if h.get("user") == "wall-bridge" else h
                 for h in cli_fleet.REMOTE_HOSTS]
        with mock.patch.object(cli_fleet, "REMOTE_HOSTS", other):
            self.assertFalse(bootstrap.is_pending("wall-bridge"))


class TestRegistry(unittest.TestCase):

    def test_wall_bridge_row(self):
        (row,) = [e for e in cpc.load_registry() if e["name"] == "wall-bridge"]
        self.assertEqual(row["host"], "dev1")
        self.assertEqual(row["account"], "wall-bridge")
        self.assertEqual(row["path"], "/home/wall-bridge/devel/wall-bridge")
        self.assertFalse(cli_accounts.is_legacy_account(row["account"]))

    def test_songplayer_row_moved_at_the_cutover(self):
        # 29.10.2026 cutover: the session moved (transfer-session), so the
        # registry names the project account and its checkout
        (row,) = [e for e in cpc.load_registry() if e["name"] == "songplayer"]
        self.assertEqual(row["account"], "songplayer")
        self.assertEqual(row["path"], "/home/songplayer/devel/songplayer")


class TestMinterSkipsPending(unittest.TestCase):

    def _mint_all(self):
        out = io.StringIO()
        with mock.patch.object(pgt, "mint_account", return_value=0) as m, \
                redirect_stdout(out):
            rc = pgt.cmd_project_gh_token(mock.Mock(
                action="mint", account=None, all=True, dry_run=False, key=None))
        # several at once (#1556): who comes first is chance
        return rc, sorted(c.args[0] for c in m.call_args_list), out.getvalue()

    def test_mint_all_skips_pending_accounts_loudly(self):
        self.assertEqual(pgt.github_app_accounts(),
                         ["akcie", "astack", "autofocus", "bazos", "blinderkitten", "claudy", "companion-updater", "content-creator", "dasio", "dcontroller", "devbridge", "dfb", "dstack", "dsync", "eft5000", "fleet-backup", "fohmixer", "iemmixer", "intercom", "master-mixer", "mediabox", "mikrotik-nlm", "mikrotik-pz", "nlch-finances", "nlvpn", "nstack", "obs", "pz-server", "remoteos-mcp", "resolume", "restreamer", "shading", "smixer", "sn-david", "sn-patrik", "songplayer", "streamer", "tally", "tuke", "varos", "vstack", "vswitcher", "wall-bridge", "wall-songs", "wstack"])
        with _pending(), \
                mock.patch.object(ci_sync, "run_after_mint", return_value=0):
            rc, minted, out = self._mint_all()
        self.assertEqual(rc, 0)
        self.assertEqual(sorted(minted), ["admin@forestshop-dev", "akcie", "astack", "autofocus", "bazos", "blinderkitten", "claudy", "companion-updater", "content-creator", "dasio", "dcontroller", "devbridge", "dfb", "dstack", "dsync", "eft5000", "fleet-backup", "fohmixer", "iemmixer", "intercom", "master-mixer", "mediabox", "mikrotik-nlm", "mikrotik-pz", "nlch-finances", "nlvpn", "nstack", "obs", "pz-server", "remoteos-mcp", "resolume", "restreamer", "shading", "smixer", "sn-david", "sn-patrik", "spinbike-vps", "streamer", "tally", "tuke", "varos", "vstack", "vswitcher", "wall-songs", "wstack"])
        for acct in NEW:
            self.assertIn("project-gh-token: %s: SKIPPED — pending" % acct, out)

    def test_a_live_account_is_minted_again(self):
        with mock.patch.object(ci_sync, "run_after_mint", return_value=0):
            rc, minted, out = self._mint_all()
        self.assertEqual(sorted(minted), ["admin@forestshop-dev", "akcie", "astack", "autofocus", "bazos", "blinderkitten", "claudy", "companion-updater", "content-creator", "dasio", "dcontroller", "devbridge", "dfb", "dstack", "dsync", "eft5000", "fleet-backup", "fohmixer", "iemmixer", "intercom", "master-mixer", "mediabox", "mikrotik-nlm", "mikrotik-pz", "nlch-finances", "nlvpn", "nstack", "obs", "pz-server", "remoteos-mcp", "resolume", "restreamer", "shading", "smixer", "sn-david", "sn-patrik", "songplayer", "spinbike-vps", "streamer", "tally", "tuke", "varos", "vstack", "vswitcher", "wall-bridge", "wall-songs", "wstack"])
        self.assertNotIn("wall-bridge: SKIPPED", out)

    def test_an_explicit_mint_is_never_skipped(self):
        with mock.patch.object(pgt, "mint_account", return_value=1) as m:
            rc = pgt.cmd_project_gh_token(mock.Mock(
                action="mint", account="wall-bridge", all=False, dry_run=False,
                key=None))
        self.assertEqual(rc, 1)
        self.assertEqual([c.args[0] for c in m.call_args_list], ["wall-bridge"])

    def test_secret_sync_skips_pending_accounts(self):
        with mock.patch.object(ci_sync, "sync_account", return_value=0) as s, \
                mock.patch.object(bootstrap, "is_pending",
                                  side_effect=lambda a: a == "varos"):
            ci_sync.sync_all(run=lambda *a, **k: None)
        self.assertEqual([c.args[0] for c in s.call_args_list],
                         ["akcie", "astack", "autofocus", "blinderkitten", "claudy", "companion-updater", "content-creator", "dasio", "dcontroller", "devbridge", "dfb", "dstack", "dsync", "fleet-backup", "fohmixer", "iemmixer", "intercom", "master-mixer", "mediabox", "mikrotik-nlm", "mikrotik-pz", "nlch-finances", "nlvpn", "nstack", "obs", "pz-server", "remoteos-mcp", "resolume", "restreamer", "shading", "smixer", "songplayer", "streamer", "tally", "tuke", "vstack", "vswitcher", "wall-bridge", "wall-songs", "wstack"])


class TestPeerLinks(unittest.TestCase):

    def test_the_owner_named_links(self):
        pairs = cpc.load_links()["hosts"]["dev1"]["links"]
        self.assertIn(["songplayer", "wall-bridge"], pairs)
        self.assertIn(["mediabox", "songplayer"], pairs)
        self.assertEqual(cpc.validate_links(cpc.load_links(), cpc.load_registry()), [])

    def test_root_leg_names_only_existing_accounts(self):
        # every linked project of dev1 has its own account; a pending
        # wall-bridge never reaches the root script's `account missing` exit 3
        with _pending():
            accts = cpc.accounts_for_host("dev1")
        self.assertEqual(accts, ["airuleset-peer", "akcie", "astack", "autofocus", "bakerion-ai-peer", "bazos", "blinderkitten", "companion-updater", "content-creator", "dasio", "dcontroller", "devbridge", "dfb", "dstack", "dsync", "eft5000", "fleet-backup", "fohmixer", "iemmixer", "intercom", "master-mixer", "mediabox", "mikrotik-nlm", "mikrotik-pz", "nlch-finances", "nlvpn", "nstack", "obs", "presenter-peer", "remoteos-mcp", "resolume", "restreamer", "shading", "smixer", "streamer", "tally", "tuke", "vstack", "vswitcher", "wall-songs", "wstack"])
        self.assertNotIn("wall-bridge", cpc.render_tmpfiles(accts))

    def test_wall_bridge_joins_once_live(self):
        self.assertEqual(cpc.accounts_for_host("dev1"),
                         ["airuleset-peer", "akcie", "astack", "autofocus", "bakerion-ai-peer", "bazos", "blinderkitten", "companion-updater", "content-creator", "dasio", "dcontroller", "devbridge", "dfb", "dstack", "dsync", "eft5000", "fleet-backup", "fohmixer", "iemmixer", "intercom", "master-mixer", "mediabox", "mikrotik-nlm", "mikrotik-pz",
                          "nlch-finances", "nlvpn", "nstack", "obs", "presenter-peer", "remoteos-mcp", "resolume", "restreamer", "shading", "smixer", "songplayer", "streamer", "tally", "tuke", "vstack", "vswitcher", "wall-bridge", "wall-songs", "wstack"])


if __name__ == "__main__":
    unittest.main()
