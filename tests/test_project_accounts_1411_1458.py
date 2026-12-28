"""#1411 + #1458 (owner ROZHODNUTÉ 8.12.2026): two brand-new projects get their own
project accounts on dev1, declared PENDING before their root bootstrap (#1267).
`rig` was retired 21.12.2026 (the rig went to dcontroller, see
`test_rig_retired_1411.py`); only `blinderkitten` stays declared here:

  * `rig` -- SNV + PP rig orchestration split out of camera-box (an AV rig
    project, so its registry row carries `domain: av-rig`, #1448);
  * `blinderkitten` -- the owner's new project (`newlevel@dev1:~/devel/
    blinderkitten` is an EMPTY folder: no migration, nothing to move but the
    folder itself, after go-live).

Unlike the wall-songs pending shape (ac7fd126) the whole step-1 declaration of
`skills/onboard-project/new-project-account.md` lands now: the registry row
(born on the account, never newlevel), the `airuleset|<acct>` peer link and the
owner tab. Every consumer already drops a pending account: `mint --all`, the CI
secret sync, the peer root leg (`accounts_for_host`) and the webterm inventory
(`without_unreachable`, #1341). The flip then only changes `pending` and the
live-account pins. rig's links to the other rig projects are the next step of
#1411 (with camera-box) and are deliberately absent here."""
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
ACCTS = {"blinderkitten": 8927}
INFRA_TOPIC = ("airuleset infra: accounts, permissions, peer links, tooling. Ask or "
               "report here; airuleset decides and a ticket alone wakes no session")


def _json(name):
    return json.loads((ROOT / name).read_text(encoding="utf-8"))


class TestNewProjectAccountsPending(unittest.TestCase):
    def test_declarations_are_valid_on_dev1_without_sudo_or_grants(self):
        for acct in ACCTS:
            with self.subTest(acct=acct):
                spec = bootstrap.account_spec(acct)
                self.assertEqual(bootstrap.validate_account(acct, spec), [])
                self.assertIs(spec["sudo"], False)
                self.assertEqual(spec["host"], "dev1")
                self.assertEqual(spec["repo"], "zbynekdrlik/%s" % acct)   # private
                self.assertIs(spec["github_app"], True)
                self.assertEqual(spec["repo_secrets"], [])   # else verify FAILs secret-sync
                self.assertEqual(spec["secrets"], [])
                self.assertEqual(spec["tools"], [])   # empty repo: the baseline only
                self.assertEqual(spec["project_dir"], "devel/%s" % acct)
                self.assertEqual(spec["tmux_session"], acct)
                self.assertNotIn("docker", spec.get("groups", []))
                for grant in ("devices", "rtprio", "userns", "system_packages",
                              "sudo_commands", "extra_repos"):
                    self.assertFalse(spec.get(grant), grant)

    def test_pending_full_authority_fleet_entries(self):
        for acct in ACCTS:
            with self.subTest(acct=acct):
                (entry,) = [h for h in cli_fleet.REMOTE_HOSTS if h.get("user") == acct]
                self.assertEqual(entry["name"], "%s@dev1" % acct)
                self.assertEqual(entry["host"], "100.104.8.125")
                self.assertIs(entry["pending"], False)   # live 8.12.2026 (root bootstrap rc 0)
                self.assertFalse(bootstrap.is_pending(acct))
                self.assertIn(acct, cli_fleet.FULL_AUTHORITY_USERS)
                self.assertNotIn(acct, cli_fleet.AUTHORITY_BY_USER)
                self.assertIn(acct, pgt.github_app_accounts())
                self.assertNotIn((acct, "100.104.8.125"), cli_fleet.unreachable_accounts())

    def test_unattended_paths_skip_them_while_pending(self):
        # live since 8.12.; the pending path stays covered by re-marking them pending
        pend = [dict(h, pending=True) if h.get("user") in ACCTS else h for h in cli_fleet.REMOTE_HOSTS]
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
        minted = [c.args[0] for c in m.call_args_list]
        synced = [c.args[0] for c in s.call_args_list]
        root_leg = cpc.accounts_for_host("dev1")
        for acct in ACCTS:
            with self.subTest(acct=acct):
                self.assertNotIn(acct, minted)
                self.assertIn("project-gh-token: %s: SKIPPED — pending" % acct, out.getvalue())
                self.assertNotIn(acct, synced)
                self.assertNotIn(acct, root_leg)

    def test_drop_ports_are_fixed_unique_and_not_reserved(self):
        # 8926/8927: the next two after remoteos-mcp's 8925 in 8870-8929. That they
        # are FREE on dev1 is a live fact (ss -Hltn 8.12.2026), not tested here.
        for acct, port in ACCTS.items():
            with self.subTest(acct=acct):
                self.assertEqual(drop._GENERATED_DROP_PORTS[("dev1", acct)], port)
                self.assertEqual(list(drop._GENERATED_DROP_PORTS.values()).count(port), 1)
                self.assertNotIn(port, drop._RESERVED_PORTS)
                self.assertTrue(8870 <= port <= 8929)

    def test_registry_rows_are_born_on_the_accounts(self):
        reg = _json("projects-registry.json")
        for acct in ACCTS:
            with self.subTest(acct=acct):
                (row,) = [r for r in reg if r["name"] == acct]
                want = {"name": acct, "host": "dev1",
                        "path": "/home/%s/devel/%s" % (acct, acct),
                        "branch_model": "2-branch", "default_branch": "main",
                        "work_branch": "dev", "overrides": [], "onboarded": None,
                        "account": acct, "stack": "house"}
                self.assertEqual(row, want)
                self.assertFalse(cli_accounts.is_legacy_account(acct))
                self.assertNotIn(acct, [r["name"] for r in cli_accounts.legacy_inventory(reg)])

    def test_the_named_peer_links(self):
        links = _json("peer-links.json")
        dev1 = links["hosts"]["dev1"]
        for acct in ACCTS:
            with self.subTest(acct=acct):
                pairs = sorted(sorted(p) for p in dev1["links"] if acct in p)
                self.assertEqual(pairs, [["airuleset", acct], [acct, "shading"], [acct, "wall-songs"]])   # owner 28.12.2026, #1612
                self.assertEqual(dev1["topics"]["airuleset|%s" % acct], INFRA_TOPIC)
        self.assertEqual(cpc.validate_links(links, _json("projects-registry.json")), [])

    def test_owner_tab_declared_and_hidden_while_pending(self):
        # Only the owner's session is declared; Marek's is derived from it (#1457).
        tabs = w.WEBTERM_DASHBOARD_TABS["zbynek"]
        raw = {e["id"]: e for e in profiles.zbynek_inventory()}
        for acct in ACCTS:
            with self.subTest(acct=acct):
                session = {"preferred": acct, "start_dir_chain": ["devel/%s" % acct]}
                self.assertEqual(bootstrap.account_spec(acct)["webterm_sessions"],
                                 {"zbynek": session, "marek": session})
                self.assertIn(acct, w.WEBTERM_DASHBOARD_TABS["marek"])
                self.assertLess(tabs.index(acct), tabs.index("dev1"))
                entry = raw[acct]
                self.assertEqual((entry["user"], entry["host"], entry["kind"]),
                                 (acct, "100.104.8.125", "owner"))
                self.assertEqual(entry["start_dir_chain"], ["devel/%s" % acct])
                for human in sorted(set(w.WEBTERM_DASHBOARD_TABS) - {"zbynek", "marek"}):
                    self.assertNotIn(acct, w.WEBTERM_DASHBOARD_TABS[human])
        for profile in (profiles.OWNER, profiles.MAREK):   # live since 8.12.2026
            shown = {e["id"] for e in w.webterm_inventory(profile)}
            self.assertEqual(set(ACCTS) & shown, set(ACCTS), profile)

    def test_the_tab_shows_once_the_account_is_live(self):
        live = [dict(h, pending=False) if h.get("user") in ACCTS else h
                for h in cli_fleet.REMOTE_HOSTS]
        with mock.patch.object(cli_fleet, "REMOTE_HOSTS", live):
            for profile in (profiles.OWNER, profiles.MAREK):
                shown = {e["id"] for e in w.webterm_inventory(profile)}
                self.assertEqual(set(ACCTS) & shown, set(ACCTS), profile)


if __name__ == "__main__":
    unittest.main()
