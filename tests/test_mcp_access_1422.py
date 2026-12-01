"""#1422: a failed MCP access to a machine is a blocker the owner hears about.

Owner 1.12.2026: project sessions wrote in passing that they could not reach a
machine over MCP and kept working (or reached it through another PC); the owner
learned of it by chance. `gates.mcpaccess record` (PostToolUse +
PostToolUseFailure on mcp__*) remembers a connection failure per session;
`gates.mcpaccess stop` (Stop) refuses a final message that ends without a
`❓ NEEDS YOU` / `❓ ASKED` while such a failure is unreported.
"""
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def run(mode, payload, state_dir):
    env = dict(os.environ, PYTHONPATH=str(ROOT), AIRULESET_MCP_ACCESS_DIR=state_dir)
    p = subprocess.run([sys.executable, "-P", "-m", "gates.mcpaccess", mode],
                       input=payload if isinstance(payload, str) else json.dumps(payload),
                       capture_output=True, text=True, env=env, cwd=str(ROOT), timeout=30)
    return p.returncode, p.stderr


def fail_call(tool="mcp__win-dsg__Shell", sid="s1", **extra):
    d = {"hook_event_name": "PostToolUseFailure", "session_id": sid, "tool_name": tool,
         "tool_input": {"command": "hostname"},
         "error": '503 "unreachable through the gateway (ConnectError)"'}
    d.update(extra)
    return d


def ok_call(tool="mcp__win-dsg__Shell", sid="s1", tool_input=None):
    return {"hook_event_name": "PostToolUse", "session_id": sid, "tool_name": tool,
            "tool_input": tool_input or {"command": "hostname"},
            "tool_response": [{"type": "text", "text": "dsg"}]}


def stop(msg, sid="s1", active=False):
    return {"hook_event_name": "Stop", "session_id": sid, "stop_hook_active": active,
            "last_assistant_message": msg}


class _Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def state(self, sid="s1"):
        p = Path(self.dir, sid + ".json")
        return json.loads(p.read_text()) if p.exists() else {}


class TestRecord(_Base):
    def test_per_machine_server_failure_is_recorded_and_the_rule_shown(self):
        rc, err = run("record", fail_call(), self.dir)
        self.assertEqual(rc, 2)
        self.assertIn("win-dsg", self.state())
        self.assertIn("❓", err)
        self.assertIn("remoteos-mcp", err)

    def test_fleet_call_to_one_machine_with_unreachable_text_is_recorded(self):
        d = {"hook_event_name": "PostToolUse", "session_id": "s1",
             "tool_name": "mcp__fleet__Shell",
             "tool_input": {"machine": "win-ableton-foh", "command": "hostname"},
             "tool_response": [{"type": "text",
                                "text": "win-ableton-foh: unreachable through the gateway (ConnectTimeout)"}]}
        rc, _ = run("record", d, self.dir)
        self.assertEqual(rc, 2)
        self.assertIn("fleet:win-ableton-foh", self.state())

    def test_machine_listing_that_mentions_failures_is_not_a_failed_access(self):
        d = {"hook_event_name": "PostToolUse", "session_id": "s1",
             "tool_name": "mcp__fleet__ListMachines", "tool_input": {},
             "tool_response": [{"type": "text", "text": "win-dsg: ConnectTimeout\nwin-mbc-snv: ok"}]}
        rc, _ = run("record", d, self.dir)
        self.assertEqual(rc, 0)
        self.assertEqual(self.state(), {})

    def test_non_machine_servers_are_ignored(self):
        for tool in ("mcp__plugin_peer_peer__peer_send", "mcp__claude_ai_Gmail__search",
                     "mcp__playwright__browser_navigate"):
            rc, _ = run("record", fail_call(tool=tool), self.dir)
            self.assertEqual(rc, 0, tool)
        self.assertEqual(self.state(), {})

    def test_an_ordinary_tool_error_is_not_an_access_failure(self):
        rc, _ = run("record", fail_call(error="Exit code 1: file not found"), self.dir)
        self.assertEqual(rc, 0)
        self.assertEqual(self.state(), {})

    def test_a_later_success_clears_the_failure(self):
        run("record", fail_call(), self.dir)
        rc, _ = run("record", ok_call(), self.dir)
        self.assertEqual(rc, 0)
        self.assertNotIn("win-dsg", self.state())

    def test_garbage_payload_fails_open(self):
        rc, _ = run("record", "not json", self.dir)
        self.assertEqual(rc, 0)


class TestStop(_Base):
    def test_unreported_failure_blocks_a_message_without_a_question(self):
        run("record", fail_call(), self.dir)
        rc, err = run("stop", stop("dsg sa neda pripojit, pokracujem inou cestou.\n\n✅ DONE: hotovo"), self.dir)
        self.assertEqual(rc, 2)
        self.assertIn("win-dsg", err)

    def test_a_question_reports_it_and_later_stops_pass(self):
        run("record", fail_call(), self.dir)
        rc, _ = run("stop", stop("**Otázka — projekt dasio:** ...\n\n❓ NEEDS YOU: čo s dsg?"), self.dir)
        self.assertEqual(rc, 0)
        rc, _ = run("stop", stop("✅ DONE: iná práca"), self.dir)
        self.assertEqual(rc, 0)

    def test_ask_and_continue_counts(self):
        run("record", fail_call(), self.dir)
        rc, _ = run("stop", stop("❓ ASKED: dsg je nedostupný\n\n⏳ WORKING: iná úloha"), self.dir)
        self.assertEqual(rc, 0)

    def test_continuation_after_a_block_never_wedges(self):
        run("record", fail_call(), self.dir)
        rc, _ = run("stop", stop("✅ DONE: x", active=True), self.dir)
        self.assertEqual(rc, 0)

    def test_no_failure_no_block(self):
        rc, _ = run("stop", stop("✅ DONE: x"), self.dir)
        self.assertEqual(rc, 0)

    def test_other_session_failure_does_not_block(self):
        run("record", fail_call(sid="other"), self.dir)
        rc, _ = run("stop", stop("✅ DONE: x"), self.dir)
        self.assertEqual(rc, 0)

    def test_old_failure_expires(self):
        Path(self.dir, "s1.json").write_text(json.dumps(
            {"win-dsg": {"error": "ConnectError", "ts": time.time() - 2 * 86400, "reported": False}}))
        rc, _ = run("stop", stop("✅ DONE: x"), self.dir)
        self.assertEqual(rc, 0)


class TestWiring(unittest.TestCase):
    def test_hooks_are_wired_on_mcp_tools_and_stop(self):
        h = json.loads((ROOT / "settings/hooks.json").read_text())["hooks"]

        def cmds(event, matcher=None):
            out = []
            for block in h.get(event, []):
                if matcher is None or block.get("matcher") == matcher:
                    out += [x["command"] for x in block["hooks"]]
            return " ".join(out)
        self.assertIn("mcp-access-record.sh", cmds("PostToolUse", "mcp__.*"))
        self.assertIn("mcp-access-record.sh", cmds("PostToolUseFailure", "mcp__.*"))
        self.assertIn("stop-check-mcp-access.sh", cmds("Stop"))

    def test_rule_states_the_blocker_and_the_hiding_ban(self):
        t = (ROOT / "modules/deploy/mcp-error-handling.md").read_text()
        for s in ("#1422", "BLOCKER", "remoteos-mcp", "relay", "❓", "stop-check-mcp-access.sh"):
            self.assertIn(s, t)


if __name__ == "__main__":
    unittest.main()
