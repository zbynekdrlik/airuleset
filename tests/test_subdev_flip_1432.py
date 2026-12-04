"""#1348 / #1432: the pending->live flip of the four Slovnormal accounts on subdev.

Live 4.12.2026 ~14:10 CET: `account-bootstrap --apply` rc 0 for each, then
`airuleset.py install` as each. This flip makes them reachable (push, mint,
peer), gives them their dashboard tabs and adds the patrik webterm lane:

* pz-server, pz-forecast: tabs for zbynek and marek (as declared);
* sn-patrik: zbynek, david and the NEW patrik lane (patrik.newlevel.media,
  Access = Patrik's own e-mail, owner-given 4.12.);
* sn-david: zbynek and david (owner 4.12.: "sn-patrik a sn-david potrebujem
  vidiet aj ja zbynek v svojom webterm").
"""
import json
import os
import sys
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)

import cli_account_bootstrap as bootstrap  # noqa: E402
import cli_webterm as w  # noqa: E402
import cli_webterm_profiles as p  # noqa: E402

ACCTS = ("pz-server", "pz-forecast", "sn-patrik", "sn-david")
SUBDEV = "100.118.174.27"


def _by_id(entries):
    return {e["id"]: e for e in entries}


class TestLive(unittest.TestCase):

    def test_all_four_are_live(self):
        for a in ACCTS:
            self.assertFalse(bootstrap.is_pending(a), a)


class TestTabs(unittest.TestCase):

    def _tab(self, entries, acct, identity):
        e = _by_id(entries)[acct]
        self.assertEqual((e["host"], e["user"], e["preferred"], e["identity"]),
                         (SUBDEV, acct, acct, identity))
        self.assertEqual(e["start_dir_chain"], [bootstrap.account_spec(acct)["project_dir"]])
        self.assertNotIn("u_tenant", e)   # #703: a project account is no lane's tenant
        return e

    def test_owner_sees_all_four(self):
        inv = p.zbynek_inventory()
        for a in ACCTS:
            self._tab(inv, a, p.WEBTERM_ZBYNEK_IDENTITY)
            self.assertIn(a, w.WEBTERM_DASHBOARD_TABS["zbynek"])

    def test_marek_sees_the_pz_accounts_only(self):
        ids = _by_id(p.marek_inventory())
        for a in ("pz-server", "pz-forecast"):
            self._tab(p.marek_inventory(), a, p.WEBTERM_MAREK_IDENTITY)
            self.assertIn(a, w.WEBTERM_DASHBOARD_TABS["marek"])
        for a in ("sn-patrik", "sn-david"):
            self.assertNotIn(a, ids)

    def test_david_sees_both_sn_accounts(self):
        inv = p.david_inventory()
        for a in ("sn-david", "sn-patrik"):
            self._tab(inv, a, p.WEBTERM_DAVID_IDENTITY)
        self.assertNotIn("pz-server", _by_id(inv))

    def test_patrik_sees_only_his_account(self):
        inv = p.patrik_inventory()
        self.assertEqual([e["id"] for e in inv], ["sn-patrik"])
        self._tab(inv, "sn-patrik", p.WEBTERM_PATRIK_IDENTITY)
        self.assertEqual(w.WEBTERM_DASHBOARD_TABS["patrik"], ["sn-patrik"])
        self.assertEqual(p.allowed_ids(p.PATRIK, []), {"sn-patrik"})

    def test_declared_tab_humans(self):
        want = {"pz-server": {"zbynek", "marek"}, "pz-forecast": {"zbynek", "marek"},
                "sn-patrik": {"zbynek", "david", "patrik"}, "sn-david": {"zbynek", "david"}}
        for a, humans in want.items():
            self.assertEqual(set(bootstrap.account_spec(a)["webterm_sessions"]), humans, a)

    def test_the_bootstrap_renders_every_declared_tab_key(self):
        import cli_webterm_only as wo
        for a in ACCTS:
            keys = bootstrap.desired_keys_for_service_account(a)
            for human in bootstrap.account_spec(a)["webterm_sessions"]:
                blob = wo.WEBTERM_CONTROLLER_LANE_PUBKEYS[human].split()[1]
                self.assertTrue(any(blob in k and 'command="' in k for k in keys), (a, human))


class TestVerifyWebterm(unittest.TestCase):
    """Review 🔴: `accounts verify` reads WEBTERM_DASHBOARD_TABS[human] for every
    declared tab human, so the go-live gate must pass once the forced-command
    lines are on the account."""

    def test_the_webterm_check_passes_for_all_four(self):
        import cli_account_verify as verify
        for a in ACCTS:
            spec = bootstrap.account_spec(a)
            forced = [k for k in bootstrap.desired_keys_for_service_account(a)
                      if k.startswith("restrict,")]
            ok, detail = verify._check_webterm(a, spec, {"keys": {"key": forced}})
            self.assertTrue(ok, (a, detail))


class TestPatrikLane(unittest.TestCase):

    def test_the_lane_key_is_the_minted_controller_key(self):
        # minted on the controller 4.12. (~/.secrets/webterm_patrik_ed25519)
        import cli_webterm_only as wo
        key = wo.WEBTERM_CONTROLLER_LANE_PUBKEYS["patrik"]
        self.assertEqual(key.split()[0], "ssh-ed25519")
        self.assertTrue(key.split()[1].endswith("vlLglFMzeX1LYsaG"))
        self.assertEqual(key.split()[2], "webterm-patrik-controller")
        keys = bootstrap.desired_keys_for_service_account("sn-patrik")
        self.assertTrue(any(key.split()[1] in k and 'command="' in k for k in keys))
        # only sn-patrik carries it
        for a in ("pz-server", "pz-forecast", "sn-david"):
            self.assertFalse(any(key.split()[1] in k
                                 for k in bootstrap.desired_keys_for_service_account(a)), a)

    def test_patrik_reads_the_sn_patrik_drop_lane_only(self):
        import cli_drop_gateway as g
        for (_box, acct), lane in g.DROP_LANES.items():
            spec = g.DROP_ACCESS_APPS.get(lane.host) or {}
            has = "patrik.ondus@gmail.com" in (spec.get("allowed_emails") or [])
            self.assertEqual(has, acct == "sn-patrik", acct)

    def test_the_pwa_has_its_own_name(self):
        import cli_webterm_pwa as pwa
        self.assertEqual(pwa.APP_NAMES[p.PATRIK], ("Webterm patrik", "patrik"))

    def test_the_lane_is_born_on_the_controller(self):
        import cli_webterm_patrik as lane
        self.assertEqual(p.LANE_HOST["patrik"], "controller")
        self.assertEqual(w._HUMAN_TO_MODULE["patrik"], "cli_webterm_patrik")
        spec = lane._spec()
        self.assertEqual(spec.tunnel_hostname, "patrik.newlevel.media")
        self.assertTrue(spec.shared_tunnel)
        self.assertIsNone(spec.identity_key)
        self.assertEqual(spec.dashboard_human, "patrik")
        self.assertIn(p.PATRIK, p.profile_for_host_set("controller"))

    def test_access_is_patriks_own_email(self):
        import cli_webterm_access as wa
        app = wa.WEBTERM_ACCESS_APPS["patrik"]
        self.assertEqual(app["hostname"], "patrik.newlevel.media")
        self.assertEqual(app["allowed_emails"], ["patrik.ondus@gmail.com"])

    def test_the_cname_waits_for_the_access_app(self):
        import cli_cloudflare_dns as dns
        rec = next(r for r in dns.MANAGED_RECORDS if r["name"] == "patrik.newlevel.media")
        self.assertEqual(rec["requires_access_hostname"], "patrik.newlevel.media")
        self.assertTrue(rec["proxied"])
        self.assertTrue(rec["content"].endswith(".cfargotunnel.com"))

    def test_the_lane_key_is_a_declared_privilege(self):
        import cli_privileges
        names = {pr.name for pr in cli_privileges.PRIVILEGES}
        self.assertIn("webterm_patrik_ed25519", names)
        self.assertEqual(p.WEBTERM_PATRIK_IDENTITY, "~/.secrets/webterm_patrik_ed25519")


class TestRegistry(unittest.TestCase):

    def _rows(self):
        with open(os.path.join(REPO, "projects-registry.json")) as f:
            return {r["name"]: r for r in json.load(f)}

    def test_pz_rows_live_on_their_accounts(self):
        rows = self._rows()
        self.assertEqual((rows["pz-server"]["account"], rows["pz-server"]["host"],
                          rows["pz-server"]["path"]),
                         ("pz-server", "subdev", "/home/pz-server/devel/pz-server"))
        self.assertIn("no-git", rows["pz-server"]["overrides"])
        self.assertEqual((rows["pz_forecast"]["account"], rows["pz_forecast"]["host"],
                          rows["pz_forecast"]["path"]),
                         ("pz-forecast", "subdev", "/home/pz-forecast/devel/pz_forecast"))

    def test_no_row_is_left_in_newlevel(self):
        rows = self._rows()
        for name in ("pz-server", "pz_forecast"):
            self.assertNotEqual(rows[name].get("account"), "newlevel")


if __name__ == "__main__":
    unittest.main()
