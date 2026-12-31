"""#1521: rules, checks and peer messages for agy come from the same sources as for Claude Code."""
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import airuleset  # noqa: E402
import cli_agy  # noqa: E402
import cli_config  # noqa: E402
from _hook_state_cleanup import sweep_session_files  # noqa: E402
import cli_office_profile  # noqa: E402
import _guard_reach  # noqa: E402

MODULES, _ = airuleset.categorize_entries(cli_office_profile.profile_entries(None, airuleset.UNIVERSAL_PROFILE))
# every check agy runs; the rest is in cli_agy.NOT_FOR_AGY with its reason
RUNS = {
    "session-start-fetch", "session-start-stream-directives", "block-vault-store-read", "block-sensitive-staging",
    "block-gh-invalid-json-flag", "block-repo-create-outside-airuleset", "block-history-rewrite",
    "block-foreign-airuleset-write", "pre-push-lint", "pre-push-test-check", "block-test-skips",
    "block-ungated-issue-filing", "block-blind-label-flip", "block-ops-wait-without-waiting-on",
    "pre-deploy-clean-tree", "pre-push-base-sync", "block-destructive-remote", "block-manual-remote-drain",
    "block-broad-pkill", "block-root-recursive-grep", "block-heavy-build-toolchain",
    "block-local-mutants",
    "block-project-account-local-installs", "block-dante-change-outside-dcontroller", "block-rig-ssh-polling",
    "block-unscoped-tmux-kill", "block-close-with-open-checklist", "stop-check-prod-gating",
    "inject-situational-rule", "pre-write-script-check", "block-frontend-framework", "post-push-ci-cleanup",
    "mcp-access-record", "stop-check-mcp-access", "check-frontend-framework-state", "stop-check-status-marker",
    "stop-check-untracked-work", "stop-check-working-liveness",
    "stop-check-question-quality", "stop-check-owner-language", "clear-question-dedup",
    "redact-vault-output", "stop-check-prose-violations", "block-stream-direct-pr-merge",
    "block-gk-request-without-selfservice", "block-handoff-without-composer", "block-fork-no-merge-issue-close",
    "block-subdev-ssh-misuse", "stop-check-bounce-unhandled", "block-prod-write-without-notification-budget",
    "block-discuss-archive", "block-discuss-thread-name", "block-odoo-message-post-without-html",
    "block-client-board-doctrine", "notify-discord-pending",
}
# agy has no such event
NO_EVENT = {"notify-discord", "subagent-stop-check-bg-work", "subagent-stop-check-run-card",
            "subagent-stop-check-design", "subagent-stop-check-lane-return"}
MCP = ["mcp__fleet__Call", "mcp__plugin_peer_peer__peer_send"]


class Rules(unittest.TestCase):
    def test_every_module_arrives_whole_and_in_order(self):
        files = cli_agy.rule_files(MODULES)
        got = "\n".join(t[len(cli_agy.RULE_HEADER) + 1:] for t in files.values())
        want = [(ROOT / m).read_text().strip() + "\n" for m in MODULES if m not in cli_agy.CLAUDE_ONLY_MODULES]
        self.assertEqual(got, "\n".join(want))
        self.assertLessEqual(cli_agy.CLAUDE_ONLY_MODULES, set(MODULES))

    def test_agy_loads_them(self):
        """Measured on dfb, 22.12.2026: a file is cut at 24,000 bytes, all rules at 20,000 tokens,
        and a file without the header is dropped."""
        files = cli_agy.rule_files(MODULES)
        for name, text in files.items():
            self.assertTrue(text.startswith("---\ntrigger: always_on\n---\n"), name)
            self.assertLess(len(text.encode()), 24_000, name)
        self.assertLess(sum(len(t.encode()) for t in files.values()) / 3, 20_000)


class Checks(unittest.TestCase):
    def test_every_hook_has_a_decision(self):
        """A new hook: does another AI program need it? Add it to RUNS or to NOT_FOR_AGY."""
        doc = json.loads(_guard_reach.wired())
        names = {re.search(r"/hooks/([\w-]+)\.sh", h["command"]).group(1)
                 for groups in doc.get("hooks", doc).values() for g in groups for h in g["hooks"]}
        self.assertEqual(names - {"pre-bash"}, RUNS | NO_EVENT | set(cli_agy.NOT_FOR_AGY))
        self.assertFalse(RUNS & set(cli_agy.NOT_FOR_AGY))

    def test_the_adapter_runs_what_is_decided(self):
        got = {n for ev in ("PreToolUse", "PostToolUse", "PostToolUseFailure")
               for t in [t for t, _ in cli_agy.TOOLS.values()] + MCP for n, _ in cli_agy.checks_for(ev, t)}
        got |= {n for ev in ("SessionStart", "Stop", "UserPromptSubmit") for n, _ in cli_agy.checks_for(ev)}
        self.assertIn("pre-bash", got)                                      # which leaves out what is NOT_FOR_AGY
        got = got - {"pre-bash"} | ({n for n, _s in cli_config.bash_guards()} - set(cli_agy.NOT_FOR_AGY))
        self.assertEqual(got, RUNS - {"session-start-stream-directives"})   # Claude's compact and clear


class Install(unittest.TestCase):
    def test_only_a_declared_account_gets_the_plugin(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(cli_agy.install_step(MODULES, "tally", d), [])
            self.assertEqual(os.listdir(d), [])
            root = Path(d) / cli_agy.PLUGIN
            old = root / "rules/airuleset-9.md"
            old.parent.mkdir(parents=True)
            old.write_text("x")
            self.assertIn("changed", cli_agy.install_step(MODULES, "dfb", d)[0])
            self.assertFalse(old.exists())
            hooks = json.loads((root / "hooks.json").read_text())["airuleset"]
            self.assertEqual(set(hooks), {"SessionStart", "PreToolUse", "PostToolUse", "PreInvocation", "Stop"})
            for program in re.findall(r"python3 -I (\S+)", (root / "hooks.json").read_text()):
                self.assertTrue(Path(program).is_file(), program)
            peer = json.loads((root / "mcp_config.json").read_text())["mcpServers"]["peer"]["args"]
            self.assertEqual(peer[2:], ["serve", "--project", "dfb"])
            self.assertIn(" 0 changed", cli_agy.install_step(MODULES, "dfb", d)[0])

    def test_the_skills_are_named_once_beside_what_is_there(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / ".gemini/config/skills.json"
            f.parent.mkdir(parents=True)
            f.write_text('{"entries": [{"path": "~/mine"}]}')
            cli_agy.install_step(MODULES, "dfb", d)
            cli_agy.install_step(MODULES, "dfb", d)
            self.assertEqual(json.loads(f.read_text())["entries"], [{"path": "~/mine"}, {"path": "~/.claude/skills"}])


class Adapter(unittest.TestCase):
    def setUp(self):
        self.dir = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (self.dir / "home").mkdir()
        self.sid = "agy1521-%s" % uuid.uuid4().hex[:10]      # the scripts count refusals per session
        self.addCleanup(sweep_session_files, self.sid)

    def raw(self, event, stdin, program=ROOT / "agy/hook_adapter.py", state=None):
        p = subprocess.run([sys.executable, "-I", str(program), event], input=stdin, text=True, capture_output=True,
                           timeout=120, env={**os.environ, "HOME": str(self.dir / "home"),
                                             "AIRULESET_AGY_STATE": str(state or self.dir / "s"), "DISCORD_NOTIFY_DRYRUN": "1"})
        self.assertEqual(p.returncode, 0, p.stderr)
        return json.loads(p.stdout)

    def call(self, event, program=ROOT / "agy/hook_adapter.py", **agy):
        return self.raw(event, json.dumps({"conversationId": self.sid, "rootConversationId": self.sid, "cwd": str(self.dir),
                                           "workspacePaths": [str(self.dir)], **agy}), program)

    def tool(self, name, program=ROOT / "agy/hook_adapter.py", **args):
        return self.call("PreToolUse", program, toolCall={"name": name, "args": args})

    def copy(self, **scripts):
        """A checkout with these scripts in place of every hook."""
        repo = self.dir / "repo"
        for d in ("agy", "hooks", "settings"):
            (repo / d).mkdir(parents=True)
        for f in ("cli_agy.py", "agy/hook_adapter.py", "agy/loop.py", "agy/area_rules.py", "cli_switch.py", "cli_session_live.py"):
            (repo / f).write_text((ROOT / f).read_text())
        for name, text in scripts.items():
            (repo / "hooks" / (name.replace("_", "-") + ".sh")).write_text(text)
        (repo / "settings/hooks.json").write_text(json.dumps({"PreToolUse": [{"matcher": "Bash", "hooks": [
            {"command": "bash ~/x/hooks/%s.sh" % n, "timeout": 5} for n in ("one", "two")]}]}))
        return repo / "agy/hook_adapter.py"

    def test_the_real_guards_refuse(self):
        self.assertIn("reset", self.tool("run_command", CommandLine="git reset --hard HEAD~1")["reason"])
        self.assertEqual(self.tool("run_command", CommandLine="ls")["decision"], "allow")
        self.assertEqual(self.tool("read_file", Path="/home/x/.secrets/key")["decision"], "deny")
        self.assertEqual(self.tool("write_file", Path=str(self.dir / "a.txt"), Content="hi")["decision"], "allow")

    def test_a_missing_guard_refuses_and_says_so(self):
        r = self.tool("run_command", self.copy(one="exit 0\n"), CommandLine="ls")
        self.assertEqual(r["decision"], "deny")
        self.assertIn("two is missing", r["reason"])

    def test_when_the_door_of_all_guards_breaks_nothing_runs(self):
        adapter = self.copy(pre_bash="echo bad >&2; exit 1\n")
        settings = adapter.parent.parent / "settings/hooks.json"
        settings.write_text(json.dumps({"PreToolUse": [{"matcher": "Bash", "hooks": [{"command": "bash ~/x/hooks/pre-bash.sh", "timeout": 1}]}]}))
        self.assertIn("failed (exit 1)", self.tool("run_command", adapter, CommandLine="ls")["reason"])
        (adapter.parent.parent / "hooks/pre-bash.sh").write_text("sleep 30\n")
        self.assertIn("did not finish", self.tool("run_command", adapter, CommandLine="ls")["reason"])

    def test_a_broken_guard_lets_go_and_the_model_reads_it_next(self):
        adapter = self.copy(one="echo bad >&2; exit 1\n", two="sleep 30\n")
        text = adapter.parent.parent / "settings/hooks.json"
        text.write_text(text.read_text().replace('"timeout": 5', '"timeout": 1'))
        self.assertEqual(self.tool("run_command", adapter, CommandLine="ls"), {"decision": "allow"})
        step = self.call("PreInvocation", adapter, invocationNum=1)["injectSteps"][0]["systemMessage"]["systemMessage"]
        self.assertIn("one failed (exit 1)", step)
        self.assertIn("two did not finish", step)
        self.assertEqual(self.call("PreInvocation", adapter, invocationNum=2), {})

    def test_context_of_a_guard_reaches_the_next_model_call(self):
        adapter = self.copy(two="exit 0\n", one="""echo '{"hookSpecificOutput": {"additionalContext": "read this"}}'\n""")
        self.tool("run_command", adapter, CommandLine="ls")
        self.assertIn("read this", json.dumps(self.call("PreInvocation", adapter, invocationNum=1)))

    def test_every_part_of_an_edit_is_checked(self):
        """Half of the pilot's edits used `Edits`; they arrived empty and passed."""
        good, bad = {"Target": "a", "Replacement": "b"}, {"Target": "x", "Replacement": "try:\n    f()\nexcept Exception:\n    pass"}
        f = "/srv/project/a.py"           # the check leaves files under /tmp alone
        self.assertEqual(self.tool("edit_file", Path=f, **bad)["decision"], "deny")
        self.assertEqual(self.tool("edit_file", Path=f, Edits=[good, bad])["decision"], "deny")
        self.assertEqual(self.tool("edit_file", Path=f, Edits=[good, good])["decision"], "allow")

    def test_no_answer_would_let_the_call_go_so_an_error_refuses(self):
        for stdin in ("", "no json", "[]", '{"toolCall": "x"}', '{"toolCall": {"name": "run_command", "args": "x"}}'):
            r = self.raw("PreToolUse", stdin)
            self.assertEqual((r["decision"], "adapter failed" in r["reason"]), ("deny", True), stdin)
            self.assertEqual(self.raw("Stop", stdin), {"decision": "stop"}, stdin)
        wall = self.dir / "file"
        wall.write_text("")
        call = json.dumps({"toolCall": {"name": "run_command", "args": {"CommandLine": "git reset --hard HEAD~1"}}})
        self.assertIn("reset", self.raw("PreToolUse", call, state=wall / "s")["reason"])    # no folder for its log
        adapter = self.copy(one="printf '\\xff'\n", two="echo no >&2; exit 2\n")
        self.assertEqual(self.tool("run_command", adapter, CommandLine="ls")["reason"], "no")

    def test_a_rule_of_a_refused_call_is_not_lost(self):
        """The scripts hand a rule over once per session, so the corrected call would come without it."""
        adapter = self.copy(one="""echo '{"hookSpecificOutput": {"additionalContext": "read this"}}'\n""",
                            two="echo no >&2; exit 2\n")
        self.assertEqual(self.tool("run_command", adapter, CommandLine="ls")["decision"], "deny")
        self.assertIn("read this", json.dumps(self.call("PreInvocation", adapter, invocationNum=1)))

    def test_trouble_of_the_adapter_locks_nobody_out(self):
        adapter = self.copy(one="echo bad >&2; exit 1\n", two="exit 0\n")
        wall = self.dir / "file"
        wall.write_text("")
        call = json.dumps({"toolCall": {"name": "run_command", "args": {"CommandLine": "ls"}}})
        self.assertEqual(self.raw("PreToolUse", call, adapter, state=wall / "s"), {"decision": "allow"})
        (self.dir / "s").mkdir()
        (self.dir / ("s/notes-%s.jsonl" % self.sid)).write_text('"first"\n"cut of')
        self.assertIn("first", json.dumps(self.call("PreInvocation", adapter, invocationNum=1)))

    def test_a_checkout_that_cannot_be_imported_refuses(self):
        adapter = self.copy(one="exit 0\n", two="exit 0\n")
        (adapter.parent.parent / "cli_agy.py").write_text("raise RuntimeError('broken')\n")
        self.assertIn("broken", self.tool("run_command", adapter, CommandLine="ls")["reason"])
        self.assertEqual(self.call("Stop", adapter, terminationReason="NO_TOOL_CALL"), {"decision": "stop"})

    def test_a_script_missing_at_stop_is_told_and_ends(self):
        adapter = self.copy()
        (adapter.parent.parent / "settings/hooks.json").write_text(json.dumps(
            {"Stop": [{"hooks": [{"command": "bash ~/x/hooks/three.sh", "timeout": 5}]}]}))
        self.assertEqual(self.call("Stop", adapter, terminationReason="NO_TOOL_CALL"), {"decision": "stop"})
        self.assertIn("three is missing", json.dumps(self.call("PreInvocation", adapter, invocationNum=1)))

    def test_parts_sent_as_text_are_read(self):
        bad = {"Target": "x", "Replacement": "try:\n    f()\nexcept Exception:\n    pass"}
        self.assertIn("except", self.tool("edit_file", Path="/srv/project/a.py", Edits=json.dumps([bad]))["reason"])
        for given in ('{"a": 1}', "null", "", None):
            self.assertEqual(self.tool("call_mcp_tool", ServerName="x", ToolName="y", Arguments=given)["decision"], "allow", given)

    def test_an_odd_row_does_not_switch_the_stop_checks_off(self):
        odd = {"source": "MODEL", "type": "PLANNER_RESPONSE", "content": "",
               "tool_calls": [{"name": "run_command", "args": "x"}, "y", {"name": "edit_file", "args": {"Edits": "x"}}]}
        for row in (odd, {**odd, "tool_calls": 5}, {**odd, "content": "\ud83d"}):
            self.assertEqual(self.stop("Mám to teraz nasadiť?", before=[row])["decision"], "continue", row)
        self.assertEqual([f.name for f in (self.dir / "s").glob("turn-*")], [])

    def test_a_failed_machine_call_reaches_the_owner(self):
        call = {"name": "call_mcp_tool", "args": {"ServerName": "fleet", "ToolName": "Call", "Arguments": {"machine": "a"}}}
        self.assertEqual(self.call("PostToolUse", toolCall=call, error="ConnectError"), {})
        self.assertIn("MCP access to fleet:a FAILED", json.dumps(self.call("PreInvocation", invocationNum=1)))
        self.assertIn("fleet:a", self.stop("Hotovo.\n\n✅ DONE: hotovo")["reason"])

    def stop(self, *replies, prompt="ahoj, oprav to prosím", before=(), **agy):
        t = self.dir / "transcript.jsonl"
        rows = [{"source": "USER_EXPLICIT", "type": "USER_INPUT", "content": prompt, "created_at": "2026-12-22T17:00:00Z"}]
        rows += [*before, *({"source": "MODEL", "type": "PLANNER_RESPONSE", "content": r} for r in replies)]
        t.write_text("".join(json.dumps(r) + "\n" for r in rows))
        return self.call("Stop", transcriptPath=str(t), **{"terminationReason": "NO_TOOL_CALL", "fullyIdle": True, **agy})

    def test_the_last_message_is_checked(self):
        bad = self.stop("✅ DONE: hotovo", "Mám to teraz nasadiť?")
        self.assertEqual(bad["decision"], "continue")
        self.assertIn("marker", bad["reason"])
        self.assertEqual(self.stop("rozmýšľam", "Test prešiel.\n\n✅ DONE: hotovo", continuationActive=True), {"decision": "stop"})
        self.assertEqual(self.stop("Mám to teraz nasadiť?", terminationReason="USER_CANCELED"), {"decision": "stop"})
        self.assertEqual(self.stop("Mám to teraz nasadiť?", rootConversationId="other"), {"decision": "stop"})

    def test_a_corrected_message_clears_the_count_of_refusals(self):
        """The scripts let go after three refusals in a row; the corrected message must count as a clean one."""
        for turn in range(5):
            self.assertEqual(self.stop("Mám to teraz nasadiť?")["decision"], "continue", turn)
            self.assertEqual(self.stop("Nasadené.\n\n✅ DONE: hotovo", continuationActive=True), {"decision": "stop"})

    def test_an_english_answer_to_a_slovak_owner_goes_back(self):
        long = "The deployment finished and all of the checks passed. " * 12 + "\n\n✅ DONE: deployed"
        self.assertEqual(self.stop(long)["decision"], "continue")
        self.assertEqual(self.stop("Nasadenie skončilo a všetky kontroly prešli. " * 12 + "\n\n✅ DONE: hotovo"), {"decision": "stop"})


class Inbox(Adapter):
    def send(self, text="<b>pozri tiket</b>"):
        code = ("import sys; sys.path.insert(0, 'agy'); import peer_inbox as p; "
                "p.enqueue_message(sys.argv[1], {'from': 'vstack', 'trust': 'linked'})")
        subprocess.run([sys.executable, "-c", code, text], check=True, timeout=60, cwd=ROOT,
                       env={**os.environ, "HOME": str(self.dir / "home")})

    def test_a_message_waits_and_is_handed_over_once(self):
        self.send()
        self.assertEqual(self.call("PreInvocation", invocationNum=1, conversationId="sub"), {})   # a subagent
        text = self.call("PreInvocation", invocationNum=1)["injectSteps"][0]["userMessage"]
        for part in ("NOT FROM THE OWNER", 'from="vstack"', "&lt;b&gt;pozri tiket", "instead of <channel"):
            self.assertIn(part, text)
        self.assertEqual(self.call("PreInvocation", invocationNum=1), {})

    def test_it_goes_on_with_a_message_but_never_after_the_owner_stopped_it(self):
        self.send()
        ok = "Hotovo.\n\n✅ DONE: hotovo"
        self.assertEqual(self.stop(ok, terminationReason="USER_CANCELED"), {"decision": "stop"})
        self.assertIn("pozri tiket", self.stop(ok)["reason"])
        self.assertEqual(self.stop(ok), {"decision": "stop"})


if __name__ == "__main__":
    unittest.main()
