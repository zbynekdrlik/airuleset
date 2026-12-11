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

    # --- review round 1 (two fresh-context reviews, 11.12.2026) ---------------

    def _fleet(self):
        self._link(self._write(os.path.join(self.cfgdir, "proj.mcp.json"), FLEET))

    def test_plain_ssh_in_a_fleet_project_gets_no_windows_reminder(self):
        self._fleet()
        r = self.run_hook('ssh USER@HOST "uptime"')
        self.assertEqual((r.returncode, r.stdout.strip()), (0, ""))

    def test_linux_text_tools_naming_an_atom_are_not_blocked_in_a_fleet_project(self):
        self._fleet()
        for cmd in ('ssh dev2 "grep -rn MainWindowTitle ~/devel/x/src"',
                    'ssh dev2 "cat src/mainwindow.ui"'):
            self.assertEqual(self.run_hook(cmd).returncode, 0, cmd)

    def test_fleet_block_points_at_the_fleet_gateway(self):
        self._fleet()
        r = self.run_hook()
        self.assertEqual(r.returncode, 2)
        self.assertIn("MachineTools", r.stderr)
        self.assertIn("session 0", r.stderr.lower())

    def test_symlinked_win_config_still_gates_and_reminds(self):
        self._link(self._write(os.path.join(self.cfgdir, "proj.mcp.json"),
                               {"mcpServers": {"win-obs": {"command": "x"}}}))
        self.assertEqual(self.run_hook('ssh H "... MainWindowTitle ..."').returncode, 2)
        self.assertIn("litmus", self.run_hook('ssh H "uptime"').stdout)

    def test_symlink_into_a_subfolder_of_mcp_configs_never_gates(self):
        sub = os.path.join(self.cfgdir, "sub")
        os.makedirs(sub)
        self._link(self._write(os.path.join(sub, "proj.mcp.json"), FLEET))
        self.assertEqual(self.run_hook().returncode, 0)

    def test_fifo_in_mcp_configs_never_hangs(self):
        fifo = os.path.join(self.cfgdir, "proj.mcp.json")
        os.mkfifo(fifo)
        self._link(fifo)
        self.assertEqual(self.run_hook("echo hi").returncode, 0)

    def test_fifo_at_mcp_json_never_hangs(self):
        os.mkfifo(os.path.join(self.proj, ".mcp.json"))
        self.assertEqual(self.run_hook("echo hi").returncode, 0)

    # --- review round 2: judge the remote command word, not a signal anywhere ----

    def test_fleet_blocks_powershell_alias_and_static_member_probes(self):
        self._fleet()
        for cmd in ('ssh win "(gps obs64).MainWindowTitle"',
                    'ssh win "(ps obs64).MainWindowTitle"',
                    "ssh win \"[System.Diagnostics.Process]::GetProcessesByName('o')[0].MainWindowTitle\"",
                    'ssh win "[W]::EnumWindows($cb,0)"'):
            self.assertEqual(self.run_hook(cmd).returncode, 2, cmd)

    def test_fleet_allows_linux_text_tools_whatever_the_path_says(self):
        self._fleet()
        for cmd in ('ssh dev2 "grep -rn Start-Process ~/devel/x/src"',
                    'ssh dev2 "grep -rn MainWindowTitle ~/devel/x/powershell/"',
                    'ssh dev2 "cat ~/devel/x/scripts/pwsh/mainwindow.ps1"',
                    'ssh dev2 "git -C ~/x log --grep=MainWindowTitle -- scripts/powershell"'):
            self.assertEqual(self.run_hook(cmd).returncode, 0, cmd)

    def test_fleet_allows_the_schtasks_interactive_bridge(self):
        self._fleet()
        cmd = 'ssh win "schtasks /run /tn probe /it; Start-Process obs64"'
        self.assertEqual(self.run_hook(cmd).returncode, 0)

    def test_an_unrelated_server_name_never_gates(self):
        self._link(self._write(os.path.join(self.cfgdir, "proj.mcp.json"),
                               {"mcpServers": {"github": {"command": "x"}}}))
        self.assertEqual(self.run_hook('ssh win "powershell (gps o).MainWindowTitle"').returncode, 0)

    # --- review round 3: each remote sub-command is judged on its own ----------

    def test_fleet_blocks_a_probe_chained_after_a_text_tool(self):
        self._fleet()
        for cmd in ('ssh win "git -C C:/x pull && powershell -c (gps obs64).MainWindowTitle"',
                    'ssh win "cat C:/x.txt; (Get-Process obs64).MainWindowTitle"',
                    'ssh win "ls C:/obs | Out-Null; (gps obs64).MainWindowTitle"'):
            self.assertEqual(self.run_hook(cmd).returncode, 2, cmd)

    def test_fleet_allows_text_tools_after_cd_sudo_env_pipe_or_shell(self):
        self._fleet()
        for cmd in ('ssh dev2 "cd ~/devel/x && grep -rn MainWindowTitle src"',
                    'ssh dev2 "sudo grep -rn MainWindowTitle /opt/x"',
                    'ssh dev2 "LC_ALL=C grep -rn SendKeys src"',
                    'ssh dev2 "docker logs x 2>&1 | grep MainWindowTitle"',
                    'ssh dev2 "/usr/bin/GREP -n MainWindow f"',
                    "ssh dev2 bash -lc 'grep -rn MainWindowTitle src'",
                    'ssh dev2 "python3 x.py --start-process"'):
            self.assertEqual(self.run_hook(cmd).returncode, 0, cmd)

    def test_fifo_with_a_live_writer_never_gates(self):
        fifo = os.path.join(self.proj, ".mcp.json")
        os.mkfifo(fifo)
        fd = os.open(fifo, os.O_RDWR)
        self.addCleanup(os.close, fd)
        os.write(fd, json.dumps(FLEET).encode())
        self.assertEqual(self.run_hook().returncode, 0)

    # --- review round 4: runners and nested shells -------------------------------

    def test_fleet_blocks_a_probe_inside_a_nested_shell_or_a_timeout(self):
        self._fleet()
        for cmd in ("ssh win bash -c '(gps obs64).MainWindowTitle'",
                    "ssh win \"grep -q x f && bash -lc '(gps obs64).MainWindowTitle'\"",
                    'timeout 20 ssh win "(gps obs64).MainWindowTitle"',
                    'nohup ssh win "(gps obs64).MainWindowTitle"'):
            self.assertEqual(self.run_hook(cmd).returncode, 2, cmd)

    def test_fleet_allows_greps_behind_runner_options(self):
        self._fleet()
        for cmd in ('ssh dev2 "sudo -u app grep -rn MainWindowTitle src"',
                    'ssh dev2 "sudo -n grep -rn MainWindowTitle src"',
                    'ssh dev2 "timeout 5 grep -rn MainWindowTitle src"',
                    "ssh dev2 bash -l -c 'grep -rn MainWindowTitle src'",
                    'ssh dev2 "find src -name x | xargs grep -l MainWindowTitle"'):
            self.assertEqual(self.run_hook(cmd).returncode, 0, cmd)

    def test_fleet_judges_the_command_xargs_runs(self):
        self._fleet()
        for cmd in ('ssh dev2 "xargs -a list powershell -c (gps obs64).MainWindowTitle"',
                    'ssh dev2 "cat l | xargs -n 1 powershell -c (gps o).MainWindowTitle"'):
            self.assertEqual(self.run_hook(cmd).returncode, 2, cmd)
        ok = 'ssh dev2 "sudo --user app grep -rn MainWindowTitle src"'
        self.assertEqual(self.run_hook(ok).returncode, 0)

class TestRunnersReachRemoteChecks(unittest.TestCase):
    """#1423 review round 5: runner wrappers must never hide a host reboot."""

    def test_wrapped_reboots_block(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, ignore_errors=True)
        env = dict(os.environ, HOME=d)
        for cmd in ("ssh host sudo -n reboot", 'ssh host "timeout 5 reboot"',
                    "sudo --user root ssh host reboot", "sudo -Eu root ssh host reboot",
                    "sudo -- ssh host reboot", "nice -n 5 ssh host reboot",
                    "timeout --signal KILL 10 ssh host reboot", "/usr/bin/ssh host reboot",
                    "sudo -nuroot ssh host reboot", "sudo -Eugit ssh host reboot",
                    "ssh host 'sudo -nuroot cat /srv/.env'", "sudo -T 30 ssh host reboot",
                    "sshpass -p x /usr/bin/ssh host reboot",
                    "timeout --sig KILL 10 ssh host reboot", "ssh host 'sudo --us root reboot'",
                    "time -p ssh host reboot", "ssh host 'nohup -- reboot'"):
            body = json.dumps({"tool_input": {"command": cmd}, "cwd": d})
            r = subprocess.run(["bash", str(HOOK)], input=body, text=True,
                               capture_output=True, cwd=d, timeout=30, env=env)
            self.assertEqual(r.returncode, 2, cmd)


if __name__ == "__main__":
    unittest.main()
