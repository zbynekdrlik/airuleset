"""#1508 (owner 22.12.2026: "vytvor novy projekt na dev1 s nazvom vswitcher, bude to
nahrada projektu obs pre strih obs"): a brand-new project gets its own account on dev1,
after `skills/onboard-project/new-project-account.md`: the SERVICE_ACCOUNTS row, the
REMOTE_HOSTS row, a fixed drop port, the registry row born on the account, the owner tab
(marek's derived, #1457), the links the owner named and the gateway writer."""
import json
import unittest
from pathlib import Path

import cli_account_bootstrap as bootstrap
import cli_accounts
import cli_drop_lanes as drop
import cli_fleet
import cli_peer_channel as cpc
import cli_webterm as w
import cli_webterm_profiles as profiles

ROOT = Path(__file__).resolve().parent.parent
ACCT = "vswitcher"
PORT = 8926
PEERS = ("autofocus", "camera-box", "dasio", "dcontroller", "dstack", "intercom", "obs",
         "presenter", "shading", "tally", "vstack")
INFRA_TOPIC = ("airuleset infra: accounts, permissions, peer links, tooling. Ask or "
               "report here; airuleset decides and a ticket alone wakes no session")


def _json(name):
    return json.loads((ROOT / name).read_text(encoding="utf-8"))


class TestVswitcherAccount(unittest.TestCase):
    def test_declaration_is_valid_on_dev1_without_sudo_or_grants(self):
        spec = bootstrap.account_spec(ACCT)
        self.assertEqual(bootstrap.validate_account(ACCT, spec), [])
        self.assertIs(spec["sudo"], False)
        self.assertEqual((spec["host"], spec["repo"]), ("dev1", "zbynekdrlik/vswitcher"))
        self.assertIs(spec["github_app"], True)
        self.assertEqual((spec["repo_secrets"], spec["secrets"]), ([], []))
        self.assertEqual(spec["tools"], ["playwright:1.66.1/chromium", "playwright:1.66.1/webkit"])   # its e2e, #1532
        self.assertEqual(bootstrap.account_spec("autofocus")["tools"], [])   # the shared declaration stays
        self.assertEqual((spec["project_dir"], spec["tmux_session"]), ("devel/vswitcher", ACCT))
        for grant in ("devices", "rtprio", "userns", "system_packages", "sudo_commands", "extra_repos"):
            self.assertFalse(spec.get(grant), grant)

    def test_fleet_entry_is_full_authority(self):
        (entry,) = [h for h in cli_fleet.REMOTE_HOSTS if h.get("user") == ACCT]
        self.assertEqual((entry["name"], entry["host"]), ("vswitcher@dev1", "100.104.8.125"))
        self.assertIs(entry["pending"], False)   # live 22.12.2026 (root bootstrap rc 0, uid 1034)
        self.assertFalse(bootstrap.is_pending(ACCT))
        self.assertIn(ACCT, cli_fleet.FULL_AUTHORITY_USERS)
        self.assertNotIn(ACCT, cli_fleet.AUTHORITY_BY_USER)

    def test_drop_port_is_fixed_unique_and_not_reserved(self):
        self.assertEqual(drop._GENERATED_DROP_PORTS[("dev1", ACCT)], PORT)
        self.assertEqual(list(drop._GENERATED_DROP_PORTS.values()).count(PORT), 1)
        self.assertNotIn(PORT, drop._RESERVED_PORTS)

    def test_registry_row_is_born_on_the_account(self):
        (row,) = [r for r in _json("projects-registry.json") if r["name"] == ACCT]
        self.assertEqual(row, {
            "name": ACCT, "host": "dev1", "path": "/home/vswitcher/devel/vswitcher",
            "branch_model": "2-branch", "default_branch": "main", "work_branch": "dev",
            "overrides": [], "onboarded": None, "account": ACCT, "stack": "house",
            "domain": "av-rig"})
        self.assertFalse(cli_accounts.is_legacy_account(ACCT))

    def test_the_owner_named_links(self):
        # owner 22.12.2026: "peer spojenie na vstac, obs, cambox, dcontroller, dstack,shading,
        # dasio, presenter,intercom, autofocus, tally" (plus the airuleset infra link)
        links = _json("peer-links.json")
        dev1 = links["hosts"]["dev1"]
        self.assertEqual({o for p in dev1["links"] if ACCT in p for o in p} - {ACCT},
                         {"airuleset", "companion-updater", "nstack", "wstack", "streamer", *PEERS})   # its Companion module, owner 22.12.; nstack, wstack 25.12., #1557, #1568
        self.assertEqual(dev1["topics"]["airuleset|vswitcher"], INFRA_TOPIC)
        for other in PEERS:
            self.assertIn("airuleset#1508", dev1["topics"]["|".join(sorted((other, ACCT)))])
        self.assertEqual(cpc.validate_links(links, _json("projects-registry.json")), [])

    def test_the_remoteos_gateway_writes_its_fleet_config(self):
        # remoteos-mcp's sync-configs writes ~/.claude/mcp-configs/vswitcher.mcp.json
        # through the forced-command writer, once remoteos grants a machine.
        import cli_account_policy as policy
        self.assertEqual(policy.REMOTEOS_GATEWAY_TARGETS[ACCT], "~/.claude/mcp-configs/vswitcher.mcp.json")
        self.assertIn({"key": policy.REMOTEOS_GATEWAY_KEY, "path": "~/.claude/mcp-configs/vswitcher.mcp.json"},
                      bootstrap.account_spec(ACCT)["remote_writers"])

    def test_owner_tab_and_the_derived_marek_tab(self):
        session = {"preferred": ACCT, "start_dir_chain": ["devel/vswitcher"]}
        self.assertEqual(bootstrap.account_spec(ACCT)["webterm_sessions"],
                         {"zbynek": session, "marek": session})
        tabs = w.WEBTERM_DASHBOARD_TABS["zbynek"]
        self.assertLess(tabs.index(ACCT), tabs.index("dev1"))
        self.assertIn(ACCT, w.WEBTERM_DASHBOARD_TABS["marek"])
        entry = {e["id"]: e for e in profiles.zbynek_inventory()}[ACCT]
        self.assertEqual((entry["user"], entry["host"], entry["kind"]), (ACCT, "100.104.8.125", "owner"))
        for human in sorted(set(w.WEBTERM_DASHBOARD_TABS) - {"zbynek", "marek"}):
            self.assertNotIn(ACCT, w.WEBTERM_DASHBOARD_TABS[human])
        for profile in (profiles.OWNER, profiles.MAREK):   # live: the tab renders
            self.assertIn(ACCT, {e["id"] for e in w.webterm_inventory(profile)}, profile)


if __name__ == "__main__":
    unittest.main()
