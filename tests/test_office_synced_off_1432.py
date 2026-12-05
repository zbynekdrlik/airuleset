"""#1432 (owner 5.12.: sn-david said "100 skills loaded", ~82 of them from the
claude.ai-synced plugins sales/legal/marketing/finance/design/apollo/...): a work
account that declares `role` switches every synced plugin off
(`"<name>@synced": false`), at every install, so later synced ones go off too."""
import inspect
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import cli_office_profile as office   # noqa: E402


class TestSyncedOff(unittest.TestCase):

    def _home(self, names):
        d = tempfile.mkdtemp(prefix="synced-1432-")
        self.addCleanup(lambda: __import__("shutil").rmtree(d, ignore_errors=True))
        base = os.path.join(d, ".claude", "plugins", "synced", "org_acct")
        for n in names:
            os.makedirs(os.path.join(base, n))
            open(os.path.join(base, n + ".meta.json"), "w").write("{}")
        open(os.path.join(base, "manifest.json"), "w").write("{}")
        return d

    def test_role_account_switches_every_synced_plugin_off(self):
        home = self._home(["sales", "legal", "marketing"])
        settings = {"enabledPlugins": {"caveman@caveman": True}, "other": 1}
        out = office.synced_plugins_off(settings, user="sn-david", home=home)
        self.assertEqual(out["enabledPlugins"], {"caveman@caveman": True, "legal@synced": False,
                                                 "marketing@synced": False, "sales@synced": False})
        self.assertEqual(out["other"], 1)
        self.assertNotIn("legal@synced", settings["enabledPlugins"])   # input not mutated

    def test_a_developer_account_is_untouched(self):
        home = self._home(["sales"])
        settings = {"enabledPlugins": {}}
        self.assertEqual(office.synced_plugins_off(settings, user="fohmixer", home=home), settings)

    def test_no_synced_dir_is_fine(self):
        d = tempfile.mkdtemp(prefix="synced-1432-")
        self.addCleanup(lambda: __import__("shutil").rmtree(d, ignore_errors=True))
        self.assertEqual(office.synced_plugins_off({}, user="sn-david", home=d), {})

    def test_never_raises(self):
        with mock.patch.object(office, "role_for", side_effect=RuntimeError("x")):
            self.assertEqual(office.synced_plugins_off({"a": 1}, user="sn-david", home="/nope"), {"a": 1})

    def test_the_settings_reconcile_applies_it(self):
        import cli_caveman_plugins
        self.assertIn("synced_plugins_off", inspect.getsource(cli_caveman_plugins))


if __name__ == "__main__":
    unittest.main()
