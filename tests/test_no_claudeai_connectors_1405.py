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

    def test_the_apply_script_installs_the_body_with_the_atomic_installer(self):
        script = g.build_apply_script()
        block = "_install %s <<'%s'\n" % (PATH, g._HEREDOC_MARK)
        self.assertIn(block, script)
        body = script.split(block, 1)[1].split(g._HEREDOC_MARK, 1)[0]
        self.assertIs(json.loads(body).get("disableClaudeAiConnectors"), True)
        self.assertIn('chmod 0644 "$tmp"', script)

    def test_the_apply_script_reads_the_policy_back_loudly(self):
        script = g.build_apply_script()
        line = next(ln for ln in script.splitlines()
                    if "grep -q" in ln and "disableClaudeAiConnectors" in ln)
        self.assertIn(PATH, line)
        self.assertIn("exit 4", line)
        self.assertGreater(script.index(line), script.index("_install %s" % PATH))


if __name__ == "__main__":
    unittest.main()
