"""#1183: the `fohmixer@dev1` project account tabs on the owner's and Marek's
dashboards (the first consumer of the #1184 per-project account policy).

  * the owner and Marek dashboards carry a `fohmixer` tab (their own dedicated
    lane keys);
  * every fohmixer tab is drift-locked to the ONE declaration
    (cli_account_bootstrap.SERVICE_ACCOUNTS["fohmixer"]).

Split out of test_webterm_timo_1183.py when the timo lane was retired (#1426).
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import cli_account_bootstrap as bootstrap  # noqa: E402
import cli_fleet  # noqa: E402
import cli_webterm as w  # noqa: E402
import cli_webterm_profiles as p  # noqa: E402


def _fohmixer(inv):
    return [e for e in inv if e["id"] == "fohmixer"]


class TestOwnerAndMarekFohmixerTabs(unittest.TestCase):

    def test_owner_dashboard_has_fohmixer(self):
        self.assertIn("fohmixer", w.WEBTERM_DASHBOARD_TABS["zbynek"])
        (e,) = _fohmixer(p.zbynek_inventory())
        self.assertEqual(e["identity"], p.WEBTERM_ZBYNEK_IDENTITY)
        self.assertEqual(e["user"], "fohmixer")
        self.assertEqual(e["host"], p.FOHMIXER_HOST)
        self.assertNotIn("collect_identity", e)
        self.assertIsNot(e.get("u_tenant"), True)

    def test_marek_dashboard_has_fohmixer(self):
        self.assertIn("fohmixer", w.WEBTERM_DASHBOARD_TABS["marek"])
        (e,) = _fohmixer(p.marek_inventory())
        self.assertEqual(e["identity"], p.WEBTERM_MAREK_IDENTITY)
        self.assertEqual(e["user"], "fohmixer")

    def test_fohmixer_tab_follows_claudy(self):
        for human in ("zbynek", "marek"):
            tabs = w.WEBTERM_DASHBOARD_TABS[human]
            self.assertEqual(tabs.index("fohmixer"), tabs.index("claudy") + 1,
                             human)

    def test_david_gets_no_fohmixer_tab(self):
        self.assertEqual(_fohmixer(p.david_inventory()), [])


class TestDeclarationDriftLock(unittest.TestCase):
    """Every fohmixer tab == the ONE declaration (host, user, humans, session)."""

    INVENTORIES = {
        "zbynek": p.zbynek_inventory,
        "marek": p.marek_inventory,
        "david": p.david_inventory,
    }

    def test_humans_with_a_tab_equal_the_declared_humans(self):
        spec = bootstrap.account_spec("fohmixer")
        with_tab = {h for h, inv in self.INVENTORIES.items() if _fohmixer(inv())}
        self.assertEqual(with_tab, set(spec["webterm_sessions"]))

    def test_every_tab_matches_the_declared_session(self):
        spec = bootstrap.account_spec("fohmixer")
        for human, sess in spec["webterm_sessions"].items():
            (e,) = _fohmixer(self.INVENTORIES[human]())
            self.assertEqual(e["preferred"], sess["preferred"], human)
            self.assertEqual(e["start_dir_chain"], sess["start_dir_chain"], human)
            self.assertEqual(e["user"], "fohmixer", human)

    def test_host_matches_the_fleet_dev1(self):
        dev1 = next(h for h in cli_fleet.REMOTE_HOSTS if h["name"] == "dev1")
        self.assertEqual(p.FOHMIXER_HOST, dev1["host"])
        self.assertEqual(bootstrap.account_spec("fohmixer")["host"], "dev1")


if __name__ == "__main__":
    unittest.main()
