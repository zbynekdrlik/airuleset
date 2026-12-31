"""#1639: agy on a stream box (david5): the guards of streams, of Odoo and of the project itself, the project's
instructions and skills, a loop that its owner ends, questions that reach the person."""
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
import uuid
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "agy"))
sys.path.insert(0, str(ROOT / "tests"))

import airuleset  # noqa: E402
import area_rules  # noqa: E402
import cli_agy  # noqa: E402
import cli_switch  # noqa: E402
import hook_adapter  # noqa: E402
import loop  # noqa: E402
import notify  # noqa: E402
import watchdog  # noqa: E402
from _hook_state_cleanup import sweep_session_files  # noqa: E402

STREAM = "<!-- airuleset:authority=fork-no-merge -->\n"


class Project(unittest.TestCase):
    """A project of a stream, and the program agy starts at its events."""

    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.dir = self.home / "devel/p"
        (self.dir / ".claude").mkdir(parents=True)
        (self.home / ".claude").mkdir()
        (self.dir / "CLAUDE.md").write_text(STREAM + "PROJECT TEXT\n")
        self.sid = "agy1639-%s" % uuid.uuid4().hex[:10]
        self.addCleanup(sweep_session_files, self.sid)

    def call(self, event, **agy):
        given = {"conversationId": self.sid, "rootConversationId": self.sid, "cwd": str(self.dir), "workspacePaths": [str(self.dir)], **agy}
        p = subprocess.run([sys.executable, "-I", str(ROOT / "agy/hook_adapter.py"), event], input=json.dumps(given), text=True,
                           capture_output=True, timeout=120,
                           env={**os.environ, "HOME": str(self.home), "AIRULESET_AGY_STATE": str(self.home / "s"), "TMUX_PANE": "",
                                "DISCORD_NOTIFY_DRYRUN": "1", "ND_DRYRUN_FILE": str(self.home / "sent"), "AIRULESET_NOTIFY_OWNER": "david"})
        self.assertEqual(p.returncode, 0, p.stderr)
        return json.loads(p.stdout)

    def command(self, text):
        return self.call("PreToolUse", toolCall={"name": "run_command", "args": {"CommandLine": text}})

    def notes(self):
        return json.dumps(self.call("PreInvocation", invocationNum=1), ensure_ascii=False)

    def hook(self, name, body, where="settings.local.json", event="PreToolUse", matcher="Bash", **more):
        """One of the project's own."""
        (self.dir / ".claude/hooks").mkdir(exist_ok=True)
        (self.dir / ".claude/hooks" / name).write_text("#!/bin/bash\n" + body)
        (self.dir / ".claude/hooks" / name).chmod(0o755)
        f = self.dir / ".claude" / where
        doc = json.loads(f.read_text()) if f.exists() else {"hooks": {}}
        doc["hooks"].setdefault(event, []).append({"matcher": matcher, "hooks": [
            {"type": "command", "command": "$CLAUDE_PROJECT_DIR/.claude/hooks/" + name, **more}]})
        f.write_text(json.dumps(doc))


class Guards(Project):
    def test_a_stream_does_not_merge_past_the_gatekeeper(self):
        got = self.command("gh pr merge 42 --merge")
        self.assertEqual((got["decision"], "stream_merge_guard" in got.get("reason", "")), ("deny", True), got)
        (self.dir / "CLAUDE.md").write_text("PROJECT TEXT\n")
        self.assertNotIn("block-stream-direct-pr-merge", self.command("gh pr merge 42 --merge").get("reason", ""))      # full authority

    def test_nothing_is_left_out_because_of_whom_it_is_for(self):
        """A guard finds out itself whether it is meant, as in Claude Code."""
        for name in ("block-stream-direct-pr-merge", "block-gk-request-without-selfservice", "block-handoff-without-composer",
                     "block-fork-no-merge-issue-close", "block-subdev-ssh-misuse", "stop-check-bounce-unhandled",
                     "block-prod-write-without-notification-budget", "block-discuss-archive", "block-discuss-thread-name",
                     "block-odoo-message-post-without-html", "block-client-board-doctrine", "notify-discord-pending"):
            self.assertNotIn(name, cli_agy.NOT_FOR_AGY)

    def test_the_guards_of_the_project_refuse(self):
        self.hook("no-main.sh", 'grep -q "merge main" && { echo "NOT INTO MAIN in $CLAUDE_PROJECT_DIR" >&2; exit 2; }\nexit 0\n')
        got = self.command("git merge main")
        self.assertEqual(got["decision"], "deny")
        self.assertIn("NOT INTO MAIN in %s" % self.dir, got["reason"])
        self.assertEqual(self.command("ls"), {"decision": "allow"})

    def test_both_settings_files_and_only_the_named_tool(self):
        self.hook("a.sh", "cat > /dev/null; echo A >&2; exit 2\n", matcher="Write|Edit", where="settings.json")
        self.hook("b.sh", 'cat > /dev/null; echo \'{"hookSpecificOutput": {"permissionDecision": "deny", "permissionDecisionReason": "B"}}\'\n')
        got = self.call("PreToolUse", toolCall={"name": "write_file", "args": {"Path": str(self.dir / "x"), "Content": "x"}})
        self.assertEqual((got["decision"], got["reason"].strip()), ("deny", "A"))
        self.assertEqual(self.command("ls"), {"decision": "deny", "reason": "B"})

    def test_a_broken_guard_of_the_project_lets_go_and_is_told(self):
        self.hook("c.sh", "echo broken >&2; exit 1\n")
        self.assertEqual(self.command("ls"), {"decision": "allow"})
        self.assertIn("c.sh", self.notes())

    def test_a_settings_file_that_cannot_be_read_is_told_and_locks_nobody_out(self):
        (self.dir / ".claude/settings.local.json").write_text('{"hooks": ')
        self.assertEqual(self.command("ls"), {"decision": "allow"})
        self.assertIn("settings.local.json", self.notes())
        for odd in ('[]', '{"hooks": []}', '{"hooks": {"PreToolUse": [1, {"hooks": "x"}, {"matcher": "(", "hooks": []}]}}', '{"hooks": null}', '{"hooks": {"PreToolUse": 5}}',
                    *('{"hooks": {"PreToolUse": [{"hooks": [{"type": "command", %s}]}]}}' % h for h in (
                        '"command": null', '"command": ""', '"command": 5', '"command": "exit 0", "timeout": 1e999', '"command": "exit 0", "timeout": "x"'))):
            (self.dir / ".claude/settings.local.json").write_text(odd)
            self.assertEqual(self.command("ls"), {"decision": "allow"}, odd)

    def test_an_odd_entry_costs_only_itself(self):
        self.hook("no.sh", "echo NO >&2; exit 2\n")
        f = self.dir / ".claude/settings.local.json"
        doc = json.loads(f.read_text())
        doc["hooks"]["PreToolUse"][:0] = [1, {"matcher": "(", "hooks": []}, {"hooks": [{"type": "command"}, {"type": "prompt", "command": "exit 2"}]}]
        f.write_text(json.dumps(doc))
        self.assertEqual(self.command("ls")["reason"].strip(), "NO")

    def test_whom_a_matcher_means(self):
        """The rules of Claude Code's own documentation."""
        for matcher, target, want in (("Bash, Write", "Write", True), ("Bash | Write", "Bash", True), ("Write|Edit", "Write", True), ("Bas", "Bash", False),
                                      ("^Ba", "Bash", True), ("(Edit|Bas)", "Bash", True), ("mcp__.*__Call", "mcp__fleet__Call", True), ("", "Bash", True),
                                      ("*", "Bash", True), ("startup", "startup", True), ("compact", "startup", False), ("mcp__a-b", "mcp__a-b", True)):
            self.assertEqual(cli_agy.meant(matcher, target), want, (matcher, target))

    def test_every_event_and_every_part_of_an_edit(self):
        self.hook("start.sh", "cat > /dev/null; echo STARTED\n", event="SessionStart", matcher="startup")
        self.hook("later.sh", "cat > /dev/null; echo COMPACTED\n", event="SessionStart", matcher="compact")
        told = json.dumps(self.call("SessionStart")) + self.notes()
        self.assertEqual(("STARTED" in told, "COMPACTED" in told), (True, False))
        self.hook("words.sh", 'grep -q "ahoj" && echo "WORDS READ"\n', event="UserPromptSubmit", matcher="nobody")       # it has no matcher
        self.assertIn("WORDS READ", json.dumps(self.call("PreInvocation", invocationNum=0, lastUserInput="ahoj")))
        self.hook("after.sh", "cat > /dev/null; echo n >> %s/after; exit 2\n" % self.home, event="PostToolUse", matcher="Bash")
        run = {"name": "run_command", "args": {"CommandLine": "ls"}}
        self.call("PostToolUse", toolCall=run, result="x", error="exit 1")           # a failed call has another event in Claude Code
        self.assertFalse((self.home / "after").exists())
        self.call("PostToolUse", toolCall=run, result="x")
        self.assertEqual((self.home / "after").read_text(), "n\n")
        self.hook("part.sh", 'grep -q SECOND && { echo "SECOND PART" >&2; exit 2; }; exit 0\n', matcher="Edit")
        got = self.call("PreToolUse", toolCall={"name": "multi_replace_file_content", "args": {"TargetFile": str(self.dir / "x"), "ReplacementChunks": [
            {"TargetContent": "a", "ReplacementContent": "b"}, {"TargetContent": "c", "ReplacementContent": "SECOND"}]}})
        self.assertEqual((got["decision"], got["reason"].strip()), ("deny", "SECOND PART"))

    def test_the_folder_of_the_project_is_named_from_a_folder_below(self):
        self.hook("where.sh", 'echo "$CLAUDE_PROJECT_DIR" >&2; exit 2\n')
        (self.dir / "sub").mkdir()
        got = self.call("PreToolUse", cwd=str(self.dir / "sub"), toolCall={"name": "run_command", "args": {"CommandLine": "ls"}})
        self.assertEqual(got["reason"].strip(), str(self.dir))

    def test_one_that_must_not_fail_refuses(self):
        self.hook("must.sh", "echo broken >&2; exit 1\n", onFailure="block")
        got = self.command("ls")
        self.assertEqual((got["decision"], "must.sh" in got["reason"]), ("deny", True), got)

    def test_a_slow_guard_of_the_project_is_cut_off(self):
        self.hook("slow.sh", "sleep 20\n", timeout=1)
        self.assertEqual(self.command("ls"), {"decision": "allow"})
        self.assertIn("slow.sh", self.notes())
        limits = {}
        for name, more in (("never.sh", {"timeout": 600}), ("none.sh", {}), ("own.sh", {"timeout": 7})):
            self.hook(name, "exit 0\n", **more)
        for command, seconds, late, broken in cli_agy.project_checks(self.dir, "PreToolUse", "Bash")[0]:
            limits[command.split("/")[-1]] = (seconds, late, broken)
        # Claude Code would wait up to ten minutes: one that is cut off sooner than that has not decided, so the call waits too
        self.assertEqual(limits, {"slow.sh": (1, False, False), "never.sh": (cli_agy.PROJECT_HOOK_MAX, True, False),
                                  "none.sh": (cli_agy.PROJECT_HOOK_MAX, True, False), "own.sh": (7, False, False)})
        given = {"hook_event_name": "PreToolUse", "cwd": str(self.dir)}
        for late, want in ((True, 0), (False, 2)):
            got = hook_adapter.run("hangs.sh", 1, given, str(self.dir), "sleep 20", late)
            self.assertIn("hangs.sh did not finish in 1 s", got[want])
        for event, more, strict in (("PostToolUse", {}, (False, False)), ("PostToolUse", {"onFailure": "block"}, (True, True)),
                                    ("Stop", {"onFailure": "block"}, (False, False))):         # after the call only its author's word counts
            self.hook("x.sh", "exit 0\n", event=event, **more)
            self.assertEqual(tuple(cli_agy.project_checks(self.dir, event, "")[0][-1][2:]), strict, (event, more))
        hooks = json.loads(cli_agy.plugin_files("p", [])["hooks.json"])["airuleset"]
        for event, groups in hooks.items():
            for step in groups[0].get("hooks", groups):
                self.assertGreater(step["timeout"], cli_agy.PROJECT_HOOK_MAX, event)


class Text(Project):
    def always(self):
        return "\n".join(area_rules.always(self.dir, self.home, []))

    def test_claude_md_stands_in_for_a_missing_agents_md(self):
        """As a rule of the plugin, which stays when agy compacts the conversation."""
        rule = self.home / cli_agy.PLUGIN / "rules/airuleset-project.md"
        self.enterContext(mock.patch.dict(cli_agy.AGY_ACCOUNTS, {"p": (None, "devel/p")}))
        cli_agy.install_step([], "p", self.home)
        self.assertTrue(rule.read_text().startswith(cli_agy.RULE_HEADER))
        self.assertIn("PROJECT TEXT", rule.read_text())
        (self.dir / "CLAUDE.md").write_text("ž" * cli_agy.RULE_FILE_MAX)
        cli_agy.install_step([], "p", self.home)
        self.assertLess(len(rule.read_bytes()), 24_000)
        self.assertIn("read it", rule.read_text())
        for name in ("AGENTS.md", "GEMINI.md"):              # agy reads these itself
            (self.dir / name).write_text("x")
            cli_agy.install_step([], "p", self.home)
            self.assertFalse(rule.exists(), name)
            (self.dir / name).unlink()
        (self.dir / "CLAUDE.md").unlink()
        cli_agy.install_step([], "p", self.home)
        self.assertFalse(rule.exists())
        self.enterContext(mock.patch.object(cli_agy, "project_text", side_effect=PermissionError("x")))
        got = cli_agy.install_step([], "p", self.home)
        self.assertEqual(sum("instructions are missing" in ln for ln in got), 1, got)

    def test_what_the_account_leaves_out_stays_out(self):
        rules = self.dir / ".claude/rules"
        rules.mkdir()
        for name in ("lenses.md", "lenses-2.md", "all.md"):
            (rules / name).write_text("RULE " + name)
        (rules / "lenses-ui.md").write_text("---\npaths: ui/**\n---\nRULE")
        settings = self.home / ".claude/settings.json"
        for glob in ("**/.claude/rules/lenses*.md", "%s/.claude/rules/lenses*.md" % self.dir):
            settings.write_text(json.dumps({"claudeMdExcludes": [glob, 5]}))
            self.assertEqual([n for n in ("lenses.md", "lenses-2.md", "all.md") if "RULE " + n in self.always()], ["all.md"], glob)
            self.assertEqual(area_rules.for_file(self.dir, self.home, "ui/a.ts", []), [])
        for odd in ("{", "[]", '{"claudeMdExcludes": "x"}', '{"claudeMdExcludes": ["*.md"]}'):         # the last one means no absolute path
            settings.write_text(odd)
            self.assertIn("RULE lenses.md", self.always(), odd)


class Loop(unittest.TestCase):
    def left(self, count, who="fork-no-merge", rc=0):
        self.asked = []

        def ask(argv, cwd):
            self.asked.append(argv[0])
            return (0, count) if "--left" in argv else (rc, who) if "authority" in argv else (0, "main") if "view" in argv else (0, "[]")
        return loop.left("/p", ask)

    def test_a_stream_takes_its_own_tickets(self):
        for who in ("fork-no-merge", "branch-merge"):
            line, why = self.left("I=2 U=1 W=0 M=1", who)
            self.assertIn("slice-quals --list", why)
            self.assertNotIn("core-quals", why)
            self.assertEqual(line, "I=2 U=1 W=0 M=1")
        self.assertIn("core-quals --list", self.left("I=2 U=1 W=0", "full")[1])

    def test_a_stream_loop_has_no_end_of_its_own(self):
        for count in ("I=0 U=0 W=0", "I=0 U=1 W=0", "I=0 U=0 W=0 M=1"):
            self.assertIn("stream-wait", self.left(count)[1], count)
            self.assertNotIn("gh", self.asked)
        self.assertIsNone(self.left("I=0 U=0 W=0", "full")[1])

    def stops(self, *turns, count="I=1 U=0 W=0"):
        """Each turn: (seconds since the last one, does a command still run, its commands or (tool, input))."""
        path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "loop.jsonl"
        loop.typed(path, "/autopilot")
        now, out, self.path = 1_000_000.0, [], path

        def ask(argv, cwd):
            return 0, count if "--left" in argv else "fork-no-merge"
        for gap, runs, *commands in turns:
            now += gap
            rows = [{"type": "assistant", "timestamp": "%d" % now, "message": {"content": [
                {"type": "tool_use", "name": c[0], "input": c[1]} if isinstance(c, tuple) else
                {"type": "tool_use", "name": "Bash", "input": {"command": c}} for c in commands]}}]
            out.append(loop.at_stop(path, {"fullyIdle": not runs, "cwd": "/p"}, rows, ask, now))
        return out

    def rests(self):
        return bool(loop.kept(self.path).get("rests"))

    def test_waits_that_end_at_once_let_the_loop_rest(self):
        """`stream-wait` refuses in seconds while a ticket can move; each end wakes agy again, which costs quota."""
        wait = "python3 airuleset.py stream-wait"
        self.stops(*[(20, True, wait)] * loop.QUICK)
        self.assertFalse(self.rests())
        for spin in ((20, True, wait), (20, True, "gh issue list", wait), (20, True, "python3 airuleset.py slice-quals --list", ("Read", {}), wait)):
            self.assertEqual(set(self.stops(*[spin] * (loop.QUICK + 1), (20, False, "ls"))), {None})
            self.assertTrue(self.rests(), spin)
        loop.typed(self.path, "pokračuj")
        self.assertFalse(self.rests() or loop.kept(self.path)["quick"])

    def test_a_loop_that_works_does_not_fall_asleep(self):
        wait = "python3 airuleset.py stream-wait"
        for turns in ([(loop.QUICK_S, True, wait)], [(20, True, "make test")], [(3600, False, "git commit -m x"), (15, True, wait), (15, True, "ls")],
                      [(90, True, "git commit -qm x", wait)], [(20, True, "git push && " + wait)], [(20, True, "gh issue comment 5 --body-file x", wait)],
                      [(20, True, ("Edit", {}), wait)], [(20, True, ("Write", {}), wait)], [(20, True, ("mcp__fleet__Call", {}), wait)],
                      [(60, False, ("Edit", {})), (15, True, wait)]):
            self.stops(*turns * (loop.QUICK + 3))              # fewer than SAME, which is another rule
            self.assertFalse(self.rests(), turns)

    def test_a_quiet_stream_waits_for_days(self):
        """An hour of waiting between two equal answers is no circle."""
        got = self.stops(*[(3600, False), (5, True, "python3 airuleset.py stream-wait")] * (loop.SAME + 5), count="I=0 U=1 W=0")
        self.assertEqual({bool(w) for w in got[::2]}, {True})
        self.assertFalse(self.rests())

    def test_an_unknown_authority_is_not_the_end(self):
        for who, rc in (("", 0), ("full", 1), ("Traceback", 0)):
            self.assertIsNotNone(self.left("I=0 U=0 W=0", who, rc)[1], who)


class Install(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.config = self.home / ".gemini/config"

    def servers(self):
        return json.loads((self.home / cli_agy.PLUGIN / "mcp_config.json").read_text())["mcpServers"]

    def skills(self):
        return [e["path"] for e in json.loads((self.config / "skills.json").read_text())["entries"]]

    def test_david5(self):
        (self.home / "devel/odoo/odoo-erp/.claude/skills").mkdir(parents=True)
        entry = {"command": "npx", "args": ["-y", "x"], "env": {"A": "1"}}
        (self.home / ".claude.json").write_text(json.dumps({"mcpServers": {"playwright": entry, "other": {"command": "y"}}}))
        self.assertIn("changed", cli_agy.install_step([], "david5", self.home)[0])
        self.assertEqual(self.servers(), {"playwright": entry})                    # no peer links, no peer server
        self.assertEqual(self.skills(), ["~/.claude/skills", "~/devel/odoo/odoo-erp/.claude/skills"])
        self.assertEqual(cli_agy.install_step([], "david5", self.home), [cli_agy.install_step([], "david5", self.home)[0]])
        self.assertIn(" 0 changed", cli_agy.install_step([], "david5", self.home)[0])
        self.config.joinpath("skills.json").write_text(json.dumps({"entries": [
            {"path": str(self.home / ".claude/skills")}, {"path": "~/devel/odoo/odoo-erp/.claude/skills/"}]}))
        cli_agy.install_step([], "david5", self.home)
        self.assertEqual(len(self.skills()), 2)                                    # however they are written
        self.assertIn("switch-program", airuleset.skill_names_for_user("david5"))

    def test_a_project_without_skills_and_an_odd_claude_json(self):
        (self.home / ".claude.json").write_text("{")
        got = cli_agy.install_step([], "songplayer", self.home)
        self.assertEqual((list(self.servers()), self.skills()), (["peer"], ["~/.claude/skills"]))
        self.assertEqual(sum(".claude.json" in ln for ln in got), 1, got)
        for odd in ("[]", '{"mcpServers": []}', '{"mcpServers": {"playwright": 1}}', "{}"):
            (self.home / ".claude.json").write_text(odd)
            cli_agy.install_step([], "songplayer", self.home)
            self.assertEqual(list(self.servers()), ["peer"], odd)

    def test_the_program_can_read_what_it_starts_only_itself(self):
        self.addCleanup(os.umask, os.umask(0o022))
        config = self.home / cli_agy.PLUGIN / "mcp_config.json"
        config.parent.mkdir(parents=True)
        config.write_text("{}")                        # one of an earlier release, readable for others
        config.with_name(".mcp_config.json.tmp").write_text("")
        cli_agy.install_step([], "david5", self.home)
        self.assertEqual(config.stat().st_mode & 0o077, 0)


class Watch(unittest.TestCase):
    """What the watchdog makes of a question and of finished work of agy, which keeps no transcript of Claude Code."""

    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.projects, self.state = self.home / ".claude/projects", self.home / cli_switch.STATE
        self.work = self.home / "devel/p"
        for d in (self.projects, self.state, self.work):
            d.mkdir(parents=True)
        self.now = time.time()
        self.map = str(self.home / "q.json")
        self.enterContext(mock.patch.object(notify, "_questions_path", lambda: self.map))

    def iso(self, ago):
        return datetime.fromtimestamp(self.now - ago, timezone.utc).isoformat().replace("+00:00", "Z")

    def asked(self, sid="agy-1", ago=3600):
        notify.record_question("1", "7", sid, str(self.work), now=self.now - ago, path=self.map, question="Doplniť šarže?")

    def open(self):
        watchdog.prune_answered_questions(self.now, projects_dir=str(self.projects))
        return "1" in notify.load_questions(self.map)

    def typed(self, words, ago=60, sid="agy-1", at=None):
        loop.keep(self.state / ("prompt-%s.jsonl" % sid), {"words": words, "at": self.iso(ago) if at is None else at})

    def claude(self, words, ago=60, sid="c-1"):
        folder = self.projects / watchdog.encode_project_dir(str(self.work))
        folder.mkdir(exist_ok=True)
        with open(folder / (sid + ".jsonl"), "a") as f:
            f.write(json.dumps({"type": "user", "timestamp": self.iso(ago), "promptSource": "typed", "message": {"content": words}}) + "\n")
        os.utime(f.name, (self.now - ago, self.now - ago))

    def test_words_in_agy_answer_the_question(self):
        self.asked()
        self.assertTrue(self.open())
        self.typed("skôr", ago=7200)
        self.assertTrue(self.open())
        for machine in (loop.GO_ON, loop.REOPENED, cli_switch.first_message("claude", "agy", True, "x"), cli_switch.first_message("claude", "agy", False, "x"),
                        "agy crashed and this session was started again. Go on with your work.",
                        "The computer was restarted and this session was started again. Go on with your work.",
                        "/autopilot", "/autopilot stop", "/config"):
            self.typed(machine)
            self.assertTrue(self.open(), machine)
        self.typed("doplň ich")
        self.assertFalse(self.open())

    def test_words_in_a_second_conversation_of_agy_answer_nothing(self):
        self.asked()
        self.typed("skôr", ago=7200)
        loop.keep(cli_switch.last_file(self.home, self.work), {"conversation": "agy-9"})
        self.typed("iná práca", sid="agy-9")
        self.assertTrue(self.open())

    def test_an_odd_time_of_a_question_stops_nothing(self):
        self.asked()
        doc = json.loads(Path(self.map).read_text())
        doc = {"0": {**doc["1"], "ts": "včera", "session": "gone"}, **doc}
        Path(self.map).write_text(json.dumps(doc))
        self.typed("doplň ich")
        self.assertFalse(self.open())

    def test_the_time_of_words_that_a_long_turn_pushed_out(self):
        self.asked()
        self.typed("doplň ich", at="")
        self.assertFalse(self.open())

    def test_an_answer_after_the_program_was_switched(self):
        self.asked()
        self.claude("staré", ago=7200)
        self.claude(cli_switch.first_message("agy", "claude", False, "x"))
        self.assertTrue(self.open())
        self.claude("doplň ich", ago=30)
        self.assertFalse(self.open())
        self.claude("robím", ago=9000, sid="c-2")
        self.asked(sid="c-2")
        self.assertTrue(self.open())
        loop.keep(cli_switch.last_file(self.home, self.work), {"conversation": "agy-9"})
        self.typed("áno", sid="agy-9")
        self.assertFalse(self.open())

    def test_words_in_another_window_of_claude_answer_nothing(self):
        self.claude("robím", ago=9000, sid="c-2")
        self.asked(sid="c-2")
        self.claude("iná práca", ago=30, sid="c-3")
        self.assertTrue(self.open())

    def test_finished_work_is_told_only_when_agy_stands(self):
        for here, sent in (({"busy": True, "idle": True}, 0), ({"busy": False, "idle": False}, 0), ({"busy": False, "idle": True}, 1), (None, 1)):
            prefix, said = str(self.home / "pend-"), []
            Path(prefix + "agy-1").write_text("✅ hotovo, nasadené")
            os.utime(prefix + "agy-1", (self.now - 500, self.now - 500))
            f = self.state / "here-agy-1.jsonl"
            f.unlink(missing_ok=True)
            if here:
                loop.keep(f, {**here, "event": "PreInvocation", "at": self.now - 400, "conversation": "agy-1"})
            watchdog.deliver_pending_done(self.now, lambda text, **kw: said.append(text) or "sent", str(self.projects), account_owner="david",
                                          pending_prefix=prefix, bg_check=lambda cwd: False)
            self.assertEqual((len(said), os.path.exists(prefix + "agy-1")), (sent, False), here)

    def test_a_turn_that_has_just_ended_keeps_its_word(self):
        """The mark is written during the checks, before agy is noted as idle."""
        prefix = str(self.home / "pend-")
        Path(prefix + "agy-1").write_text("✅ hotovo")
        loop.keep(self.state / "here-agy-1.jsonl", {"busy": True, "idle": True, "event": "PreInvocation", "at": self.now, "conversation": "agy-1"})
        watchdog.deliver_pending_done(self.now, lambda *a, **kw: self.fail("too early"), str(self.projects), pending_prefix=prefix, bg_check=lambda cwd: False)
        self.assertTrue(os.path.exists(prefix + "agy-1"))


class Question(Project):
    def test_a_loop_at_rest_is_told_to_the_one_that_a_command_woke(self):
        self.call("PreInvocation", invocationNum=0, lastUserInput="/autopilot")
        self.assertNotIn("rests until", json.dumps(self.call("PreInvocation", invocationNum=0, lastUserInput="/autopilot")))
        loop.keep(self.home / ("s/loop-%s.jsonl" % self.sid), {"rests": True})
        self.assertIn("rests until", json.dumps(self.call("PreInvocation", invocationNum=0, lastUserInput="/autopilot")))
        self.assertNotIn("rests until", json.dumps(self.call("PreInvocation", invocationNum=0, lastUserInput="pokračuj")))

    def test_a_question_reaches_the_person(self):
        t = self.home / "t.jsonl"
        ask = ("**Otázka — projekt Granč ERP (sklad a výroba):** Import skončil a v sklade chýbajú dve šarže. "
               "Treba rozhodnúť, či sa doplnia ručne.\n\n• **doplniť (odporúčam)** — hneď\n• **počkať** — do pondelka\n\n"
               "❓ NEEDS YOU: Doplniť dve chýbajúce šarže ručne?")
        t.write_text("".join(json.dumps(r) + "\n" for r in (
            {"source": "USER_EXPLICIT", "type": "USER_INPUT", "content": "skontroluj import", "created_at": "2026-12-31T10:00:00Z"},
            {"source": "MODEL", "type": "PLANNER_RESPONSE", "content": ask})))
        self.assertEqual(self.call("Stop", transcriptPath=str(t), terminationReason="NO_TOOL_CALL", fullyIdle=True), {"decision": "stop"})
        self.assertIn("Doplniť dve chýbajúce šarže", (self.home / "sent").read_text())


if __name__ == "__main__":
    unittest.main()
