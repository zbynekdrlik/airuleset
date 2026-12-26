"""#1187: camera-box leaves the shared `newlevel` account and becomes mediabox on the way
(camera-box#1599). The account is ready since 23.12.2026 (uid 1028) and carries the new name
since 27.12.; until the cutover the project runs as newlevel under its old name, with its
row, its links and its tab there. The inventory is camera-box's, 23.12.2026 on the ticket."""
import json
import unittest
from pathlib import Path

import cli_account_bootstrap as bootstrap
import cli_drop_lanes as drop
import cli_fleet
import cli_host_files
import cli_webterm as w

ROOT = Path(__file__).resolve().parent.parent
ACCT = "mediabox"
OLD = "camera-box"
PORT = 8887


class MediaboxAccount(unittest.TestCase):
    def test_the_declaration_is_valid_and_grants_no_root(self):
        spec = bootstrap.account_spec(ACCT)
        self.assertEqual(bootstrap.validate_account(ACCT, spec), [])
        self.assertEqual((spec["host"], spec["repo"], spec["project_dir"], spec["tmux_session"]),
                         ("dev1", "zbynekdrlik/camera-box", "devel/mediabox", ACCT))   # the repository is renamed at the cutover
        self.assertIs(spec["sudo"], False)
        self.assertIs(spec["github_app"], True)

    def test_the_secrets_are_those_of_its_inventory(self):
        """No key of the whole newlevel.media zone: a DNS change is asked from airuleset (#1241)."""
        self.assertEqual(set(bootstrap.account_spec(ACCT)["secrets"]), {
            "av-soak.env", "dantesync-fleet.env", "netcfg-drift.env", "interkom-public", "obs-ws-pass",
            "rig-lease-token", "pp-mikrotik-ro", "rig-wifi-ssid", "rig-wifi-password",
            "rig-wifi-ssid-new", "rig-wifi-password-new", "rustdesk-permanent-password"})

    def test_it_is_ready_and_the_project_still_runs_as_newlevel(self):
        (entry,) = [h for h in cli_fleet.REMOTE_HOSTS if h.get("user") == ACCT]
        self.assertEqual((entry["name"], entry["host"]), ("mediabox@dev1", "100.104.8.125"))
        self.assertFalse(bootstrap.is_pending(ACCT))
        self.assertIn(ACCT, cli_fleet.FULL_AUTHORITY_USERS)
        rows = json.loads((ROOT / "projects-registry.json").read_text(encoding="utf-8"))
        (row,) = [r for r in rows if r["name"] == OLD]
        self.assertEqual(row["account"], "newlevel")
        self.assertNotIn(ACCT, w.WEBTERM_DASHBOARD_TABS["zbynek"])   # the tab comes with the cutover
        self.assertFalse([h for h in cli_fleet.REMOTE_HOSTS if h.get("user") == OLD])
        self.assertNotIn(OLD, cli_fleet.FULL_AUTHORITY_USERS)

    def test_the_drop_port_is_its_own(self):
        self.assertEqual(drop._GENERATED_DROP_PORTS[("dev1", ACCT)], PORT)
        self.assertEqual(list(drop._GENERATED_DROP_PORTS.values()).count(PORT), 1)
        self.assertNotIn(PORT, drop._RESERVED_PORTS)

    def test_the_rig_lease_folders_let_it_in_next_to_the_others(self):
        text = dict(cli_host_files.tree("dev1"))["/etc/tmpfiles.d/rig-lease.conf"]
        for folder in ("/run/rig-lease", "/var/lib/rig-lease"):
            (line,) = [ln for ln in text.splitlines() if ln.startswith("a+ %s " % folder)]
            for user in ("dcontroller", "newlevel", ACCT):
                self.assertIn(",u:%s:rwx," % user, "," + line.split()[-1])
                self.assertIn(",d:u:%s:rwx," % user, line)
            self.assertNotIn("u:%s:" % OLD, line)


if __name__ == "__main__":
    unittest.main()
