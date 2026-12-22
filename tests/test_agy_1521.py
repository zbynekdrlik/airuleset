"""#1521: rules, checks and peer messages for agy come from the same sources as for Claude Code."""
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import airuleset  # noqa: E402
import cli_agy  # noqa: E402
import cli_office_profile  # noqa: E402

MODULES, _ = airuleset.categorize_entries(cli_office_profile.profile_entries(None, airuleset.UNIVERSAL_PROFILE))
# every check agy runs; the rest is in cli_agy.NOT_FOR_AGY with its reason
RUNS = {
    "session-start-fetch", "session-start-stream-directives", "block-vault-store-read", "block-sensitive-staging",
    "block-gh-invalid-json-flag", "block-repo-create-outside-airuleset", "block-history-rewrite",
    "block-foreign-airuleset-write", "pre-push-lint", "pre-push-test-check", "block-test-skips",
    "block-ungated-issue-filing", "block-blind-label-flip", "block-ops-wait-without-waiting-on",
    "pre-deploy-clean-tree", "pre-push-base-sync", "block-destructive-remote", "block-manual-remote-drain",
    "block-broad-pkill", "block-root-recursive-grep", "block-heavy-build-toolchain",
    "block-project-account-local-installs", "block-dante-change-outside-dcontroller", "block-rig-ssh-polling",
    "block-unscoped-tmux-kill", "block-close-with-open-checklist", "block-commit-without-design",
    "inject-situational-rule", "pre-write-script-check", "block-frontend-framework", "post-push-ci-cleanup",
    "post-record-design-comment", "check-frontend-framework-state", "stop-check-status-marker",
    "stop-check-question-quality", "stop-check-owner-language", "clear-question-dedup",
}
# these run only on tools or events agy does not have
NO_EVENT = {"pre-ask-auto-answer", "block-banned-model", "block-meeting-analysis-delegation", "mcp-access-record",
            "notify-discord", "subagent-stop-check-bg-work", "subagent-stop-check-run-card",
            "subagent-stop-check-design", "subagent-stop-check-lane-return"}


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
        doc = json.loads((ROOT / "settings/hooks.json").read_text())
        names = {re.search(r"/hooks/([\w-]+)\.sh", h["command"]).group(1)
                 for groups in doc.get("hooks", doc).values() for g in groups for h in g["hooks"]}
        self.assertEqual(names, RUNS | NO_EVENT | set(cli_agy.NOT_FOR_AGY))
        self.assertFalse(RUNS & set(cli_agy.NOT_FOR_AGY))

    def test_the_adapter_runs_what_is_decided(self):
        got = {n for ev in ("PreToolUse", "PostToolUse") for t, _ in cli_agy.TOOLS.values()
               for n, _ in cli_agy.checks_for(ev, t)}
        got |= {n for ev in ("SessionStart", "Stop", "UserPromptSubmit") for n, _ in cli_agy.checks_for(ev)}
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


class Adapter(unittest.TestCase):
    def setUp(self):
        self.dir = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (self.dir / "home").mkdir()

    def call(self, event, program=ROOT / "agy/hook_adapter.py", **agy):
        payload = {"conversationId": "c1", "cwd": str(self.dir), "workspacePaths": [str(self.dir)], **agy}
        p = subprocess.run([sys.executable, "-I", str(program), event], input=json.dumps(payload), text=True,
                           capture_output=True, timeout=120,
                           env={**os.environ, "HOME": str(self.dir / "home"), "AIRULESET_AGY_STATE": str(self.dir / "s")})
        self.assertEqual(p.returncode, 0, p.stderr)
        return json.loads(p.stdout)

    def tool(self, name, program=ROOT / "agy/hook_adapter.py", **args):
        return self.call("PreToolUse", program, toolCall={"name": name, "args": args})

    def copy(self, **scripts):
        """A checkout with these scripts in place of every hook."""
        repo = self.dir / "repo"
        for d in ("agy", "hooks", "settings"):
            (repo / d).mkdir(parents=True)
        for f in ("cli_agy.py", "agy/hook_adapter.py"):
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

    def stop(self, *replies, **agy):
        t = self.dir / "transcript.jsonl"
        rows = [{"source": "USER_EXPLICIT", "type": "USER_INPUT", "content": "ahoj"}]
        rows += [{"source": "MODEL", "type": "PLANNER_RESPONSE", "content": r} for r in replies]
        t.write_text("".join(json.dumps(r) + "\n" for r in rows))
        return self.call("Stop", transcriptPath=str(t), **{"terminationReason": "NO_TOOL_CALL", **agy})

    def test_the_last_message_is_checked_once(self):
        bad = self.stop("✅ DONE: hotovo", "Mám to teraz nasadiť?")
        self.assertEqual(bad["decision"], "continue")
        self.assertIn("marker", bad["reason"])
        self.assertEqual(self.stop("Mám to teraz nasadiť?", continuationActive=True), {"decision": "stop"})
        self.assertEqual(self.stop("Mám to teraz nasadiť?", terminationReason="ERROR"), {"decision": "stop"})
        self.assertEqual(self.stop("rozmýšľam", "Test prešiel.\n\n✅ DONE: hotovo"), {"decision": "stop"})


class Inbox(unittest.TestCase):
    def test_a_message_waits_and_is_handed_over_once(self):
        with tempfile.TemporaryDirectory() as home:
            def run(*args, code=None):
                cmd = [sys.executable, "-I", str(ROOT / "agy/peer_inbox.py"), *args]
                if code:
                    cmd = [sys.executable, "-c", code]
                return subprocess.run(cmd, input="{}", text=True, capture_output=True, check=True, timeout=60,
                                      cwd=ROOT, env={**os.environ, "HOME": home}).stdout
            run(code="import sys; sys.path.insert(0, 'agy'); import peer_inbox as p; "
                     "p.enqueue_message('<b>pozri tiket</b>', {'from': 'vstack', 'trust': 'linked'})")
            text = json.loads(run("hook-pre-invocation"))["injectSteps"][0]["userMessage"]
            self.assertIn("NOT FROM THE OWNER", text)
            self.assertIn('from="vstack"', text)
            self.assertIn("&lt;b&gt;pozri tiket", text)
            self.assertEqual(json.loads(run("hook-stop")), {"decision": "stop"})


if __name__ == "__main__":
    unittest.main()
