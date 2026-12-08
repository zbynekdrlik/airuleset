"""#1431 (design 4.12.2026): the remoteos-mcp MCP gateway leaves the shared
`newlevel` account on dev1 for its own project account. This is the PENDING
phase (#1267 order, step 2a of the #1431 design): declared before its root
bootstrap, so no unattended controller path contacts the missing user, its
registry row still names `newlevel` (the cutover moves it), and no dashboard
tab exists yet. No sudo and no declared secrets: the gateway's own state
(registry.json, machines.json, enroll state, the MCP masters) is copied as data
at cutover. The per-account measure dir /var/lib/airuleset/measure/<acct> comes
from the root bootstrap's measure step (#1419), which every declared account
runs."""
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
ACCT = "remoteos-mcp"


def _json(name):
    return json.loads((ROOT / name).read_text(encoding="utf-8"))


class TestRemoteosMcpAccountPending(unittest.TestCase):
    def setUp(self):
        self.spec = bootstrap.account_spec(ACCT)

    def test_declaration_is_valid_on_dev1_without_sudo(self):
        self.assertEqual(bootstrap.validate_account(ACCT, self.spec), [])
        self.assertIs(self.spec["sudo"], False)
        self.assertEqual(self.spec["host"], "dev1")
        self.assertEqual(self.spec["repo"], "zbynekdrlik/remoteos-mcp")
        self.assertIs(self.spec["github_app"], True)
        self.assertEqual(self.spec["repo_secrets"], [])   # CI on GitHub runners, no secrets
        self.assertEqual(self.spec["project_dir"], "devel/remoteos-mcp")
        self.assertEqual(self.spec["tmux_session"], "remoteos-mcp")
        for grant in ("devices", "rtprio", "userns", "system_packages", "sudo_commands"):
            self.assertFalse(self.spec.get(grant), grant)

    def test_no_declared_secrets_the_gateway_state_moves_as_data(self):
        self.assertEqual(self.spec["secrets"], [])

    def test_fleet_entry_is_live_full_authority(self):
        # 5.12.: root bootstrap ran (rc 0), so the flip; the gateway cutover is later
        (entry,) = [h for h in cli_fleet.REMOTE_HOSTS if h.get("user") == ACCT]
        self.assertEqual(entry["name"], "remoteos-mcp@dev1")
        self.assertEqual(entry["host"], "100.104.8.125")
        self.assertIs(entry["pending"], False)
        self.assertFalse(bootstrap.is_pending(ACCT))
        self.assertIn(ACCT, cli_fleet.FULL_AUTHORITY_USERS)
        self.assertIn(ACCT, pgt.github_app_accounts())

    def test_owner_and_marek_get_a_tab(self):
        # owner ROZHODNUTÉ 8.12.2026 on #1431 (answer 1): Marek's webterm too
        self.assertEqual(set(self.spec["webterm_sessions"]), {"zbynek", "marek"})
        for human in ("zbynek", "marek"):
            self.assertEqual(self.spec["webterm_sessions"][human]["start_dir_chain"],
                             ["devel/remoteos-mcp"])
        import cli_webterm_profiles as profiles
        self.assertIn(ACCT, [e["id"] for e in profiles.marek_inventory()])
        for human, tabs in w.WEBTERM_DASHBOARD_TABS.items():
            (self.assertIn if human in ("zbynek", "marek") else self.assertNotIn)(ACCT, tabs, human)

    def test_drop_port_is_fixed_and_unique(self):
        # 8925: the next fixed port, held by no lane here; NOT measured on dev1
        # (no ss from the controller) -- run `ss -Hltn` there before the flip.
        self.assertEqual(drop._GENERATED_DROP_PORTS[("dev1", ACCT)], 8925)
        self.assertEqual(list(drop._GENERATED_DROP_PORTS.values()).count(8925), 1)
        self.assertNotIn(8925, drop._RESERVED_PORTS)
        self.assertNotIn(8925, (8796, 8817))   # the gateway's own binds stay its own

    def test_registry_row_moved_at_cutover(self):   # session transferred 6.12.2026
        (row,) = [r for r in _json("projects-registry.json") if r["name"] == ACCT]
        self.assertEqual((row["account"], row["path"], row["host"]),
                         (ACCT, "/home/remoteos-mcp/devel/remoteos-mcp", "dev1"))

    def test_the_account_joins_the_peer_root_leg_after_cutover(self):
        self.assertEqual(cpc.validate_links(_json("peer-links.json"),
                                            _json("projects-registry.json")), [])
        self.assertIn(ACCT, cpc.accounts_for_host("dev1"))


if __name__ == "__main__":
    unittest.main()
