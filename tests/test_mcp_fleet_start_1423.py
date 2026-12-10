"""#1423: a session whose `fleet` MCP server failed to connect at start got no tools,
so no hook fired (#1422's NOT COVERED). Every project is fleet_only since 6.12., so a
SessionStart check of the gateway's /healthz tells the session when it is down.
The HTTP seam is injected; no test touches the network."""
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from gates import mcpaccess as ma

ROOT = Path(__file__).resolve().parent.parent
HOOK = ROOT / "hooks" / "session-start-mcp-fleet.sh"
FLEET = {"mcpServers": {"fleet": {"type": "http",
                                  "url": "http://100.104.8.125:8796/fleet/mcp"}}}


def ok(url, timeout):
    return 200, '{"status":"ok","version":"0.7.0.dev81"}'


class TestStart(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.home = Path(t.name) / "home"
        self.cwd = Path(t.name) / "proj"
        self.home.mkdir()
        self.cwd.mkdir()
        self.seen = []

    def run_start(self, fetch=ok):
        def rec(url, timeout):
            self.seen.append(url)
            return fetch(url, timeout)
        return ma.start({"hook_event_name": "SessionStart", "cwd": str(self.cwd)},
                        fetch=rec, home=str(self.home))

    def project_mcp(self, data=FLEET):
        (self.cwd / ".mcp.json").write_text(json.dumps(data))

    def test_up_is_silent_and_probes_healthz(self):
        self.project_mcp()
        self.assertEqual(self.run_start(), "")
        self.assertEqual(self.seen, ["http://100.104.8.125:8796/healthz"])

    def test_no_fleet_server_no_probe(self):
        self.project_mcp({"mcpServers": {"playwright": {"command": "npx"}}})
        self.assertEqual(self.run_start(), "")
        self.assertEqual(self.seen, [])

    def test_down_shapes_print_the_rule(self):
        def refused(url, timeout):
            raise ConnectionRefusedError(111, "Connection refused")
        for fetch in (refused, lambda u, t: (503, "busy"),
                      lambda u, t: (200, '{"status":"degraded"}'), lambda u, t: (200, "nope")):
            self.seen.clear()
            self.project_mcp()
            out = self.run_start(fetch)
            self.assertIn("fleet", out)
            self.assertIn("8796", out)
            self.assertIn("remoteos-mcp", out)
            self.assertIn("❓", out)
            data = json.loads(out)
            self.assertEqual(data["hookSpecificOutput"]["hookEventName"], "SessionStart")

    def test_symlinked_project_mcp(self):
        real = self.home / ".claude" / "mcp-configs" / "p.mcp.json"
        real.parent.mkdir(parents=True)
        real.write_text(json.dumps(FLEET))
        os.symlink(real, self.cwd / ".mcp.json")
        self.run_start()
        self.assertEqual(self.seen, ["http://100.104.8.125:8796/healthz"])

    def test_user_scope_server(self):
        (self.home / ".claude.json").write_text(json.dumps(
            {"projects": {str(self.cwd): FLEET}}))
        self.run_start()
        self.assertEqual(len(self.seen), 1)
        self.seen.clear()
        (self.home / ".claude.json").write_text(json.dumps(FLEET))
        self.run_start()
        self.assertEqual(len(self.seen), 1)

    def test_down_records_no_blocking_state(self):
        self.project_mcp()
        sd = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: [p.unlink() for p in sd.glob("*")] and None)
        os.environ["AIRULESET_MCP_ACCESS_DIR"] = str(sd)
        self.addCleanup(os.environ.pop, "AIRULESET_MCP_ACCESS_DIR", None)
        self.run_start(lambda u, t: (503, ""))
        self.assertEqual([p for p in sd.glob("*.json")], [])

    def test_corrupt_config_is_silent(self):
        (self.cwd / ".mcp.json").write_text("{not json")
        self.assertEqual(self.run_start(), "")


class TestHook(unittest.TestCase):
    def test_hook_runs_and_is_silent_without_fleet(self):
        home = tempfile.mkdtemp()   # own tmp HOME (#1046)
        self.addCleanup(lambda: subprocess.run(["rm", "-rf", home]))
        r = subprocess.run(["bash", str(HOOK)], text=True, capture_output=True, timeout=20,
                           input=json.dumps({"hook_event_name": "SessionStart", "cwd": home}),
                           env=dict(os.environ, HOME=home))
        self.assertEqual((r.returncode, r.stdout), (0, ""), r.stderr)

    def test_registered_for_startup_and_resume(self):
        d = json.loads((ROOT / "settings" / "hooks.json").read_text())
        hooks = d.get("hooks", d)["SessionStart"]
        for matcher in ("startup", "resume"):
            cmds = " ".join(h["command"] for b in hooks if b.get("matcher") == matcher
                            for h in b["hooks"])
            self.assertIn("session-start-mcp-fleet.sh", cmds, matcher)

    def test_module_names_the_one_path(self):
        t = (ROOT / "modules/deploy/mcp-error-handling.md").read_text()
        for s in ("fleet", "fleet_only", "session-start-mcp-fleet.sh", "[offline]",
                  "unreachable through the gateway"):
            self.assertIn(s, t)
        self.assertLess(len(t.encode()), 1347)


if __name__ == "__main__":
    unittest.main()
