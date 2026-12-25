"""#1448 — the av-rig services rule reaches rig checkouts only (owner 7.12.2026:
Odoo, school and every non-rig project must never load it)."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import cli_rig_rules as rr  # noqa: E402

HOST = {"dev1"}


def _row(name, account, path, rig, host="dev1"):
    r = {"name": name, "host": host, "path": path, "account": account}
    if rig:
        r["domain"] = "av-rig"
    return r


class _Tree(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.home = self.tmp / "home"
        self.repo = self.tmp / "airuleset"
        (self.repo / "rules").mkdir(parents=True)
        (self.repo / "rules" / rr.RULE_NAME).write_text("rule\n", encoding="utf-8")

    def checkout(self, rel):
        co = self.home / rel
        (co / ".git" / "info").mkdir(parents=True)
        return co

    def link(self, co):
        return co / ".claude" / "rules" / rr.RULE_NAME

    def sync(self, registry, user="newlevel", host_keys=HOST):
        return rr.sync(user, host_keys, self.home, registry, self.repo)


class TestLinkScope(_Tree):
    def test_shared_account_links_only_the_rig_rows(self):
        cam = self.checkout("devel/camera-box")
        odoo = self.checkout("devel/odoo/odoo-slovnormal")
        tv = self.checkout("devel/slovnormal/tv-manager")
        reg = [_row("camera-box", "newlevel", "~/devel/camera-box", True),
               _row("odoo-slovnormal", "newlevel", "~/devel/odoo/odoo-slovnormal", False),
               _row("tv-manager", "newlevel", "~/devel/slovnormal/tv-manager", False)]
        self.sync(reg)
        self.assertTrue(self.link(cam).is_symlink())
        self.assertEqual(os.readlink(self.link(cam)), str(self.repo / "rules" / rr.RULE_NAME))
        self.assertEqual(self.link(cam).read_text(encoding="utf-8"), "rule\n")
        for co in (odoo, tv):
            self.assertFalse(os.path.lexists(self.link(co)), co)
            self.assertFalse((co / ".claude").exists(), co)

    def test_other_account_and_other_host_rows_are_ignored(self):
        cam = self.checkout("devel/camera-box")
        pres = self.checkout("devel/presenter")
        reg = [_row("camera-box", "dstack", "~/devel/camera-box", True),
               _row("presenter", "newlevel", "~/devel/presenter", True, host="dev2")]
        self.assertEqual(self.sync(reg), [])
        self.assertFalse(os.path.lexists(self.link(cam)))
        self.assertFalse(os.path.lexists(self.link(pres)))

    def test_non_rig_user_gets_nothing(self):
        co = self.checkout("devel/nlch-finances")
        reg = [_row("nlch-finances", "nlch-finances", "~/devel/nlch-finances", False),
               _row("camera-box", "newlevel", "~/devel/camera-box", True)]
        self.assertEqual(self.sync(reg, user="nlch-finances"), [])
        self.assertFalse((co / ".claude").exists())
        self.assertFalse((co / ".git" / "info" / "exclude").exists())

    def test_absolute_path_row_and_missing_checkout(self):
        co = self.checkout("devel/dstack")
        reg = [_row("dstack", "dstack", str(co), True),
               _row("dasio", "dstack", str(self.home / "devel" / "dasio"), True)]
        lines = self.sync(reg, user="dstack")
        self.assertTrue(self.link(co).is_symlink())
        self.assertEqual(len(lines), 1, lines)


class TestReviewFixes(_Tree):
    def test_two_rows_on_one_checkout_rig_wins_and_never_flips(self):
        co = self.checkout("devel/obs")
        reg = [_row("obs", "obs", "~/devel/obs", True),
               _row("obs-alias", "obs", str(co), False)]
        for order in (reg, list(reversed(reg))):
            self.sync(order, user="obs")
            self.assertTrue(self.link(co).is_symlink())

    def test_symlinked_rules_dir_is_refused(self):
        co = self.checkout("devel/obs")
        outside = self.tmp / "outside-rules"
        outside.mkdir()
        (co / ".claude").mkdir()
        (co / ".claude" / "rules").symlink_to(outside)
        lines = self.sync([_row("obs", "obs", "~/devel/obs", True)], user="obs")
        self.assertEqual(list(outside.iterdir()), [])
        self.assertTrue(any("is a symlink" in ln for ln in lines), lines)
        self.assertFalse((co / ".git" / "info" / "exclude").exists())

    def test_lane_worktrees_get_no_link(self):
        co = self.checkout("devel/obs")
        lane = co / ".claude" / "worktrees" / "agent-1"
        lane.mkdir(parents=True)
        (lane / ".git").write_text("gitdir: %s\n" % (co / ".git"), encoding="utf-8")
        self.sync([_row("obs", "obs", "~/devel/obs", True)], user="obs")
        self.assertFalse(os.path.lexists(self.link(lane)))

    def test_another_accounts_airuleset_link_counts_for_governance_only(self):
        co = self.checkout("devel/obs")
        self.link(co).parent.mkdir(parents=True)
        self.link(co).symlink_to("/home/other/devel/airuleset/rules/" + rr.RULE_NAME)
        self.assertTrue(rr.is_install_link(self.link(co), self.repo))
        self.assertFalse(rr.is_managed_link(self.link(co), self.repo))
        self.sync([_row("obs", "obs", "~/devel/obs", False)], user="obs")
        self.assertTrue(os.path.lexists(self.link(co)))  # install never removes it

    def test_real_host_keys_split_newlevel_on_dev1_and_dev2(self):
        reg_rows = [_row("camera-box", "newlevel", "~/devel/camera-box", True),
                    _row("odoo-slovnormal", "newlevel", "~/devel/odoo/odoo-slovnormal", False),
                    _row("presenter", "newlevel", "~/devel/presenter", True, host="dev2")]
        reg = self.tmp / "r.json"
        reg.write_text(json.dumps(reg_rows), encoding="utf-8")
        cam = self.checkout("devel/camera-box")
        odoo = self.checkout("devel/odoo/odoo-slovnormal")
        pres = self.checkout("devel/presenter")
        import watchdog.checkout_freshness as cf
        with mock.patch.object(cf.socket, "gethostname", return_value="dev1.lan"):
            rr.maybe_link_rig_rules(user="newlevel", home=str(self.home),
                                    registry_path=reg, repo_dir=self.repo)
        self.assertTrue(self.link(cam).is_symlink())
        self.assertFalse(os.path.lexists(self.link(odoo)))
        self.assertFalse(os.path.lexists(self.link(pres)))
        with mock.patch.object(cf.socket, "gethostname", return_value="dev2"):
            rr.maybe_link_rig_rules(user="newlevel", home=str(self.home),
                                    registry_path=reg, repo_dir=self.repo)
        self.assertTrue(self.link(pres).is_symlink())
        self.assertFalse(os.path.lexists(self.link(odoo)))


class TestExclude(_Tree):
    def test_exclude_line_added_once_and_kept_with_existing_text(self):
        co = self.checkout("devel/camera-box")
        exclude = co / ".git" / "info" / "exclude"
        exclude.write_text("# git ls-files --others\n*.swp", encoding="utf-8")
        reg = [_row("camera-box", "newlevel", "~/devel/camera-box", True)]
        self.sync(reg)
        self.sync(reg)
        lines = exclude.read_text(encoding="utf-8").splitlines()
        self.assertEqual(lines, ["# git ls-files --others", "*.swp", rr.EXCLUDE_LINE])

    def test_linked_worktree_uses_the_common_info_dir(self):
        main = self.checkout("devel/main-co")
        wt = self.home / "devel" / "wt"
        wt.mkdir(parents=True)
        admin = main / ".git" / "worktrees" / "wt"
        admin.mkdir(parents=True)
        (admin / "commondir").write_text("../..\n", encoding="utf-8")
        (wt / ".git").write_text("gitdir: %s\n" % admin, encoding="utf-8")
        reg = [_row("vstack", "vstack", str(wt), True)]
        self.sync(reg, user="vstack")
        text = (main / ".git" / "info" / "exclude").read_text(encoding="utf-8")
        self.assertIn(rr.EXCLUDE_LINE, text.splitlines())


class TestUnlinkAndForeign(_Tree):
    def test_unlinked_when_the_row_leaves_the_rig_set(self):
        co = self.checkout("devel/obs")
        reg = [_row("obs", "obs", "~/devel/obs", True)]
        self.sync(reg, user="obs")
        self.assertTrue(self.link(co).is_symlink())
        reg[0].pop("domain")
        lines = self.sync(reg, user="obs")
        self.assertFalse(os.path.lexists(self.link(co)))
        self.assertTrue(any("Unlinked" in ln for ln in lines), lines)

    def test_dangling_managed_link_is_replaced(self):
        co = self.checkout("devel/obs")
        self.link(co).parent.mkdir(parents=True)
        self.link(co).symlink_to(self.repo / "rules" / "old-name.md")
        self.sync([_row("obs", "obs", "~/devel/obs", True)], user="obs")
        self.assertEqual(os.readlink(self.link(co)), str(self.repo / "rules" / rr.RULE_NAME))

    def test_regular_file_is_never_overwritten_or_removed(self):
        co = self.checkout("devel/obs")
        self.link(co).parent.mkdir(parents=True)
        self.link(co).write_text("project's own\n", encoding="utf-8")
        for rig in (True, False):
            lines = self.sync([_row("obs", "obs", "~/devel/obs", rig)], user="obs")
            self.assertEqual(self.link(co).read_text(encoding="utf-8"), "project's own\n")
            self.assertFalse(self.link(co).is_symlink())
        lines = self.sync([_row("obs", "obs", "~/devel/obs", True)], user="obs")
        self.assertTrue(any("WARN" in ln and "regular file" in ln for ln in lines), lines)

    def test_foreign_symlink_is_never_touched(self):
        co = self.checkout("devel/obs")
        other = self.tmp / "elsewhere.md"
        other.write_text("x", encoding="utf-8")
        self.link(co).parent.mkdir(parents=True)
        self.link(co).symlink_to(other)
        for rig in (True, False):
            lines = self.sync([_row("obs", "obs", "~/devel/obs", rig)], user="obs")
            self.assertEqual(os.readlink(self.link(co)), str(other))
        lines = self.sync([_row("obs", "obs", "~/devel/obs", True)], user="obs")
        self.assertTrue(any("foreign symlink" in ln for ln in lines), lines)

    def test_one_broken_checkout_does_not_stop_the_others(self):
        bad = self.home / "devel" / "bad"
        bad.mkdir(parents=True)
        (bad / ".git").write_text("not a pointer\n", encoding="utf-8")
        good = self.checkout("devel/good")
        lines = self.sync([_row("bad", "x", str(bad), True),
                           _row("good", "x", str(good), True)], user="x")
        self.assertTrue(self.link(good).is_symlink())
        self.assertTrue(any("WARN" in ln and "bad" in ln for ln in lines), lines)


class TestInstallStep(_Tree):
    def test_install_step_never_raises_and_reports_loudly(self):
        err = []
        with mock.patch.object(rr, "_load_registry", side_effect=ValueError("boom")), \
                mock.patch("sys.stderr") as se:
            se.write.side_effect = err.append
            rr.maybe_link_rig_rules(user="x", host_keys=HOST, home=str(self.home),
                                    registry_path=self.tmp / "r.json", repo_dir=self.repo)
        self.assertIn("boom", "".join(err))

    def test_install_step_reads_the_registry_file(self):
        co = self.checkout("devel/camera-box")
        reg = self.tmp / "r.json"
        reg.write_text(json.dumps([_row("camera-box", "newlevel", "~/devel/camera-box", True)]),
                       encoding="utf-8")
        rr.maybe_link_rig_rules(user="newlevel", host_keys=HOST, home=str(self.home),
                                registry_path=reg, repo_dir=self.repo)
        self.assertTrue(self.link(co).is_symlink())

    def test_install_step_is_inert_under_pytest_without_injected_home(self):
        with mock.patch.dict(os.environ, {"PYTEST_CURRENT_TEST": "x"}), \
                mock.patch.object(rr, "sync") as s:
            rr.maybe_link_rig_rules()
        s.assert_not_called()

    def test_cmd_install_calls_the_step(self):
        import inspect

        import airuleset
        self.assertIn("maybe_link_rig_rules()", inspect.getsource(airuleset.cmd_install))


class TestRegistryAndRule(unittest.TestCase):
    RIG = {"camera-box", "presenter", "dcontroller", "dstack", "dasio", "dsync", "vstack",
           "obs", "fohmixer", "iemmixer", "reaperiem", "songplayer", "restreamer", "shading",
           "intercom", "wall-bridge", "wall-songs", "companion-updater",
           "tally",   # #1482: the camera tally lamps + the strih service (owner 14.12.2026)
           "autofocus",   # #1495: camera autofocus (owner 18.12.2026)
           "dfb",   # #1496: live PA feedback removal (owner 18.12.2026)
           "resolume",   # #1187: the Arena PCs of the church
           "nstack",   # #1542: the own library for network video (owner 23.12.2026)
           "smixer",   # #1548: the stream mixer in place of Ableton on mbc (owner 24.12.2026)
           "astack",   # #1568: shared parts for sound, plug-ins are tried on the rig's computers
           "vswitcher"}   # #1508: replaces OBS on the strih (owner 22.12.2026)

    def test_registry_rig_set_is_exactly_the_declared_one(self):
        rows = json.loads((ROOT / "projects-registry.json").read_text(encoding="utf-8"))
        rig = {r["name"] for r in rows if r.get("domain") == rr.DOMAIN}
        self.assertEqual(rig, self.RIG)
        for r in rows:
            self.assertIn(r.get("domain"), (None, rr.DOMAIN), r["name"])
        for name in ("odoo-slovnormal", "odoo-erp", "tuke", "nlch-finances", "tv-manager"):
            self.assertNotIn(name, rig)

    def test_rule_is_not_in_the_universal_profile(self):
        text = (ROOT / "profiles" / "universal.profile").read_text(encoding="utf-8")
        self.assertNotIn(rr.RULE_NAME, text)

    def test_rule_states_the_contract(self):
        text = rr.rule_source(ROOT).read_text(encoding="utf-8")
        self.assertTrue(text.startswith("---\npaths:"))
        # #1484 (owner 14.12.2026): dcontroller defines the contract; the rule points at its
        # one published text instead of duplicating it
        for token in ("dcontroller/blob/main/docs/rig-service-contract.md",
                      "Its fields are described only there", "new or existing",
                      "The contract is a minimum; a service keeps its full API",
                      "rules/dante-naming.md", "logs who made it and the value before and after",
                      "when its session is live", "Do not make your own format"):
            self.assertIn(token, text)
        # no field-level copy that would drift from dcontroller's versioned text
        for field in ("/api/", "contract: ", "If-Match"):
            self.assertNotIn(field, text)
        self.assertLess(len(text.encode("utf-8")), 2200)

    def test_reonboard_keeps_the_domain(self):
        import cli_onboard
        with mock.patch.object(cli_onboard, "detect_branch_model", return_value={
                "branch_model": "2-branch", "default_branch": "main", "work_branch": "dev"}):
            kept = cli_onboard.build_registry_entry(
                "~/devel/obs", "/home/obs/devel/obs", "dev1", "obs", [],
                {"host": "dev1", "domain": "av-rig", "account": "obs"}, account="obs")
            fresh = cli_onboard.build_registry_entry(
                "~/devel/x", "/home/x/devel/x", "dev1", "x", [], None, account="x")
        self.assertEqual(kept["domain"], "av-rig")
        self.assertNotIn("domain", fresh)


class TestGovernanceSkipsTheManagedLink(_Tree):
    def test_managed_link_is_not_a_project_rule(self):
        co = self.checkout("devel/obs")
        rr.link_one(co, self.repo)
        self.assertTrue(rr.is_managed_link(self.link(co), self.repo))
        other = self.tmp / "x.md"
        other.write_text("x", encoding="utf-8")
        foreign = co / ".claude" / "rules" / "foreign.md"
        foreign.symlink_to(other)
        self.assertFalse(rr.is_managed_link(foreign, self.repo))
        self.assertFalse(rr.is_managed_link(other, self.repo))

    def test_governance_scan_skips_only_the_managed_link(self):
        import cli_mdreview_audit as a
        co = self.checkout("devel/obs")
        rr.link_one(co)  # the real repo's rule, as install links it
        (co / ".claude" / "rules" / "own.md").write_text(
            "---\npaths: ['x/**']\n---\nbody\n", encoding="utf-8")
        tg = a.target_governance(co, git_fn=lambda *_: ("", "", ""))
        names = [it["name"] for it in tg["items"] if it["kind"] == "rule"]
        self.assertEqual(names, ["own.md"])


if __name__ == "__main__":
    unittest.main()
