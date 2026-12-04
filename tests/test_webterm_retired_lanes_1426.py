"""#1426: the dominika and timo webterm lanes are RETIRED (owner 3.12.2026:
"a dominiku treba odobrat, cez webterm nerobi, a to iste aj timo").

Every lane is declarative data that install/push re-render on the controller,
so these locks keep both lanes from coming back through any surface: the
LANE_HOST row, the profile + inventory leaf, the dashboard tab list, the lane
module, the Access app, the managed DNS record, the lane pubkey, the privilege
entry, the fohmixer webterm session, the drop readers and the dominika drop
lane (it rode the retired dominika tunnel).

The dominika OS ACCOUNT is NOT part of the decision (deleting it needs its own
owner approval), so it stays declared and inert: in REMOTE_HOSTS, classified
least-privilege, an observer (no stream provisioning) and webterm-only (push
keeps managing its authorized_keys, now without any lane key).
"""
import importlib.util
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import cli_account_bootstrap as boot  # noqa: E402
import cli_cloudflare_dns as dns  # noqa: E402
import cli_drop_gateway as dg  # noqa: E402
import cli_fleet  # noqa: E402
import cli_privileges  # noqa: E402
import cli_webterm as w  # noqa: E402
import cli_webterm_access as access  # noqa: E402
import cli_webterm_only as wo  # noqa: E402
import cli_webterm_profiles as p  # noqa: E402

RETIRED = ("dominika", "timo")
RETIRED_EMAILS = ("nika.sarikova@gmail.com", "dominika@grena.sk",
                  "timotej.kam@gmail.com")


class TestRetiredLanesStayGone(unittest.TestCase):

    def test_no_lane_host_row(self):
        for name in RETIRED:
            self.assertNotIn(name, p.LANE_HOST)

    def test_no_profile_or_inventory_leaf(self):
        for attr in ("DOMINIKA", "TIMO", "dominika_inventory", "timo_inventory",
                     "WEBTERM_DOMINIKA_IDENTITY", "WEBTERM_TIMO_IDENTITY",
                     "DOMINIKA_GATEWAY_USER", "TIMO_GATEWAY_USER"):
            self.assertFalse(hasattr(p, attr), attr)
        lanes = p.profile_for_host_set("controller")
        for name in RETIRED:
            self.assertNotIn(name, lanes)
            with self.assertRaises(ValueError):
                w.webterm_inventory(profile=name)

    def test_no_dashboard_tabs_or_module(self):
        for name in RETIRED:
            self.assertNotIn(name, w.WEBTERM_DASHBOARD_TABS)
            self.assertNotIn(name, w._HUMAN_TO_MODULE)
            self.assertIsNone(
                importlib.util.find_spec("cli_webterm_%s" % name), name)

    def test_no_access_app(self):
        for name in RETIRED:
            self.assertNotIn(name, access.WEBTERM_ACCESS_APPS)
        hosts = {a["hostname"] for a in access.WEBTERM_ACCESS_APPS.values()}
        for name in RETIRED:
            self.assertNotIn("%s.newlevel.media" % name, hosts)

    def test_no_managed_dns_record(self):
        names = {r["name"] for r in dns.MANAGED_RECORDS}
        for name in RETIRED:
            self.assertNotIn("%s.newlevel.media" % name, names)
        self.assertNotIn("drop-subdev-dominika.newlevel.media", names)

    def test_no_lane_pubkey_or_privilege(self):
        names = {pr.name for pr in cli_privileges.PRIVILEGES}
        for name in RETIRED:
            self.assertNotIn(name, wo.WEBTERM_CONTROLLER_LANE_PUBKEYS)
            self.assertNotIn(name, wo._CONTROLLER_LANE_WEBTERM_ONLY_TARGETS)
            self.assertNotIn("webterm_%s_ed25519" % name, names)

    def test_fohmixer_has_no_timo_session(self):
        self.assertNotIn("timo",
                         boot.SERVICE_ACCOUNTS["fohmixer"]["webterm_sessions"])
        rendered = boot.render_authorized_keys("fohmixer")
        self.assertNotIn("webterm-timo-controller", rendered)

    def test_no_drop_lane_or_reader(self):
        self.assertNotIn(("subdev", "dominika"), dg.DROP_LANES)
        self.assertNotIn("drop-subdev-dominika.newlevel.media",
                         dg.DROP_ACCESS_APPS)
        for emails, _inv in dg._webterm_readers():
            for gone in RETIRED_EMAILS:
                self.assertNotIn(gone, emails)
        for app in dg.DROP_ACCESS_APPS.values():
            for gone in RETIRED_EMAILS:
                self.assertNotIn(gone, app["allowed_emails"], app["hostname"])


class TestRemainingLanesConsistent(unittest.TestCase):
    """The generic invariants the deleted test_webterm_f4c_dominika_flip.py
    carried, kept for the lanes that remain."""

    def test_every_lane_has_access_app_module_and_valid_host(self):
        human_to_access = {"zbynek": "owner"}
        for human, host in p.LANE_HOST.items():
            self.assertIn(human_to_access.get(human, human),
                          access.WEBTERM_ACCESS_APPS, human)
            self.assertIn(human, w._HUMAN_TO_MODULE, human)
            self.assertIn(host, {"controller", "subdev", "dev1"}, human)
        self.assertEqual(set(p.LANE_HOST), {"zbynek", "david", "marek", "patrik"})   # #1432


class TestDominikaAccountStaysInert(unittest.TestCase):
    """The account is out of scope: declared, least-privilege, no lane key."""

    def test_account_still_declared_and_managed(self):
        users = {e.get("user") for e in cli_fleet.REMOTE_HOSTS}
        self.assertIn("dominika", users)
        self.assertEqual(cli_fleet.AUTHORITY_BY_USER["dominika"], "fork-no-merge")
        self.assertIn("dominika", cli_fleet.WEBTERM_OBSERVER_USERS)
        self.assertIn("dominika", cli_fleet.WEBTERM_ONLY_USERS)

    def test_drop_lane_disabled_on_the_account(self):
        (entry,) = [e for e in cli_fleet.REMOTE_HOSTS
                    if e.get("user") == "dominika"]
        self.assertTrue((entry.get("drop") or {}).get("disabled"))

    def test_desired_keys_carry_no_lane_key(self):
        keys = wo.desired_keys_for_user("dominika")
        self.assertTrue(keys)
        for line in keys:
            self.assertNotIn("command=", line)
            self.assertNotIn("webterm-dominika-controller", line)


if __name__ == "__main__":
    unittest.main()
