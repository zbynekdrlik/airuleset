"""#1457 (owner ROZHODNUTÉ 8.12.2026, answer "1"): Marek's webterm dashboard is
DERIVED from the owner's -- the same tabs in the same order, plus his own
extras (forestshop) -- from ONE source, so a project added for the owner lands
on Marek's dashboard with no second edit. These locks replace the hand-copied
Marek id lists that drifted (#1431 remoteos-mcp, the #938 class)."""
import copy
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import cli_account_bootstrap as bootstrap  # noqa: E402
import cli_account_policy as policy  # noqa: E402
import cli_webterm as w  # noqa: E402
import cli_webterm_only as wo  # noqa: E402
import cli_webterm_profiles as p  # noqa: E402

OWNER_TABS = w.WEBTERM_DASHBOARD_TABS["zbynek"]
MAREK_TABS = w.WEBTERM_DASHBOARD_TABS["marek"]


class TestTabsDerived(unittest.TestCase):
    def test_the_one_mapping_names_marek_from_the_owner(self):
        self.assertEqual(p.DASHBOARD_DERIVED_FROM, {"marek": "zbynek"})
        self.assertEqual(tuple(p.MAREK_EXTRA_TAB_IDS), ("forestshop",))

    def test_every_owner_tab_is_a_marek_tab_in_the_owner_order(self):
        self.assertEqual(MAREK_TABS[:len(OWNER_TABS)], OWNER_TABS)

    def test_marek_keeps_only_his_extras_after_the_owner_set(self):
        self.assertEqual(MAREK_TABS[len(OWNER_TABS):], ["forestshop"])

    def test_the_tabs_the_owner_had_and_marek_lacked_are_there(self):
        for tid in ("sn-patrik", "sn-david", "david1-subdev", "david2-subdev",
                    "david4-subdev", "spinbike-vps", "remoteos-mcp"):
            self.assertIn(tid, MAREK_TABS)


class TestInventoryDerived(unittest.TestCase):
    def test_inventory_ids_are_the_tab_list(self):
        ids = [e["id"] for e in p.marek_inventory()]
        self.assertEqual(sorted(ids), sorted(MAREK_TABS))
        self.assertEqual([e["id"] for e in w.entries_for_tab_list(
            p.marek_inventory(), MAREK_TABS)], MAREK_TABS)

    def test_a_new_owner_tab_lands_on_marek_without_a_second_edit(self):
        # Proves derivation, not a copy: grow the OWNER inventory only.
        real = p.zbynek_inventory
        extra = p.dev1_project_entry("newproj", p.WEBTERM_ZBYNEK_IDENTITY, "owner")
        with mock.patch.object(p, "zbynek_inventory",
                               lambda: real() + [extra]):
            got = {e["id"]: e for e in p.marek_inventory()}
        self.assertIn("newproj", got)
        self.assertEqual(got["newproj"]["identity"], p.WEBTERM_MAREK_IDENTITY)
        self.assertEqual(got["newproj"]["preferred"], "newproj")

    def test_every_ssh_entry_carries_marek_identity_never_the_owner_key(self):
        for e in p.marek_inventory():
            if e.get("local"):
                continue
            self.assertEqual(e["identity"], p.WEBTERM_MAREK_IDENTITY, e["id"])
            self.assertNotIn("collect_identity", e, e["id"])

    def test_only_forestshop_is_marek_tenant(self):
        self.assertEqual([e["id"] for e in p.marek_inventory()
                          if e.get("u_tenant")], ["forestshop"])
        self.assertEqual([e["id"] for e in p.u_tenant_entries(p.MAREK)],
                         ["forestshop"])

    def test_owner_entries_are_not_mutated(self):
        before = copy.deepcopy(p.zbynek_inventory())
        p.marek_inventory()
        self.assertEqual(p.zbynek_inventory(), before)
        owner = {e["id"]: e for e in p.zbynek_inventory()}
        self.assertEqual(owner["dev1"]["preferred"], "zbynek")
        self.assertEqual(owner["david1-subdev"]["identity"],
                         p.WEBTERM_ZBYNEK_IDENTITY)

    def test_dev_boxes_keep_his_own_group_others_the_owner_session(self):
        mine = {e["id"]: e for e in p.marek_inventory()}
        owner = {e["id"]: e for e in p.zbynek_inventory()}
        for tid in ("dev1", "dev2"):
            self.assertEqual(mine[tid]["preferred"], "marek")
        for tid in owner:
            if tid not in ("dev1", "dev2"):
                self.assertEqual(mine[tid]["preferred"], owner[tid]["preferred"], tid)
                self.assertEqual(mine[tid]["host"], owner[tid]["host"], tid)
                self.assertEqual(mine[tid]["user"], owner[tid]["user"], tid)

    def test_never_another_persons_account(self):
        # Independent of the derivation: these must never be Marek's tabs, even
        # if one day they appear on the owner's dashboard.
        ids = {e["id"] for e in p.marek_inventory()}
        for bad in ("marek-subdev", "stepan-forestshop-dev", "admin-forestshop-dev",
                    "codex-bridge", "simap1-subdev", "montalu1-subdev",
                    "montalu6-subdev", "montalu8-subdev"):
            self.assertNotIn(bad, ids)
            self.assertNotIn(bad, MAREK_TABS)

    def test_owner_and_marek_entries_share_no_mutable_value(self):
        owner = {e["id"]: e for e in p.zbynek_inventory()}
        for e in p.marek_inventory():
            for k in ("host_keys", "start_dir_chain"):
                if e["id"] in owner and k in e:
                    self.assertIsNot(e[k], owner[e["id"]][k], (e["id"], k))

    def test_spinbike_keeps_the_strict_host_key_pin(self):
        e = {x["id"]: x for x in p.marek_inventory()}["spinbike-vps"]
        self.assertEqual(e["host_keys"], p.ZBYNEK_SPINBIKE_HOST_KEYS)


class TestKeysFollowTheTabs(unittest.TestCase):
    def test_webterm_only_targets_follow_the_owner(self):
        targets = wo._CONTROLLER_LANE_WEBTERM_ONLY_TARGETS
        self.assertEqual(targets["marek"], targets["zbynek"])

    def test_every_owner_tab_session_is_a_marek_session(self):
        tabs = set(OWNER_TABS)
        for acct, spec in bootstrap.SERVICE_ACCOUNTS.items():
            sessions = spec.get("webterm_sessions") or {}
            if "zbynek" in sessions and acct in tabs:
                self.assertEqual(sessions.get("marek"), sessions["zbynek"], acct)

    def test_no_marek_key_where_the_owner_has_no_tab(self):
        # Review round 1: the key grant follows the TAB (owner: "same tabs"),
        # never a bare owner session on an account no dashboard shows.
        for acct in ("camera-box", "nlvpn", "resolume"):
            self.assertNotIn(acct, OWNER_TABS)
            self.assertNotIn("marek", bootstrap.account_spec(acct)["webterm_sessions"], acct)

    def test_sn_accounts_render_the_marek_forced_line(self):
        blob = wo.WEBTERM_CONTROLLER_LANE_PUBKEYS["marek"].split()[1]
        for acct in ("sn-patrik", "sn-david"):
            lines = bootstrap.desired_keys_for_service_account(acct)
            self.assertTrue([ln for ln in lines if blob in ln
                             and ln.startswith("restrict,")], acct)

    def test_the_pass_copies_and_keeps_an_explicit_entry(self):
        declared = {
            "a": {"webterm_sessions": {"zbynek": {"preferred": "a"}}},
            "b": {"webterm_sessions": {"zbynek": {"preferred": "b"},
                                       "marek": {"preferred": "own"}}},
            "c": {"webterm_sessions": {"david": {"preferred": "c"}}},
            "d": {},
        }
        with mock.patch.object(p, "zbynek_inventory", lambda: [
                {"id": a, "user": a} for a in ("a", "b", "c", "d")]):
            policy.add_derived_webterm_sessions(declared)
        self.assertEqual(declared["a"]["webterm_sessions"]["marek"], {"preferred": "a"})
        self.assertIsNot(declared["a"]["webterm_sessions"]["marek"],
                         declared["a"]["webterm_sessions"]["zbynek"])
        self.assertEqual(declared["b"]["webterm_sessions"]["marek"], {"preferred": "own"})
        self.assertNotIn("marek", declared["c"]["webterm_sessions"])
        self.assertEqual(declared["d"], {})

    def test_the_pass_skips_an_account_without_an_owner_tab(self):
        declared = {"x": {"webterm_sessions": {"zbynek": {"preferred": "x"}}}}
        with mock.patch.object(p, "zbynek_inventory", lambda: []):
            policy.add_derived_webterm_sessions(declared)
        self.assertEqual(set(declared["x"]["webterm_sessions"]), {"zbynek"})


if __name__ == "__main__":
    unittest.main()
