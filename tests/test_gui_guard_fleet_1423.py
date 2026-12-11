"""#1423: since the fleet_only switch (6.12.2026) every project's `.mcp.json` is a
symlink to `~/.claude/mcp-configs/<project>.mcp.json` holding only `fleet`, so the
#249 GUI-over-ssh guard in `block-destructive-remote.sh` read no config and was off
everywhere. The guard now keys on the project's MCP access path: `fleet` or `win-*`,
read through a symlink only when it resolves into `$HOME/.claude/mcp-configs/`."""
import json
import os
import shutil
import subprocess
import tempfile
import unittest

import airuleset

HOOK = airuleset.REPO_DIR / "hooks" / "block-destructive-remote.sh"
PROBE = 'ssh USER@HOST "Get-Process obs64 | Select-Object -ExpandProperty MainWindowTitle"'
FLEET = {"mcpServers": {"fleet": {"type": "http", "url": "http://192.0.2.1:1/fleet/mcp"}}}


class TestFleetGuard(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.home, ignore_errors=True)
        self.proj = os.path.join(self.home, "devel", "proj")
        os.makedirs(self.proj)
        self.cfgdir = os.path.join(self.home, ".claude", "mcp-configs")
        os.makedirs(self.cfgdir)

    def _write(self, path, cfg):
        with open(path, "w") as f:
            json.dump(cfg, f)
        return path

    def _link(self, target):
        os.symlink(target, os.path.join(self.proj, ".mcp.json"))

    def run_hook(self, command=PROBE):
        env = dict(os.environ, HOME=self.home)
        body = json.dumps({"tool_input": {"command": command}, "cwd": self.proj})
        return subprocess.run(["bash", str(HOOK)], input=body, text=True,
                              capture_output=True, cwd=self.proj, timeout=30, env=env)

    def test_fleet_symlink_into_mcp_configs_blocks_a_gui_probe(self):
        self._link(self._write(os.path.join(self.cfgdir, "proj.mcp.json"), FLEET))
        r = self.run_hook()
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("mainwindow", r.stderr.lower())

    def test_fleet_regular_file_blocks_a_gui_probe(self):
        self._write(os.path.join(self.proj, ".mcp.json"), FLEET)
        self.assertEqual(self.run_hook().returncode, 2)

    def test_symlink_outside_mcp_configs_never_gates(self):
        outside = os.path.join(self.home, "elsewhere.json")
        self._link(self._write(outside, FLEET))
        r = self.run_hook()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_symlink_into_mcp_configs_to_a_device_never_hangs(self):
        os.symlink("/dev/zero", os.path.join(self.cfgdir, "proj.mcp.json"))
        self._link(os.path.join(self.cfgdir, "proj.mcp.json"))
        r = self.run_hook("echo hi")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_fleet_project_allows_plain_ssh(self):
        self._link(self._write(os.path.join(self.cfgdir, "proj.mcp.json"), FLEET))
        r = self.run_hook('ssh USER@HOST "uptime"')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)


if __name__ == "__main__":
    unittest.main()
