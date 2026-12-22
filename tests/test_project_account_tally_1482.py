"""#1482 (owner ROZHODNUTÉ 14.12.2026): a brand-new project `tally` -- the camera tally
lights (ESP firmware + the strih service), split out of camera-box (camera-box#1599)
-- gets its own project account on dev1, declared PENDING before its root bootstrap
(the #1411/#1458 rig + blinderkitten shape, tests/test_project_accounts_1411_1458.py).

The whole step-1 declaration of `skills/onboard-project/new-project-account.md`
lands now: the SERVICE_ACCOUNTS row, a pending REMOTE_HOSTS row, a fixed drop port,
the registry row (born on the account; an AV rig service, so `domain: av-rig`,
#1448), the owner tab, and three peer links: airuleset (infra), camera-box (pins and
installs tally releases on the boxes) and dcontroller (the rig layouts + the lamps
on its map). Every consumer drops a pending account: `mint --all`, the CI secret
sync, the peer root leg (`accounts_for_host`) and the webterm inventory
(`without_unreachable`, #1341). The flip later only changes `pending` and the
live-account pins."""
import io
import json
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

import cli_account_bootstrap as bootstrap
import cli_accounts
import cli_drop_lanes as drop
import cli_fleet
import cli_peer_channel as cpc
import cli_project_ci_sync as ci_sync
import cli_project_gh_token as pgt
import cli_webterm as w
import cli_webterm_profiles as profiles

ROOT = Path(__file__).resolve().parent.parent
ACCT = "tally"
PORT = 8928
INFRA_TOPIC = ("airuleset infra: accounts, permissions, peer links, tooling. Ask or "
               "report here; airuleset decides and a ticket alone wakes no session")
TOPICS = {
    "airuleset|tally": INFRA_TOPIC,
    "camera-box|tally": (
        "tally releases and their install on the boxes: camera-box pins a tally "
        "release and installs firmware and the strih service on the rig "
        "(camera-box#1599); tally develops them"),
    "dcontroller|tally": (
        "the rig layouts that decide which OBS input is which camera number, and the "
        "lamps on dcontroller's map (dcontroller#202); dcontroller owns the layouts, "
        "tally the lamps"),
}


def _json(name):
    return json.loads((ROOT / name).read_text(encoding="utf-8"))


class TestTallyAccountPending(unittest.TestCase):
    def test_declaration_is_valid_on_dev1_without_sudo_or_grants(self):
        spec = bootstrap.account_spec(ACCT)
        self.assertEqual(bootstrap.validate_account(ACCT, spec), [])
        self.assertIs(spec["sudo"], False)
        self.assertEqual(spec["host"], "dev1")
        self.assertEqual(spec["repo"], "zbynekdrlik/tally")   # private
        self.assertIs(spec["github_app"], True)
        self.assertEqual(spec["repo_secrets"], [])   # else verify FAILs secret-sync
        self.assertEqual(spec["secrets"], [])
        self.assertEqual(spec["tools"], [])   # arduino-cli runs in GitHub CI only
        self.assertEqual(spec["project_dir"], "devel/tally")
        self.assertEqual(spec["tmux_session"], "tally")
        self.assertNotIn("docker", spec.get("groups", []))
        for grant in ("devices", "rtprio", "userns", "system_packages",
                      "sudo_commands", "extra_repos"):
            self.assertFalse(spec.get(grant), grant)

    def test_pending_full_authority_fleet_entry(self):
        (entry,) = [h for h in cli_fleet.REMOTE_HOSTS if h.get("user") == ACCT]
        self.assertEqual(entry["name"], "tally@dev1")
        self.assertEqual(entry["host"], "100.104.8.125")
        self.assertIs(entry["pending"], False)   # live 14.12.2026 (root bootstrap rc 0)
        self.assertFalse(bootstrap.is_pending(ACCT))
        self.assertIn(ACCT, cli_fleet.FULL_AUTHORITY_USERS)
        self.assertNotIn(ACCT, cli_fleet.AUTHORITY_BY_USER)
        self.assertIn(ACCT, pgt.github_app_accounts())
        self.assertNotIn((ACCT, "100.104.8.125"), cli_fleet.unreachable_accounts())

    def test_unattended_paths_skip_it_while_pending(self):
        # live since 14.12.; the pending path stays covered by re-marking it pending
        pend = [dict(h, pending=True) if h.get("user") == ACCT else h for h in cli_fleet.REMOTE_HOSTS]
        patcher = mock.patch.object(cli_fleet, "REMOTE_HOSTS", pend)
        patcher.start()
        self.addCleanup(patcher.stop)
        out = io.StringIO()
        with mock.patch.object(pgt, "mint_account", return_value=0) as m, \
                mock.patch.object(ci_sync, "run_after_mint", return_value=0), \
                redirect_stdout(out):
            rc = pgt.cmd_project_gh_token(mock.Mock(
                action="mint", account=None, all=True, dry_run=False, key=None))
        with mock.patch.object(ci_sync, "sync_account", return_value=0) as s:
            ci_sync.sync_all(run=lambda *a, **k: None)
        self.assertEqual(rc, 0)
        self.assertNotIn(ACCT, [c.args[0] for c in m.call_args_list])
        self.assertIn("project-gh-token: tally: SKIPPED — pending", out.getvalue())
        self.assertNotIn(ACCT, [c.args[0] for c in s.call_args_list])
        self.assertNotIn(ACCT, cpc.accounts_for_host("dev1"))

    def test_drop_port_is_fixed_unique_and_not_reserved(self):
        # 8928: the next after blinderkitten's 8927 in 8870-8929. That it is FREE on
        # dev1 is a live fact to check (ss -Hltn) before the flip, not tested here.
        self.assertEqual(drop._GENERATED_DROP_PORTS[("dev1", ACCT)], PORT)
        self.assertEqual(list(drop._GENERATED_DROP_PORTS.values()).count(PORT), 1)
        self.assertNotIn(PORT, drop._RESERVED_PORTS)
        self.assertTrue(8870 <= PORT <= 8929)

    def test_registry_row_is_born_on_the_account(self):
        reg = _json("projects-registry.json")
        (row,) = [r for r in reg if r["name"] == ACCT]
        self.assertEqual(row, {
            "name": "tally", "host": "dev1", "path": "/home/tally/devel/tally",
            "branch_model": "2-branch", "default_branch": "main", "work_branch": "dev",
            "overrides": [], "onboarded": None, "account": "tally", "stack": "house",
            "domain": "av-rig"})   # #1448: the strih service runs on the rig
        self.assertFalse(cli_accounts.is_legacy_account(ACCT))
        self.assertNotIn(ACCT, [r["name"] for r in cli_accounts.legacy_inventory(reg)])

    def test_the_three_owner_named_peer_links(self):
        links = _json("peer-links.json")
        dev1 = links["hosts"]["dev1"]
        pairs = sorted(sorted(p) for p in dev1["links"] if ACCT in p)
        self.assertEqual(pairs, [["airuleset", "tally"], ["camera-box", "tally"],
                                 ["dcontroller", "tally"], ["tally", "vswitcher"]])   # vswitcher: owner 22.12.2026, #1508
        for key, topic in TOPICS.items():
            self.assertEqual(dev1["topics"][key], topic, key)
        self.assertEqual(cpc.validate_links(links, _json("projects-registry.json")), [])

    def test_owner_tab_declared_and_hidden_while_pending(self):
        # Only the owner's session is declared; Marek's is derived from it (#1457).
        tabs = w.WEBTERM_DASHBOARD_TABS["zbynek"]
        session = {"preferred": ACCT, "start_dir_chain": ["devel/tally"]}
        self.assertEqual(bootstrap.account_spec(ACCT)["webterm_sessions"],
                         {"zbynek": session, "marek": session})
        self.assertIn(ACCT, w.WEBTERM_DASHBOARD_TABS["marek"])
        self.assertLess(tabs.index(ACCT), tabs.index("dev1"))
        entry = {e["id"]: e for e in profiles.zbynek_inventory()}[ACCT]
        self.assertEqual((entry["user"], entry["host"], entry["kind"]),
                         (ACCT, "100.104.8.125", "owner"))
        self.assertEqual(entry["start_dir_chain"], ["devel/tally"])
        for human in sorted(set(w.WEBTERM_DASHBOARD_TABS) - {"zbynek", "marek"}):
            self.assertNotIn(ACCT, w.WEBTERM_DASHBOARD_TABS[human])
        for profile in (profiles.OWNER, profiles.MAREK):   # live since 14.12.2026
            shown = {e["id"] for e in w.webterm_inventory(profile)}
            self.assertIn(ACCT, shown, profile)

    def test_the_tab_shows_once_the_account_is_live(self):
        live = [dict(h, pending=False) if h.get("user") == ACCT else h
                for h in cli_fleet.REMOTE_HOSTS]
        with mock.patch.object(cli_fleet, "REMOTE_HOSTS", live):
            for profile in (profiles.OWNER, profiles.MAREK):
                shown = {e["id"] for e in w.webterm_inventory(profile)}
                self.assertIn(ACCT, shown, profile)


if __name__ == "__main__":
    unittest.main()
