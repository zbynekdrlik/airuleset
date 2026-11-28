"""#1405 — the shared-stream box (subdev) denies every claude.ai account
connector through a ROOT managed-settings drop-in, so a stream session never
gets the CEO's Odoo connector, whichever pooled claude.ai account it runs on."""
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import cli_resource_guards as g  # noqa: E402

PATH = "/etc/claude-code/managed-settings.d/40-airuleset-no-claudeai-connectors.json"


class TestNoClaudeAiConnectors(unittest.TestCase):

    def _files(self):
        return dict(g.guard_files())

    def test_the_shared_stream_guards_install_the_policy(self):
        self.assertIn(PATH, self._files())

    def test_the_policy_disables_every_claudeai_connector(self):
        body = json.loads(self._files()[PATH])
        self.assertIs(body.get("disableClaudeAiConnectors"), True)
        self.assertEqual(set(body), {"disableClaudeAiConnectors"})

    def test_the_policy_is_a_managed_dropin_not_user_settings(self):
        self.assertTrue(PATH.startswith("/etc/claude-code/managed-settings.d/"))

    def test_the_apply_script_writes_it(self):
        self.assertIn(PATH, g.build_apply_script())


if __name__ == "__main__":
    unittest.main()
