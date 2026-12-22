"""#1411 (owner ROZHODNUTÉ 14.12.2026): the rig goes to dcontroller, not to `rig`.

The `rig` account was built on 8.12. for the rig orchestration; on 14.12. the
owner sent that work to dcontroller (camera-box#1599 comment 7705426983), and
`rig` never received code (21.12.: its repo holds only the initial commit). So
airuleset declares no `rig` account anywhere: no SERVICE_ACCOUNTS entry, no
REMOTE_HOSTS target (push would deploy to it), no authority row, no drop lane,
no dashboard tab, no registry row, no peer link. The unix user, its home and
the GitHub repo stay until the owner approves their removal; nothing here
deletes them.
"""
import json
import os
import sys
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)

import cli_account_bootstrap as bootstrap  # noqa: E402
import cli_drop_lanes  # noqa: E402
import cli_fleet  # noqa: E402
import cli_webterm as w  # noqa: E402
import cli_webterm_profiles as p  # noqa: E402

ACCT = "rig"


class TestRigRetired(unittest.TestCase):

    def test_no_account_declaration(self):
        self.assertNotIn(ACCT, bootstrap.SERVICE_ACCOUNTS)

    def test_no_push_target_and_no_authority(self):
        self.assertFalse([h for h in cli_fleet.REMOTE_HOSTS if h.get("user") == ACCT])
        self.assertNotIn(ACCT, cli_fleet.FULL_AUTHORITY_USERS)
        self.assertNotIn(ACCT, cli_fleet.AUTHORITY_BY_USER)

    def test_no_drop_lane(self):
        self.assertFalse([k for k in cli_drop_lanes._GENERATED_DROP_PORTS if k[1] == ACCT])

    def test_no_dashboard_tab(self):
        for human, tabs in w.WEBTERM_DASHBOARD_TABS.items():
            self.assertNotIn(ACCT, tabs, human)
        for inv in (p.zbynek_inventory(), p.marek_inventory()):
            self.assertNotIn(ACCT, {e["id"] for e in inv})

    def test_no_registry_row_and_no_peer_link(self):
        with open(os.path.join(REPO, "projects-registry.json")) as f:
            rows = json.load(f)
        self.assertFalse([r for r in rows if r["name"] == ACCT or r.get("account") == ACCT])
        with open(os.path.join(REPO, "peer-links.json")) as f:
            links = json.load(f)
        for host, cfg in links.get("hosts", {}).items():
            self.assertFalse([pair for pair in cfg.get("links", []) if ACCT in pair], host)
            self.assertFalse([k for k in cfg.get("topics", {}) if ACCT in k.split("|")], host)

    def test_dcontroller_keeps_the_rig_work(self):
        self.assertEqual(bootstrap.account_spec("dcontroller")["host"], "dev1")
        self.assertTrue([h for h in cli_fleet.REMOTE_HOSTS if h.get("user") == "dcontroller"])


if __name__ == "__main__":
    unittest.main()
