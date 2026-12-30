"""#1638 (owner 30.12.2026): Štepán's webterm has ONE tab, the shading project account."""
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import cli_account_bootstrap as bootstrap  # noqa: E402
import cli_cloudflare_dns as dns  # noqa: E402
import cli_drop_gateway as dg  # noqa: E402
import cli_webterm as w  # noqa: E402
import cli_webterm_access as access  # noqa: E402
import cli_webterm_only as wo  # noqa: E402
import cli_webterm_profiles as p  # noqa: E402
import cli_webterm_pwa as pwa  # noqa: E402
import cli_webterm_stepan as stepan  # noqa: E402

ACCT = "shading"


class TheLane(unittest.TestCase):
    def test_one_tab_with_its_own_key(self):
        (e,) = w.webterm_inventory(profile=p.STEPAN)
        self.assertEqual((e["id"], e["user"], e["host"], e["preferred"]), (ACCT, ACCT, p.FOHMIXER_HOST, ACCT))
        self.assertEqual(w.WEBTERM_DASHBOARD_TABS["stepan"], [ACCT])
        self.assertEqual(e["identity"], "~/.secrets/webterm_stepan_ed25519")
        self.assertNotIn("u_tenant", e)

    def test_the_lane_runs_on_its_own_list_never_the_owners(self):
        profile = stepan._spec().profile
        self.assertEqual(profile, p.STEPAN)
        self.assertEqual(stepan._spec().tunnel_hostname, "stepan.newlevel.media")
        for entries in (w.webterm_inventory(profile=profile), p.profile_inventory(profile, p.zbynek_inventory())):
            self.assertEqual([e["id"] for e in entries], [ACCT])
        self.assertEqual(pwa.APP_NAMES[profile], ("Webterm stepan", "stepan"))

    def test_it_is_the_owners_session_not_a_second_claude(self):
        (mine,) = p.stepan_inventory()
        (owners,) = [e for e in p.zbynek_inventory() if e["id"] == ACCT]
        for key in ("host", "user", "preferred", "start_dir_chain"):
            self.assertEqual(mine[key], owners[key], key)

    def test_the_account_writes_the_line_of_that_key(self):
        pub = wo.WEBTERM_CONTROLLER_LANE_PUBKEYS["stepan"]
        (line,) = [ln for ln in bootstrap.render_authorized_keys(ACCT).splitlines() if pub.split()[1] in ln]
        self.assertTrue(line.startswith('restrict,pty,command="P=shading; '), line[:60])
        others = [a for a in bootstrap.SERVICE_ACCOUNTS if a != ACCT
                  and "stepan" in (bootstrap.SERVICE_ACCOUNTS[a].get("webterm_sessions") or {})]
        self.assertEqual(others, [])

    def test_the_address_comes_from_the_private_file(self):
        self.assertEqual(access.WEBTERM_ACCESS_APPS["stepan"]["hostname"], "stepan.newlevel.media")
        self.assertIn('"allowed_emails": private_people("stepan"),\n', Path(access.__file__).read_text(encoding="utf-8"))

    def test_the_name_waits_for_the_login(self):
        (r,) = [r for r in dns.MANAGED_RECORDS if r["name"] == "stepan.newlevel.media"]
        self.assertEqual(r["requires_access_hostname"], r["name"])

    def test_only_the_upload_page_of_that_account_opens(self):
        with mock.patch.dict(access.WEBTERM_ACCESS_APPS["stepan"], allowed_emails=["a@example.org"]):
            mine = [inv for mails, inv in dg._webterm_readers() if "a@example.org" in mails]
        self.assertEqual([[(e["user"], e["host"]) for e in inv] for inv in mine], [[(ACCT, p.FOHMIXER_HOST)]])

    def test_no_port_is_shared_with_another_lane(self):
        import importlib
        ports = []
        for mod in w._HUMAN_TO_MODULE.values():
            m = importlib.import_module(mod)
            ports += [v for k, v in vars(m).items() if k.startswith("WEBTERM_") and k.endswith("_PORT")]
        self.assertIn(7691, ports)
        self.assertEqual(len(ports), len(set(ports)))


if __name__ == "__main__":
    unittest.main()
