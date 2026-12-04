"""#1430 (owner 4.12.2026): akcie (the WORSHIP events web + Discord bot) leaves
the shared `newlevel` account on dev1 for its own project account. This is the
PENDING phase (#1267 order): declared before its root bootstrap, so no unattended
controller path contacts the missing user, its registry row still names
`newlevel`, and no dashboard tab exists yet. Its web port 8790 is the project's
own and stays; the drop lane gets the next fixed port.

Flipped live 4.12. (root bootstrap rc 0, install as akcie rc 0): REMOTE_HOSTS
pending -> False and the owner + marek tab (alias `akcie`). The registry row
stays on newlevel until the checkout and services move (the cutover commit);
the pending path keeps its coverage through a REMOTE_HOSTS patch."""
import io
import json
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

import cli_account_bootstrap as bootstrap
import cli_drop_lanes as drop
import cli_fleet
import cli_peer_channel as cpc
import cli_project_ci_sync as ci_sync
import cli_project_gh_token as pgt
import cli_webterm as w
import cli_webterm_profiles as profiles
from cli_aliases import short_target_alias

ROOT = Path(__file__).resolve().parent.parent
ACCT = "akcie"


def _json(name):
    return json.loads((ROOT / name).read_text(encoding="utf-8"))


def _pending():
    """REMOTE_HOSTS with akcie pending again (before its root bootstrap)."""
    return mock.patch.object(cli_fleet, "REMOTE_HOSTS", [
        dict(h, pending=True) if h.get("user") == ACCT else h
        for h in cli_fleet.REMOTE_HOSTS])


class TestAkcieAccount(unittest.TestCase):
    def setUp(self):
        self.spec = bootstrap.account_spec(ACCT)

    def test_declaration_is_valid_on_dev1_without_sudo(self):
        self.assertEqual(bootstrap.validate_account(ACCT, self.spec), [])
        self.assertIs(self.spec["sudo"], False)
        self.assertEqual(self.spec["host"], "dev1")
        self.assertEqual(self.spec["repo"], "zbynekdrlik/akcie")
        self.assertIs(self.spec["github_app"], True)
        self.assertEqual(self.spec["repo_secrets"], [])   # CI runs on dev2's own runner, no secrets
        self.assertEqual(self.spec["project_dir"], "devel/akcie")
        self.assertEqual(self.spec["tmux_session"], "akcie")
        for grant in ("devices", "rtprio", "userns", "system_packages", "sudo_commands"):
            self.assertFalse(self.spec.get(grant), grant)

    def test_tools_are_its_ci_pins(self):
        # CI: ruff==0.16.2 (fohmixer's pin on dev1 too) and the pip playwright
        # 1.62.0 headless shell (the build bazos pins).
        self.assertEqual(sorted(self.spec["tools"]),
                         sorted(["pipx:ruff==0.16.2", "playwright:1.62.0/chromium"]))

    def test_secret_inventory_names_the_unit_credentials(self):
        # worship-bot's DISCORD_TOKEN file and cloudflared-akcie's --token-file,
        # both in ~/.secrets/, copied at cutover. The owner Cloudflare tokens of
        # the one-time deploy/akcie_cloudflare.sh setup are NOT the project's.
        self.assertEqual(self.spec["secrets"], ["discord-worship-bot", "cloudflared-akcie-token"])

    def test_live_full_authority_fleet_entry(self):
        (entry,) = [h for h in cli_fleet.REMOTE_HOSTS if h.get("user") == ACCT]
        self.assertEqual(entry["name"], "akcie@dev1")
        self.assertEqual(entry["host"], "100.104.8.125")
        self.assertIs(entry["pending"], False)
        self.assertFalse(bootstrap.is_pending(ACCT))
        self.assertIn(ACCT, cli_fleet.FULL_AUTHORITY_USERS)
        self.assertIn(ACCT, pgt.github_app_accounts())

    def _mint_all(self):
        out = io.StringIO()
        with mock.patch.object(pgt, "mint_account", return_value=0) as m, \
                mock.patch.object(ci_sync, "run_after_mint", return_value=0), \
                redirect_stdout(out):
            rc = pgt.cmd_project_gh_token(mock.Mock(
                action="mint", account=None, all=True, dry_run=False, key=None))
        return rc, [c.args[0] for c in m.call_args_list], out.getvalue()

    def test_mint_all_mints_it_once_live(self):
        rc, minted, out = self._mint_all()
        self.assertEqual(rc, 0)
        self.assertIn(ACCT, minted)
        self.assertNotIn("%s: SKIPPED" % ACCT, out)

    def test_unattended_paths_skip_it_while_pending(self):
        with _pending():
            self.assertTrue(bootstrap.is_pending(ACCT))
            rc, minted, out = self._mint_all()
            accts = cpc.accounts_for_host("dev1")
        self.assertEqual(rc, 0)
        self.assertNotIn(ACCT, minted)
        self.assertIn("project-gh-token: %s: SKIPPED — pending" % ACCT, out)
        self.assertNotIn(ACCT, accts)

    def test_the_tab_opens_the_project_chat_for_marek_and_owner_only(self):
        self.assertEqual(set(self.spec["webterm_sessions"]), {"zbynek", "marek"})
        for human in ("zbynek", "marek"):
            self.assertEqual(self.spec["webterm_sessions"][human]["start_dir_chain"],
                             ["devel/akcie"])
            tabs = w.WEBTERM_DASHBOARD_TABS[human]
            self.assertEqual(tabs.index(ACCT), tabs.index("mikrotik-nlm") + 1)
        for human in sorted(set(w.WEBTERM_DASHBOARD_TABS) - {"zbynek", "marek"}):
            self.assertNotIn(ACCT, w.WEBTERM_DASHBOARD_TABS[human])
        for inv in (profiles.marek_inventory(), profiles.zbynek_inventory()):
            (entry,) = [e for e in inv if e["id"] == ACCT]
            self.assertEqual(entry["user"], ACCT)

    def test_tab_alias_is_its_name_without_a_clash(self):
        self.assertEqual(short_target_alias(ACCT, "akcie-dev1"), "akcie")
        users = set(bootstrap.SERVICE_ACCOUNTS) | {
            h.get("user", "") for h in cli_fleet.REMOTE_HOSTS}
        self.assertEqual([u for u in users - {ACCT} if short_target_alias(u, u) == "akcie"], [])

    def test_drop_port_is_fixed_and_free(self):
        # 8924: held by no lane here and absent from `ss -Hltn` on dev1 (4.12.).
        self.assertEqual(drop._GENERATED_DROP_PORTS[("dev1", ACCT)], 8924)
        self.assertEqual(list(drop._GENERATED_DROP_PORTS.values()).count(8924), 1)
        self.assertNotIn(8924, drop._RESERVED_PORTS)
        # the project's own web port stays its own
        self.assertNotEqual(drop._GENERATED_DROP_PORTS[("dev1", ACCT)], 8790)

    def test_registry_row_moved_to_the_account(self):
        # cutover 4.12.: checkout, units and session moved to the akcie account
        (row,) = [r for r in _json("projects-registry.json") if r["name"] == ACCT]
        self.assertEqual((row["account"], row["path"], row["host"]),
                         ("akcie", "/home/akcie/devel/akcie", "dev1"))

    def test_peer_links_still_validate(self):
        # the cutover adds the airuleset|akcie link; links + registry must agree
        self.assertIn(["airuleset", "akcie"], _json("peer-links.json")["hosts"]["dev1"]["links"])
        self.assertEqual(cpc.validate_links(_json("peer-links.json"),
                                            _json("projects-registry.json")), [])


if __name__ == "__main__":
    unittest.main()
