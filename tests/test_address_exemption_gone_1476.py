"""#1476: no page of ours is opened without a login because of the address it is asked from.

The rig's own network answers the names itself (#1414). What once copied the two churches' public
addresses into Cloudflare is gone from the code, and install takes its timer off the controller.
"""
import inspect
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import airuleset                             # noqa: E402

UNITS = ("venue-bypass-sync.timer", "venue-bypass-sync.service")
HISTORY = ("docs/", ".claude/rules-reference/", "tests/size_ratchet.json")
NAMES = "venue-bypass|venue_bypass|VENUE_BYPASS|BYPASS_POLICY_NAME"
MAY_NAME_IT = {"cli_retired_units.py", "tests/test_address_exemption_gone_1476.py"}


class TestTheExemptionIsGone(unittest.TestCase):

    def test_no_live_file_names_it(self):
        out = subprocess.run(["git", "grep", "-lE", NAMES], cwd=str(ROOT), capture_output=True, text=True).stdout
        self.assertEqual({f for f in out.split() if not f.startswith(HISTORY)} - MAY_NAME_IT, set())

    def test_the_command_and_the_option_are_refused(self):
        for argv in (["venue-bypass-sync"], ["publish-app", "x.newlevel.media", "--venue-bypass"]):
            r = subprocess.run([sys.executable, str(ROOT / "airuleset.py"), *argv], capture_output=True, text=True)
            self.assertEqual(r.returncode, 2, argv)


class TestInstallRemovesTheTimer(unittest.TestCase):

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name) / ".config/systemd/user"
        self.dir.mkdir(parents=True)
        self.home, self.calls = Path(tmp.name), []

    def remove(self, rc=0):
        import cli_retired_units

        def systemctl(args):
            self.calls.append((args, sorted(p.name for p in self.dir.iterdir())))
            return rc, "", "Failed to connect to bus" if rc else ""
        return cli_retired_units.remove_units(home=self.home, systemctl=systemctl)

    def test_the_timer_is_stopped_while_systemd_can_still_read_it(self):
        for name in (*UNITS, "webterm.service"):
            (self.dir / name).write_text("x")
        self.assertIn("venue-bypass-sync.timer", self.remove())
        # reset-failed: a service that failed last stays listed after its file is gone
        self.assertEqual(self.calls, [(["disable", "--now", *UNITS], sorted((*UNITS, "webterm.service"))),
                                      (["daemon-reload"], ["webterm.service"]),
                                      (["reset-failed", *UNITS], ["webterm.service"])])

    def test_a_timer_that_would_not_stop_keeps_its_units(self):
        """Else it would write the exemption back every three minutes with nothing to stop it by."""
        for name in UNITS:
            (self.dir / name).write_text("x")
        self.assertIn("Failed to connect to bus", self.remove(rc=1))
        self.assertEqual(sorted(p.name for p in self.dir.iterdir()), sorted(UNITS))

    def test_an_account_without_it_is_left_alone(self):
        (self.dir / "webterm.service").write_text("x")
        self.assertEqual((self.remove(), self.calls), ("", []))

    def test_a_test_never_reaches_the_real_units(self):
        import cli_retired_units
        self.assertEqual(cli_retired_units.remove_units(home=self.home), "")
        for name in UNITS:
            (self.dir / name).write_text("x")
        self.assertEqual(cli_retired_units.remove_units(home=self.home), "")
        self.assertEqual(sorted(p.name for p in self.dir.iterdir()), sorted(UNITS))

    def test_install_runs_it(self):
        self.assertIn("remove_units()", inspect.getsource(airuleset.cmd_install))


if __name__ == "__main__":
    unittest.main()
