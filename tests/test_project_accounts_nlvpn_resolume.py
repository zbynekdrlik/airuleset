"""#1187 (was #1211 and #1212): nlvpn and resolume leave the shared `newlevel` account,
live since 23.12.2026. Nothing ran in either checkout, so no pending step."""
import json
import unittest
from pathlib import Path

import cli_account_bootstrap as bootstrap
import cli_drop_lanes as drop
import cli_fleet
import cli_peer_channel as cpc
import cli_webterm as w
import cli_webterm_profiles as profiles

ROOT = Path(__file__).resolve().parent.parent
ACCOUNTS = {
    "nlvpn": ("dev1", "100.104.8.125", "devel/nlvpn", 8883),
    "resolume": ("dev2", "100.82.64.27", "devel/newlevelmedia/resolume", 8884),
}


def _json(name):
    return json.loads((ROOT / name).read_text(encoding="utf-8"))


class TestTheTwoAccounts(unittest.TestCase):
    def test_declared_without_sudo_secrets_or_grants(self):
        for acct, (box, _ip, folder, _port) in ACCOUNTS.items():
            with self.subTest(acct):
                spec = bootstrap.account_spec(acct)
                self.assertEqual(bootstrap.validate_account(acct, spec), [])
                self.assertEqual((spec["host"], spec["repo"], spec["project_dir"], spec["tmux_session"]),
                                 (box, "zbynekdrlik/" + acct, folder, acct))
                self.assertIs(spec["sudo"], False)
                self.assertIs(spec["github_app"], True)
                # nlvpn keeps its keys in `state/` of the checkout; resolume reaches its
                # machines through the gateway alone
                self.assertEqual((spec["repo_secrets"], spec["tools"], spec["secrets"]), ([], [], []))
                self.assertNotIn("meta skuid", bootstrap.render_root_bootstrap(acct))   # #1232

    def test_a_live_target_with_full_authority(self):
        for acct, (box, ip, _folder, _port) in ACCOUNTS.items():
            with self.subTest(acct):
                (entry,) = [h for h in cli_fleet.REMOTE_HOSTS if h.get("user") == acct]
                self.assertEqual((entry["name"], entry["host"]), ("%s@%s" % (acct, box), ip))
                self.assertFalse(bootstrap.is_pending(acct))
                self.assertIn(acct, cli_fleet.FULL_AUTHORITY_USERS)

    def test_the_drop_port_is_its_own(self):
        for acct, (box, _ip, _folder, port) in ACCOUNTS.items():
            self.assertEqual(drop._GENERATED_DROP_PORTS[(box, acct)], port)
            self.assertEqual(list(drop._GENERATED_DROP_PORTS.values()).count(port), 1)
            self.assertNotIn(port, drop._RESERVED_PORTS)

    def test_the_registry_row_names_the_account(self):
        for acct, (box, _ip, folder, _port) in ACCOUNTS.items():
            (row,) = [r for r in _json("projects-registry.json") if r["name"] == acct]
            self.assertEqual((row["host"], row["path"], row["account"], row["default_branch"], row["work_branch"]),
                             (box, "/home/%s/%s" % (acct, folder), acct, "main", "dev"))

    def test_the_owner_has_a_tab_in_the_project_folder(self):
        inventory = {e["id"]: e for e in profiles.zbynek_inventory()}
        for acct, (_box, ip, folder, _port) in ACCOUNTS.items():
            self.assertIn(acct, w.WEBTERM_DASHBOARD_TABS["zbynek"])
            self.assertEqual((inventory[acct]["user"], inventory[acct]["host"], inventory[acct]["start_dir_chain"]),
                             (acct, ip, [folder]))
            self.assertEqual(bootstrap.account_spec(acct)["webterm_sessions"]["zbynek"],
                             {"preferred": acct, "start_dir_chain": [folder]})

    def test_nlvpn_can_ask_airuleset(self):
        """dev2 has no peer channel, so resolume has no link, like varos."""
        links = _json("peer-links.json")
        self.assertIn(["airuleset", "nlvpn"], [sorted(p) for p in links["hosts"]["dev1"]["links"]])
        self.assertEqual(cpc.validate_links(links, _json("projects-registry.json")), [])

    def test_the_table_stays_clean(self):
        self.assertEqual(bootstrap.validate_all(), {})


if __name__ == "__main__":
    unittest.main()
