"""#1659: the collector of "this project waits for the owner" must be able to log in.

It used the tab's own key, which may only attach a terminal, so 49 of the owner's 59
projects never had a mark. The key that can read stands in one place, for every mode.
"""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import cli_webterm as w  # noqa: E402
import cli_webterm_profiles as p  # noqa: E402

READS = p.ZBYNEK_COLLECT_IDENTITY.rsplit("/", 1)[1]


def _collect(argv):
    """The ssh commands one collector run starts, and the map it writes."""
    asked = []

    def run(cmd, **_):
        asked.append(cmd)
        return mock.Mock(returncode=0, stdout="3\n")
    with tempfile.TemporaryDirectory() as d, \
            mock.patch.object(w.subprocess, "run", run), \
            mock.patch.object(w.cli_webterm_waits, "waiting", return_value=3), \
            mock.patch.object(w, "WEBTERM_U_STATUS_PATH", Path(d) / "u.json"), \
            mock.patch.object(w, "webterm_lane_u_status_path", lambda _: Path(d) / "u.json"), \
            mock.patch("cli_remote.host_key_check_opts", return_value=[]):
        w.cmd_webterm_u_collect(argv)
        return asked, json.loads((Path(d) / "u.json").read_text())["u"]


class TestCollectorKey(unittest.TestCase):
    def test_every_project_of_the_owner_is_read_with_a_key_that_can_read(self):
        asked, u = _collect([])
        tabs = w._owner_u_entries()
        self.assertEqual(len(u), len(tabs))
        self.assertEqual(len(asked), len([e for e in tabs if not e.get("local")]))
        for cmd in asked:
            self.assertTrue(cmd[cmd.index("-i") + 1].endswith(READS), cmd[-2])

    def test_a_lane_reads_its_own_accounts_and_no_others(self):
        asked, u = _collect(["--lane", p.DAVID])
        own = p.u_tenant_entries(p.DAVID)
        self.assertEqual(sorted(u), sorted(e["id"] for e in own))
        for cmd in asked:
            self.assertTrue(cmd[cmd.index("-i") + 1].endswith(READS), cmd[-2])

    def test_a_tab_still_opens_with_its_own_key(self):
        for e in p.zbynek_inventory():
            if not e.get("local"):
                self.assertEqual(e["identity"], p.WEBTERM_ZBYNEK_IDENTITY, e["id"])
                self.assertNotIn("collect_identity", e)


if __name__ == "__main__":
    unittest.main()
