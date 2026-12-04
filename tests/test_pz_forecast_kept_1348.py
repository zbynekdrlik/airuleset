"""#1348 (owner ROZHODNUTÉ 4.12.2026): pz_forecast is NOT separated from newlevel.

The owner asked to move only pz-server ("vies pz-server projekt oddelit
klasicky?"); pz-forecast was declared by mistake and showed up as a webterm
tab he never wanted. pz_forecast stays in newlevel@dev1, so airuleset declares
no pz-forecast account anywhere: no SERVICE_ACCOUNTS entry, no REMOTE_HOSTS
target (push would deploy to it), no authority row, no drop lane, no alias,
no dashboard tab, no registry row. The unix account on subdev stays until the
owner approves its removal; nothing here deletes it.
"""
import json
import os
import sys
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)

import cli_account_bootstrap as bootstrap  # noqa: E402
import cli_aliases  # noqa: E402
import cli_drop_lanes  # noqa: E402
import cli_fleet  # noqa: E402
import cli_odoo_board  # noqa: E402
import cli_webterm as w  # noqa: E402
import cli_webterm_only  # noqa: E402
import cli_webterm_profiles as p  # noqa: E402

ACCT = "pz-forecast"


class TestNotDeclared(unittest.TestCase):

    def test_no_account_declaration(self):
        self.assertNotIn(ACCT, bootstrap.SERVICE_ACCOUNTS)

    def test_no_push_target_and_no_authority(self):
        self.assertFalse([h for h in cli_fleet.REMOTE_HOSTS if h.get("user") == ACCT])
        self.assertNotIn(ACCT, cli_fleet.FULL_AUTHORITY_USERS)
        self.assertNotIn(ACCT, cli_fleet.AUTHORITY_BY_USER)

    def test_no_drop_lane_alias_or_key_table(self):
        self.assertFalse([k for k in cli_drop_lanes._GENERATED_DROP_PORTS if k[1] == ACCT])
        self.assertNotIn(ACCT, cli_aliases._NAMED_ALIASES)
        self.assertNotIn(ACCT, cli_webterm_only.SUBDEV_ACCOUNTS_FALLBACK)
        self.assertNotIn(ACCT, cli_odoo_board.NO_BOARD_USERS)
        with open(os.path.join(REPO, "hooks", "block-subdev-ssh-misuse.sh")) as f:
            self.assertNotIn(ACCT, f.read())

    def test_no_dashboard_tab(self):
        for human, tabs in w.WEBTERM_DASHBOARD_TABS.items():
            self.assertNotIn(ACCT, tabs, human)
        self.assertNotIn(ACCT, p.SUBDEV_PROJECT_DIRS)
        for inv in (p.zbynek_inventory(), p.marek_inventory()):
            self.assertNotIn(ACCT, {e["id"] for e in inv})

    def test_no_registry_row(self):
        with open(os.path.join(REPO, "projects-registry.json")) as f:
            rows = json.load(f)
        self.assertFalse([r for r in rows if r["name"] == "pz_forecast"
                          or r.get("account") == ACCT])

    def test_pz_server_stays(self):
        self.assertEqual(bootstrap.account_spec("pz-server")["host"], "subdev")
        self.assertIn("pz-server", w.WEBTERM_DASHBOARD_TABS["marek"])


if __name__ == "__main__":
    unittest.main()
