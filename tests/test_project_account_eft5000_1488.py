"""#1488 (owner 16.12.2026): eft5000 (the fiscal terminal system, code in GitLab,
not GitHub) leaves the shared `newlevel` account on dev1 for its own project
account. Declared pending 16.12., live the same day after the root bootstrap
(uid 1031), the copy of ~/varos and transfer-session. Repo-less on GitHub
(#1394): its App token is issues-only (airuleset)."""
import json
import unittest
from pathlib import Path

import cli_account_bootstrap as bootstrap
import cli_drop_lanes as drop
import cli_fleet
import cli_peer_channel as cpc
import cli_project_gh_token as pgt
import cli_webterm as w
import cli_webterm_profiles as profiles

ROOT = Path(__file__).resolve().parent.parent
ACCT = "eft5000"


def _json(name):
    return json.loads((ROOT / name).read_text(encoding="utf-8"))


class TestEft5000AccountPending(unittest.TestCase):
    def setUp(self):
        self.spec = bootstrap.account_spec(ACCT)

    def test_declaration_is_valid_repo_less_on_dev1_without_sudo(self):
        self.assertEqual(bootstrap.validate_account(ACCT, self.spec), [])
        self.assertIs(self.spec["sudo"], False)
        self.assertEqual(self.spec["host"], "dev1")
        self.assertIs(self.spec["repo_less"], True)     # GitLab code, no GitHub repo
        self.assertIs(self.spec["github_app"], True)
        self.assertNotIn("repo", self.spec)
        self.assertEqual(self.spec["project_dir"], "devel/varos/eft5000")
        self.assertEqual(self.spec["tmux_session"], "eft5000")
        for grant in ("devices", "rtprio", "userns", "system_packages", "sudo_commands"):
            self.assertFalse(self.spec.get(grant), grant)

    def test_secret_inventory_is_the_gitlab_token(self):
        # The store entry the project's GitLab API notes name; the git
        # credentials themselves ride the copied tree and ~/.git-credentials.
        # The three API tokens lived only in newlevel's settings.json env and were
        # missed at the cutover (the eft5000 session lost ClickUp + GitLab API).
        self.assertEqual(self.spec["secrets"], ["gitlab_token", "clickup_api_token",
                                                "gitlab_api_token", "gitlab_com_token",
                                                "gh_gist_token"])   # owner 16.12.: customer changelog gist

    def test_fleet_entry_is_live_full_authority(self):
        (entry,) = [h for h in cli_fleet.REMOTE_HOSTS if h.get("user") == ACCT]
        self.assertEqual(entry["name"], "eft5000@dev1")
        self.assertEqual(entry["host"], "100.104.8.125")
        self.assertIs(entry["pending"], False)   # live 16.12.2026
        self.assertFalse(bootstrap.is_pending(ACCT))
        self.assertIn(ACCT, cli_fleet.FULL_AUTHORITY_USERS)
        self.assertIn(ACCT, pgt.github_app_accounts())

    def test_owner_tab_and_the_derived_marek_tab(self):
        # Declared for zbynek only; #1457 derives marek's tab and session from it.
        raw = bootstrap.SERVICE_ACCOUNTS[ACCT]["webterm_sessions"]
        one = {"preferred": ACCT, "start_dir_chain": ["devel/varos/eft5000"]}
        self.assertEqual(raw, {"zbynek": one, "marek": one})
        for human, tabs in w.WEBTERM_DASHBOARD_TABS.items():
            (self.assertIn if human in ("zbynek", "marek") else self.assertNotIn)(ACCT, tabs, human)
        for profile in (profiles.OWNER, profiles.MAREK):
            self.assertIn(ACCT, {e["id"] for e in w.webterm_inventory(profile)}, profile)

    def test_drop_port_is_fixed_and_free(self):
        # 8929: the next fixed port; `ss -Hltn` on dev1 16.12. shows only 8918 in 89xx.
        self.assertEqual(drop._GENERATED_DROP_PORTS[("dev1", ACCT)], 8929)
        self.assertEqual(list(drop._GENERATED_DROP_PORTS.values()).count(8929), 1)
        self.assertNotIn(8929, drop._RESERVED_PORTS)

    def test_the_drop_range_keeps_room_for_the_next_accounts(self):
        # Review 16.12. asked whether 8929 (= DROP_PORT_MAX) left the range empty: it
        # does not (10 free on 16.12.); this keeps the next-free fallback alive.
        import cli_drop_gateway as dg
        used = ({lane.port for lane in dg.DROP_LANES.values()}
                | set(drop._GENERATED_DROP_PORTS.values()) | drop._RESERVED_PORTS)
        free = [p for p in range(dg.DROP_PORT_BASE, dg.DROP_PORT_MAX + 1) if p not in used]
        self.assertGreaterEqual(len(free), 5)

    def test_registry_row_and_the_airuleset_link(self):
        (row,) = [r for r in _json("projects-registry.json") if r["name"] == ACCT]
        self.assertEqual((row["account"], row["path"], row["host"], row["overrides"]),
                         (ACCT, "/home/eft5000/devel/varos/eft5000", "dev1", ["no-git"]))
        links = _json("peer-links.json")["hosts"]["dev1"]
        self.assertEqual(sorted(sorted(p) for p in links["links"] if ACCT in p), [["airuleset", ACCT]])
        self.assertIn("airuleset|eft5000", links["topics"])
        self.assertEqual(cpc.validate_links(_json("peer-links.json"),
                                            _json("projects-registry.json")), [])
        self.assertIn(ACCT, cpc.accounts_for_host("dev1"))


if __name__ == "__main__":
    unittest.main()
