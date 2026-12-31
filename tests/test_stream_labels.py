"""Stream-qualified Discord ping labels (user complaint 2026-07-20: every
stream's ping says just "odoo-erp" — gatekeeper, montalu and david are
indistinguishable on the phone). A ping's project label carries the STREAM
identity: the box's unix user is appended for sub-dev/gatekeeper stream users
(gatekeeper → odoo-erp-gatekeeper, montalu → odoo-montalu, david →
odoo-erp-david); the personal `newlevel` boxes keep the plain label."""

import sys
import unittest
import unittest.mock as m
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import watchdog as wd


ROOT = Path(__file__).resolve().parent.parent
AIRULESET = ROOT / "airuleset.py"
SEND_HOOK = ROOT / "hooks" / "notify-discord-send.sh"


class TestWatchdogProjectLabel(unittest.TestCase):
    def test_stream_user_is_appended(self):
        with m.patch("getpass.getuser", return_value="gatekeeper"):
            self.assertEqual(wd.project_label("/home/gatekeeper/devel/odoo/odoo-erp"),
                             "odoo-erp-gatekeeper")
        with m.patch("getpass.getuser", return_value="montalu"):
            self.assertEqual(wd.project_label("/home/montalu/devel/odoo"),
                             "odoo-montalu")
        with m.patch("getpass.getuser", return_value="david"):
            self.assertEqual(wd.project_label("/home/david/devel/odoo-erp"),
                             "odoo-erp-david")

    def test_newlevel_and_root_stay_plain(self):
        for u in ("newlevel", "root"):
            with m.patch("getpass.getuser", return_value=u):
                self.assertEqual(wd.project_label("/home/newlevel/devel/restreamer"),
                                 "restreamer")

    def test_generic_dir_handling_still_composes(self):
        with m.patch("getpass.getuser", return_value="marek"):
            self.assertEqual(wd.project_label("/home/marek/devel/bakerion-ai/repo"),
                             "bakerion-ai/repo-marek")


if __name__ == "__main__":
    unittest.main()


class TestPythonComposersQualifyStream(unittest.TestCase):
    def test_api_error_alert_carries_stream_user(self):
        import notify
        with m.patch("getpass.getuser", return_value="montalu"):
            body = notify.compose_api_error_alert("/home/montalu/devel/odoo",
                                                  "API Error 529")
        self.assertIn("odoo-montalu", body)


class NoDoubleSuffix(unittest.TestCase):
    def test_already_qualified_name_is_not_doubled(self):
        # 2026-07-22 live alert: "odoo-erp-david-david" — project_label on a
        # stream box already appends the user; stream_qualified must not re-add
        import notify
        with m.patch("getpass.getuser", return_value="david"):
            self.assertEqual(notify.stream_qualified("odoo-erp-david"),
                             "odoo-erp-david")
            self.assertEqual(notify.stream_qualified("odoo-erp"),
                             "odoo-erp-david")
