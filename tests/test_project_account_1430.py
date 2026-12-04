"""#1430 (owner 4.12.2026): akcie (the WORSHIP events web + Discord bot) leaves
the shared `newlevel` account on dev1 for its own project account. This is the
PENDING phase (#1267 order): declared before its root bootstrap, so no unattended
controller path contacts the missing user, its registry row still names
`newlevel`, and no dashboard tab exists yet. Its web port 8790 is the project's
own and stays; the drop lane gets the next fixed port."""
import json
import unittest
from pathlib import Path

import cli_account_bootstrap as bootstrap
import cli_drop_lanes as drop
import cli_fleet
import cli_peer_channel as cpc
import cli_project_gh_token as pgt
import cli_webterm as w

ROOT = Path(__file__).resolve().parent.parent
ACCT = "akcie"


def _json(name):
    return json.loads((ROOT / name).read_text(encoding="utf-8"))


class TestAkcieAccountPending(unittest.TestCase):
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

    def test_fleet_entry_is_pending_full_authority(self):
        (entry,) = [h for h in cli_fleet.REMOTE_HOSTS if h.get("user") == ACCT]
        self.assertEqual(entry["name"], "akcie@dev1")
        self.assertEqual(entry["host"], "100.104.8.125")
        self.assertIs(entry["pending"], True)
        self.assertTrue(bootstrap.is_pending(ACCT))
        self.assertIn(ACCT, cli_fleet.FULL_AUTHORITY_USERS)
        self.assertIn(ACCT, pgt.github_app_accounts())

    def test_webterm_sessions_declared_but_no_tab_before_the_flip(self):
        self.assertEqual(set(self.spec["webterm_sessions"]), {"zbynek", "marek"})
        for human in ("zbynek", "marek"):
            self.assertEqual(self.spec["webterm_sessions"][human]["start_dir_chain"],
                             ["devel/akcie"])
        for human, tabs in w.WEBTERM_DASHBOARD_TABS.items():
            self.assertNotIn(ACCT, tabs, human)

    def test_drop_port_is_fixed_and_free(self):
        # 8924: held by no lane here and absent from `ss -Hltn` on dev1 (4.12.).
        self.assertEqual(drop._GENERATED_DROP_PORTS[("dev1", ACCT)], 8924)
        self.assertEqual(list(drop._GENERATED_DROP_PORTS.values()).count(8924), 1)
        self.assertNotIn(8924, drop._RESERVED_PORTS)
        # the project's own web port stays its own
        self.assertNotEqual(drop._GENERATED_DROP_PORTS[("dev1", ACCT)], 8790)

    def test_registry_row_stays_newlevel_until_cutover(self):
        (row,) = [r for r in _json("projects-registry.json") if r["name"] == ACCT]
        self.assertEqual((row["account"], row["path"], row["host"]),
                         ("newlevel", "~/devel/akcie", "dev1"))

    def test_the_pending_account_is_left_out_of_the_peer_root_leg(self):
        self.assertEqual(cpc.validate_links(_json("peer-links.json"),
                                            _json("projects-registry.json")), [])
        self.assertNotIn(ACCT, cpc.accounts_for_host("dev1"))


if __name__ == "__main__":
    unittest.main()
