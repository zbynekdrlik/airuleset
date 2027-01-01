"""#1631: agy as a full stand-in: the loop, the rules of an area, the footer, the switch of a window."""
import fcntl
import json
import os
import pty
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import termios
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "agy"))

import airuleset  # noqa: E402
import area_rules  # noqa: E402
import cli_agy  # noqa: E402
import cli_switch  # noqa: E402
import loop  # noqa: E402
import statusline  # noqa: E402
import watchdog  # noqa: E402
from watchdog.resurrect import pane_is_bare_idle  # noqa: E402


def row(who, text="", tool=False, at="2026-12-29T20:00:00Z", **more):
    blocks = [{"type": "text", "text": text}] + ([{"type": "tool_use", "name": "Bash", "input": {}}] if tool else [])
    return {"type": who, "timestamp": at, "message": {"content": text if who == "user" else blocks}, **more}


class Tmp(unittest.TestCase):
    def setUp(self):
        self.dir = Path(self.enterContext(tempfile.TemporaryDirectory()))


class Loop(Tmp):
    def setUp(self):
        super().setUp()
        self.path, self.asked, self.calls = self.dir / "loop.jsonl", [], 0

    def says(self, left="I=0 U=0 W=0", runs=(("CI", "success"),), rc=0, branch="main"):
        """`runs` of the newest commit, newest first; None stands for a run that has not ended."""
        rows = [{"headSha": "b", "workflowName": n, "status": "completed" if c else "in_progress", "conclusion": c or ""} for n, c in runs]
        rows += [{"headSha": "a", "workflowName": "CI", "status": "completed", "conclusion": "failure"},
                 {"headSha": "a", "workflowName": "Nightly", "status": "completed", "conclusion": "failure"}] if runs else []     # of an older commit

        def ask(argv, cwd):
            self.asked.append((argv, cwd))
            if "--left" in argv:
                return rc, left
            if "authority" in argv:
                return 0, "full"
            return (0 if branch else 1, branch) if "view" in argv else (0, json.dumps(rows)) if argv[argv.index("-b") + 1] == "main" else (1, "")
        return ask

    def stop(self, ask, tool=True, **agy):
        self.calls += tool
        rows = [row("assistant", "x", tool=True, at="2026-12-29T20:%04d" % self.calls)]
        return loop.at_stop(self.path, {"cwd": "/p/sub", "workspacePaths": ["/p"], "fullyIdle": True, **agy}, rows, ask)

    def test_only_the_typed_command_starts_it(self):
        for text in ("oprav to", "pozri /autopilot", "/autopilots", "/autopilot-x", "/autopilot status", "/autopilot status?", "/goal all tests pass", "", None):
            self.assertIsNone(loop.typed(self.path, text), text)
            self.assertFalse(self.path.exists(), text)
        self.assertIsNone(self.stop(self.says("I=3 U=0 W=0")))
        for text in ("/autopilot", " /autopilot\n", "/autopilot manual", "/autopilot You take over this window"):
            self.path.unlink(missing_ok=True)
            self.assertIn("already runs", loop.typed(self.path, text), text)
            self.assertTrue(self.path.exists(), text)

    def test_the_owner_ends_it(self):
        self.assertIsNone(loop.typed(self.path, "/autopilot stop"))
        for text in ("/autopilot stop", "/autopilot stop.", "/autopilot Stop, prosim", "/autopilot STOP!", "/autopilot vypni", "/goal clear", "/autopilot (end)"):
            loop.typed(self.path, "/autopilot")
            self.assertIn("ended", loop.typed(self.path, text), text)
            self.assertFalse(self.path.exists(), text)

    def test_it_goes_on_until_all_is_zero_and_main_is_green(self):
        loop.typed(self.path, "/autopilot")
        for ask, word in ((self.says("I=3 U=1 W=0"), "core-quals"), (self.says("I=0 U=0 W=0 P=1"), "stream-wait` as a"),
                          (self.says("I=0 U=2 W=1"), "stream-wait` as a"), (self.says(runs=[("Pages", "success"), ("CI", "failure")]), "CI failure"),
                          (self.says(runs=[("Pages", "success"), ("CI", None)]), "CI runs"), (self.says(runs=[("CI", "cancelled")]), "CI cancelled"),
                          (self.says(branch=""), "unreadable"), (self.says("I=0 U=1 W=0\n  U without a ticket: Ktorý účet?"), "Ktorý účet?")):
            self.assertIn(word, self.stop(ask))
            self.assertTrue(self.path.exists(), word)
        self.assertEqual({cwd for _argv, cwd in self.asked}, {"/p"})
        self.assertIsNone(self.stop(self.says(runs=[("Deploy", "skipped"), ("CI", "success"), ("CI", "failure")])))
        self.assertFalse(self.path.exists())

    def test_no_count_is_not_the_end(self):
        loop.typed(self.path, "/autopilot")
        for ask in (self.says("stream-wait: the counts are unreadable", rc=1), self.says("I=0 U=0 W=0", rc=1), self.says("")):
            self.assertIn("no count", self.stop(ask))
        self.assertTrue(self.path.exists())

    def test_a_repository_without_ci_can_end(self):
        loop.typed(self.path, "/autopilot")
        self.assertIsNone(self.stop(self.says(runs=())))
        self.assertFalse(self.path.exists())

    def test_a_command_in_the_background_lets_the_turn_end(self):
        loop.typed(self.path, "/autopilot")
        self.assertIsNone(self.stop(self.says("I=3 U=0 W=0"), fullyIdle=False))
        self.assertTrue(self.path.exists())
        self.assertEqual(self.asked, [])

    def test_talk_without_work_rests_until_the_owner_speaks(self):
        loop.typed(self.path, "/autopilot")
        busy = self.says("I=3 U=0 W=0")
        self.assertTrue(self.stop(busy))
        got = [bool(self.stop(busy, tool=False)) for _ in range(loop.IDLE + 1)]
        self.assertEqual(got, [True] * (loop.IDLE - 1) + [False] * 2)
        self.assertTrue(loop.kept(self.path)["rests"])
        loop.typed(self.path, "pokračuj")
        self.assertFalse(loop.kept(self.path)["rests"])
        self.assertTrue(self.stop(busy, tool=False))

    def test_a_circle_with_the_same_answer_rests_too(self):
        loop.typed(self.path, "/autopilot")
        got = [bool(self.stop(self.says("gh: not logged in", rc=1))) for _ in range(loop.SAME + 2)]
        self.assertEqual(got, [True] * loop.SAME + [False] * 2)
        loop.typed(self.path, "/autopilot")
        for n in range(3 * loop.SAME):
            self.assertTrue(self.stop(self.says("I=%d U=0 W=0" % (1 + n % 2))), n)

    def test_a_cut_off_file_is_a_loop_that_runs(self):
        self.path.write_text("")
        self.assertTrue(self.stop(self.says("I=3 U=0 W=0")))
        self.path.write_text("")
        self.assertIsNone(loop.typed(self.path, "pokračuj"))

    def test_the_stop_hook_has_the_time_for_all_questions(self):
        self.assertGreaterEqual(cli_agy.LOOP_SECONDS, 4 * loop.SECONDS)
        hooks = json.loads(cli_agy.plugin_files("p", [])["hooks.json"])["airuleset"]
        self.assertEqual(hooks["Stop"][0]["timeout"], cli_agy._seconds("Stop") + cli_agy.LOOP_SECONDS)


class AreaRules(Tmp):
    def setUp(self):
        super().setUp()
        self.project, self.home = self.dir / "p", self.dir / "h"
        for folder in (self.project, self.home):
            (folder / ".claude/rules").mkdir(parents=True)

    def rule(self, name, text, root=None):
        ((root or self.project) / ".claude/rules" / name).write_text(text)

    def test_globs(self):
        for glob, yes, no in (("**/*.rs", ("a.rs", "x/y/a.rs"), ("a.rsx", "a.r")), ("src/**", ("src/a", "src/b/c"), ("xsrc/a", "src2/a")),
                              ("src/*.py", ("src/a.py",), ("src/b/a.py",)), ("*.{ts,tsx}", ("a.ts", "b/a.tsx"), ("a.t",)), ("/*.md", ("a.md",), ("b/a.md",)),
                              ("a?.py", ("ab.py",), ("a.py", "a/.py")), ("[!a-c]/*.py", ("d/x.py",), ("a/x.py", "-/b/x.py")), ("x+y.md", ("x+y.md",), ("xxy.md",))):
            for name, want in [(n, True) for n in yes] + [(n, False) for n in no]:
                self.assertEqual(bool(area_rules.pattern(glob).match(name)), want, (glob, name))

    def test_headers(self):
        for head, want in (('paths:\n  - "a/**"\n  - \'b\'\n', ["a/**", "b"]), ('paths: ["a", b]\n', ["a", "b"]), ("paths: a\n", ["a"]),
                           ("description: x\npaths:\n- a\nother: 1\n", ["a"]), ('paths: "**/*.{ts,tsx}"\n', ["**/*.{ts,tsx}"]),
                           ('paths:\n  - "a/**"  # note\n  - b\n', ["a/**", "b"]), ('paths: [\n  "a",\n  b/[cd].md\n]\nz: 1\n', ["a", "b/[cd].md"]), ("description: x\n", None)):
            self.assertEqual(area_rules.paths("---\n%s---\ntext" % head), want, head)
        self.assertIsNone(area_rules.paths("no header"))

    def test_a_rule_comes_once_with_a_file_it_is_for(self):
        self.rule("ui.md", '---\npaths:\n  - "ui/**"\n---\nUI RULE')
        self.rule("home.md", '---\npaths:\n  - "**/*.rs"\n---\nRUST RULE', self.home)
        seen = []
        self.assertEqual(area_rules.for_file(self.project, self.home, "src/a.py", seen), [])
        got = area_rules.for_file(self.project, self.home, str(self.project / "ui/a.rs"), seen)
        self.assertEqual([re.search("UI RULE|RUST RULE", t)[0] for t in got], ["UI RULE", "RUST RULE"])
        self.assertNotIn("paths:", "".join(got))
        self.assertEqual(area_rules.for_file(self.project, self.home, "ui/b.rs", seen), [])
        self.assertEqual(area_rules.for_file(self.project, self.home, "/etc/a.rs", []), [])

    def test_a_rule_without_paths_is_for_all_of_it(self):
        self.rule("all.md", "ALL RULE")
        self.rule("ui.md", "---\npaths: ui/**\n---\nUI RULE")
        seen = []
        self.assertIn("ALL RULE", "".join(area_rules.always(self.project, self.home, seen)))
        self.assertEqual(area_rules.always(self.project, self.home, seen), [])

    def test_a_long_rule_names_its_file(self):
        self.rule("big.md", "ž" * area_rules.MAX)
        text = area_rules.always(self.project, self.home, [])[0]
        self.assertLess(len(text.encode()), area_rules.MAX + 500)
        self.assertIn("big.md, read it", text)


class Adapter(Tmp):
    """The parts together, through the program agy starts."""

    pane = ""
    terminal = os.setsid                        # none, as for a program that starts it

    def in_a_window(self):
        """agy gets a terminal of its own from here on, as in a window."""
        ours, theirs = pty.openpty()
        self.addCleanup(os.close, ours)
        self.addCleanup(os.close, theirs)
        self.terminal = lambda: (os.setsid(), fcntl.ioctl(theirs, termios.TIOCSCTTY, 0))

    def call(self, event, **agy):
        given = {"conversationId": "c1", "rootConversationId": "c1", "cwd": str(self.dir), "workspacePaths": [str(self.dir)],
                 "transcriptPath": str(self.dir / "t.jsonl"), **agy}
        (self.dir / "home").mkdir(exist_ok=True)
        above = self.dir / "agy"                  # the hook looks for the program above it by this name
        above.write_text('#!/bin/bash\n"$@"\nexit $?\n')
        above.chmod(0o755)
        p = subprocess.run([str(above), sys.executable, "-I", str(ROOT / "agy/hook_adapter.py"), event], input=json.dumps(given), text=True, preexec_fn=self.terminal,
                           capture_output=True, timeout=120, env={**os.environ, "TMUX_PANE": self.pane, "HOME": str(self.dir / "home"),
                                                                  "AIRULESET_AGY_STATE": str(self.dir / "s"), "DISCORD_NOTIFY_DRYRUN": "1"})
        self.assertEqual(p.returncode, 0, p.stderr)
        return json.loads(p.stdout)

    def said(self, *rows):
        (self.dir / "t.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))

    def typed(self, text, at):
        return {"source": "USER_EXPLICIT", "type": "USER_INPUT", "content": text, "created_at": at}

    def test_the_rule_of_a_file_comes_before_the_next_step(self):
        (self.dir / ".claude/rules").mkdir(parents=True)
        (self.dir / ".claude/rules/ui.md").write_text("---\npaths: ui/**\n---\nUI RULE")
        self.call("PostToolUse", toolCall={"name": "read_file", "args": {"Path": str(self.dir / "ui/a.ts")}}, result="x")
        self.assertIn("UI RULE", json.dumps(self.call("PreInvocation", invocationNum=1)))
        self.call("PostToolUse", toolCall={"name": "read_file", "args": {"Path": str(self.dir / "ui/a.ts")}}, result="x")
        self.assertEqual(self.call("PreInvocation", invocationNum=2), {})

    def test_a_key_in_the_output_of_a_command_is_hidden(self):
        keys = self.dir / "home" / ("." + "secrets")
        keys.mkdir(parents=True)
        value = "zq81" * 8
        (keys / "trial").write_text(value + "\n")
        call = {"name": "run_command", "args": {"CommandLine": "ls"}}
        got = self.call("PostToolUse", toolCall=call, result="a %s b" % value)["overwriteResult"]
        self.assertNotIn(value, got)
        self.assertTrue(got.startswith("a ") and got.endswith(" b"), got)
        self.assertNotIn("overwriteResult", self.call("PostToolUse", toolCall=call, result="a b"))
        for more in ({"error": "exit 1"}, {"toolCall": {"name": "manage_task", "args": {}}}):
            self.assertNotIn(value, self.call("PostToolUse", **{"toolCall": call, "result": "a %s b" % value, **more})["overwriteResult"])
        self.assertEqual(json.loads(cli_agy.plugin_files("p", [])["hooks.json"])["airuleset"]["PostToolUse"][0]["matcher"], "*")

    def test_the_loop_starts_with_the_words_and_not_again_when_a_command_ends(self):
        self.said(self.typed("/autopilot", "2026-12-29T20:00:00Z"))
        self.assertIn("already runs", json.dumps(self.call("PreInvocation", invocationNum=0, lastUserInput="/autopilot")))
        kept = self.dir / "s/loop-c1.jsonl"
        self.assertTrue(kept.exists())
        kept.unlink()                  # it reached its end
        self.assertNotIn("already runs", json.dumps(self.call("PreInvocation", invocationNum=0, lastUserInput="/autopilot")))
        self.assertFalse(kept.exists())
        self.said(self.typed("/autopilot", "2026-12-29T20:00:00Z"), self.typed("/autopilot", "2026-12-29T21:00:00Z"))
        self.assertIn("already runs", json.dumps(self.call("PreInvocation", invocationNum=0, lastUserInput="/autopilot")))
        kept.unlink()
        self.said({"source": "MODEL", "type": "PLANNER_RESPONSE", "content": "x"})       # a long turn pushed the words out
        self.assertNotIn("already runs", json.dumps(self.call("PreInvocation", invocationNum=0, lastUserInput="/autopilot")))

    def test_the_loop_is_asked_at_a_stop(self):
        self.said(self.typed("/autopilot", "2026-12-29T20:00:00Z"))
        self.call("PreInvocation", invocationNum=0, lastUserInput="/autopilot")
        rows = [self.typed("/autopilot", "2026-12-29T20:00:00Z")]
        for n in range(loop.IDLE + 2):                 # each turn with a tool call of its own time, so it never rests
            rows += [{"source": "MODEL", "type": "PLANNER_RESPONSE", "content": "", "created_at": "2026-12-29T20:%02d:00Z" % n,
                      "tool_calls": [{"name": "run_command", "args": {"CommandLine": "ls"}}]},
                     {"source": "MODEL", "type": "PLANNER_RESPONSE", "content": "Krok je hotový.\n\n✅ DONE: krok"}]
            self.said(*rows)
            got = self.call("Stop", terminationReason="NO_TOOL_CALL", fullyIdle=True)
            self.assertIn("backlog loop goes on", got.get("reason", ""), n)     # the folder has no repository: no count
        self.assertEqual(self.call("Stop", terminationReason="NO_TOOL_CALL", fullyIdle=True, conversationId="sub"), {"decision": "stop"})

    def test_a_rule_for_all_comes_at_the_start(self):
        (self.dir / ".claude/rules").mkdir(parents=True)
        (self.dir / ".claude/rules/all.md").write_text("ALL RULE")
        self.assertIn("ALL RULE", json.dumps(self.call("SessionStart")))

    def test_trouble_with_loop_or_rules_costs_no_answer(self):
        (self.dir / "s/loop-c1.jsonl").mkdir(parents=True)
        (self.dir / "s/rules-c1.jsonl").mkdir()
        (self.dir / ".claude/rules").mkdir(parents=True)
        (self.dir / ".claude/rules/all.md").write_text("ALL RULE")
        self.said(self.typed("/autopilot", "2026-12-29T20:00:00Z"))
        self.call("SessionStart")
        self.assertIn("loop of airuleset is broken", json.dumps(self.call("PreInvocation", invocationNum=0, lastUserInput="/autopilot")))
        self.said({"source": "MODEL", "type": "PLANNER_RESPONSE", "content": "Hotovo.\n\n✅ DONE: krok"})
        self.assertEqual(self.call("Stop", terminationReason="NO_TOOL_CALL", fullyIdle=True), {"decision": "stop"})

    def test_which_conversation_runs(self):
        (self.dir / "s").mkdir()                 # the function `agy` of the shell makes it
        self.said(self.typed("ahoj", "2026-12-29T20:00:00Z"))
        self.call("PreInvocation", invocationNum=0, lastUserInput="ahoj")
        last = self.dir / "s" / cli_switch.last_file(self.dir, self.dir).name          # the watchdog takes only `here-…` away
        self.assertFalse(last.exists())                                        # a script asked, that is nobody's work
        self.in_a_window()
        self.call("PreInvocation", invocationNum=0, lastUserInput="ahoj")
        self.assertEqual(list((self.dir / "s").glob("here-*")), [])            # without tmux nobody asks
        self.assertEqual(json.loads(last.read_text())["conversation"], "c1")   # but `agy` typed there goes on with it
        self.pane = "%4"
        self.call("PreInvocation", invocationNum=0, lastUserInput="ahoj")
        here = json.loads((self.dir / "s/here-c1.jsonl").read_text())
        self.call("SessionStart", conversationId="opened-and-closed", rootConversationId="opened-and-closed")
        self.assertTrue((self.dir / "s/here-opened-and-closed.jsonl").exists())
        self.assertEqual((here["cwd"], here["busy"], here["loop"], here["pane"]), (str(self.dir), True, "loop-c1.jsonl", "%4"))
        self.assertEqual(json.loads(last.read_text()), here)
        self.assertGreater(here["pid"], 1)
        self.call("PreInvocation", invocationNum=0, conversationId="sub")
        self.said({"source": "MODEL", "type": "PLANNER_RESPONSE", "content": "", "created_at": "2026-12-29T20:00:05Z",
                   "tool_calls": [{"name": "run_command", "args": {"CommandLine": "ls"}}]})
        self.call("Stop", terminationReason="USER_CANCELED", fullyIdle=True)
        here = json.loads((self.dir / "s/here-c1.jsonl").read_text())
        self.assertEqual((here["loop"], here["busy"], here["call"]), ("loop-c1.jsonl", False, "2026-12-29T20:00:05Z"))

    def test_old_conversations_are_forgotten(self):
        (self.dir / "s").mkdir()
        old, new, log = (self.dir / "s" / n for n in ("loop-a.jsonl", "loop-b.jsonl", "hook-adapter.log"))
        for f in (old, new, log):
            f.write_text("{}")
        for f in (old, log):
            os.utime(f, (time.time() - 31 * 86400,) * 2)
        self.call("SessionStart")
        self.assertEqual([f.exists() for f in (old, new, log)], [False, True, True])


class Footer(Tmp):
    def test_the_fullest_limit_with_its_reset(self):
        soon = (datetime.now(timezone.utc) + timedelta(hours=49)).isoformat().replace("+00:00", "Z")
        got = " ".join(statusline.usage({"gemini-weekly": {"remaining_fraction": 0.09, "reset_time": soon},
                                         "claude-weekly": {"remaining_fraction": 0.5}, "x-5h": {"remaining_fraction": 0.999},
                                         "off": {"remaining_fraction": 0.0, "disabled": True}, "odd": None}))
        self.assertIn("38;5;196mwk 91%", got)
        self.assertIn("(2d)", got)
        self.assertIn("5h 0%", got)
        self.assertNotIn("50%", got)

    def test_model_and_context(self):
        self.assertIn("helium-xh", statusline.model({"id": "gemini-helium-xhigh", "display_name": "Gemini Helium (XHigh)"})[0])
        self.assertIn("claude-opus-5.5", statusline.model({"display_name": "Claude Opus 5.5"})[0])
        self.assertEqual(statusline.model(None), [])
        now = {"input_tokens": 63382, "output_tokens": 346, "cache_read_input_tokens": 20857}
        self.assertEqual(statusline.context({"current_usage": now}), ["ctx 84K"])
        self.assertEqual(statusline.context({"current_usage": None}), [])

    def test_the_loop_is_shown(self):
        import hook_adapter
        with mock.patch.object(hook_adapter, "STATE", self.dir):
            self.assertEqual(statusline.loop_state("a/b"), [])
            f = self.dir / hook_adapter.state_name("loop", "a/b")
            f.write_text('{"idle": 0}')
            self.assertIn("loop\033", statusline.loop_state("a/b")[0])
            f.write_text('{"rests": true}')
            self.assertIn("loop rests", statusline.loop_state("a/b")[0])

    def test_one_broken_part_leaves_the_others(self):
        import statusbar
        with mock.patch.object(statusbar, "tickets_segment", side_effect=OSError), mock.patch("sys.stderr"):
            self.assertIn("ctx 1K", statusline.line({"cwd": "/", "context_window": {"current_usage": {"input_tokens": 1000}}}))

    def test_it_replaces_only_its_own_footer(self):
        f = self.dir / "x/settings.json"
        self.assertEqual(cli_agy.set_footer(f), 1)
        self.assertEqual(cli_agy.set_footer(f), 0)
        self.assertIn("agy/statusline.py", json.loads(f.read_text())["statusLine"]["command"])
        for command, changed in (("python3 /home/dfb/.gemini/config/statusline/statusline.py", 1), ("my-own.sh", 0)):
            f.write_text(json.dumps({"model": "m", "statusLine": {"command": command}}))
            self.assertEqual(cli_agy.set_footer(f), changed, command)
            self.assertEqual(json.loads(f.read_text())["model"], "m")


class HandOver(Tmp):
    def transcript(self, *rows):
        f = self.dir / "t.jsonl"
        f.write_text("cut row\n" + "".join(json.dumps(r) + "\n" for r in rows))
        return f

    def test_what_was_said_in_claude(self):
        def queued(text, kind):
            return {"type": "attachment", "attachment": {"type": "queued_command", "prompt": text, "origin": {"kind": kind}}}
        f = self.transcript(row("user", "oprav to"), row("assistant", "robím", tool=True), row("user", "<task-notification>x"), row("user", "meta", isMeta=True),
                            row("assistant", "vedľa", isSidechain=True), row("user", "zhrnutie", isCompactSummary=True), queued("stoj, toto nie", "human"),
                            queued("<task-notification>y", "task-notification"), row("user", "<command-name>/compact</command-name>"),
                            row("user", "<pasted_content id=1>log</pasted_content>"),
                            {"type": "user", "message": {"content": [{"type": "tool_result", "content": "OUTPUT"}]}}, {"type": "system"}, [1])
        self.assertEqual(cli_switch.said_in_claude(f), [("owner", "oprav to"), ("Claude Code", "robím"), ("summary", "zhrnutie"), ("owner", "stoj, toto nie"),
                                                        ("owner", "<pasted_content id=1>log</pasted_content>")])

    def test_what_was_said_in_agy(self):
        f = self.transcript({"source": "USER_EXPLICIT", "type": "USER_INPUT", "content": "oprav to", "created_at": "2026-12-29T20:00:00Z"},
                            {"source": "MODEL", "type": "PLANNER_RESPONSE", "content": "", "tool_calls": [{"name": "run_command", "args": {}}]},
                            {"source": "MODEL", "type": "PLANNER_RESPONSE", "content": "hotovo"})
        self.assertEqual(cli_switch.said_in_agy(str(f)), [("owner", "oprav to"), ("agy", "hotovo")])

    def test_the_end_of_it_fits_and_the_newest_stays(self):
        said = [("owner", "%03d " % n + "x" * 3000) for n in range(200)]
        text = cli_switch.handover("agy", said, True, str(self.dir), ask=lambda *a, **k: "")
        self.assertLess(len(text), cli_switch.TOTAL_MAX + 2000)
        self.assertIn("199 x", text)
        self.assertNotIn("000 x", text)
        self.assertLess(text.index("198 x"), text.index("199 x"))
        self.assertIn("it was running", text)
        self.assertIn("(git status says nothing)", text)

    def test_a_goal_of_its_own_becomes_a_task(self):
        def ask(*_a, **_k):
            return ""
        self.assertIn("all tests pass", cli_switch.handover("Claude Code", [], False, "/", ask, "all tests pass"))
        self.assertNotIn("STOP COND", cli_switch.handover("Claude Code", [], True, "/", ask, "STOP CONDITIONS x"))

    def test_the_goal_of_autopilot_begins_as_the_switch_expects(self):
        goals = re.findall(r"^/goal (.{15})", (ROOT / "skills/autopilot/SKILL.md").read_text(), re.M)
        self.assertEqual(set(goals), {"STOP CONDITIONS"})


FAKE_CLAUDE = r"""#!/bin/bash
stty -echo; f="$HOME/.claude/sessions/$$.json"
echo "{\"sessionId\": \"s1\", \"cwd\": \"${FAKE_CWD:-$PWD}\", \"status\": \"$(cat "$HOME/status")\"}" > "$f"
if [ -e "$HOME/stubborn" ]; then trap '' TERM; else trap 'rm -f "$f"; stty echo; exit 0' TERM; fi
echo "claude $*" >> "$HOME/log"
if [ -e "$HOME/question" ]; then
  printf 'This session is 2h old.\n\n❯ 1. Resume from summary (recommended)\n  2. Resume full session as-is\n  3. Do not ask me again\n'
  IFS= read -r -n 1 key; echo "key: $key" >> "$HOME/log"; clear
fi
printf '%s\n❯ %s\n%s\n' ──────────────────────────────── "$(cat "$HOME/draft" 2> /dev/null)" ────────────────────────────────
part=""      # `read` keeps what it has read of a line when its time is up
while :; do if IFS= read -r -t 0.1 line; then echo "in: $part$line" >> "$HOME/log"; part=""; else part="$part$line"; fi; done
"""
FAKE_AGY = r"""#!/bin/bash
[ "$1" != login ] || exit "$(cat "$HOME/signed")"
echo "agy $*" >> "$HOME/log"
trap 'exit 2' SEGV                                         # as a Go program ends: the shell prints no word
trap 'printf "\033[3B\r\n"; stty sane; exit 0' TERM
[ ! -t 0 ] || stty raw -echo
printf '────\r\n> \r\n────\r\nwk 12%%\033[2A\033[1C'         # its box and footer, the cursor in the box
while :; do sleep 0.1; done
"""


class Window(Tmp):
    """The whole switch in a real terminal: a private tmux, two programs that only note what they get."""

    def setUp(self):
        super().setUp()
        self.home, bin_ = self.dir, self.dir / ".local/bin"
        for d in (bin_, self.dir / "work/wt", self.dir / ".claude/sessions", self.dir / ".claude/projects/p", self.dir / cli_switch.STATE, self.dir / "tmux"):
            d.mkdir(parents=True)
        real = shutil.which("tmux")
        for name, text in (("claude", FAKE_CLAUDE), ("agy", FAKE_AGY),
                           ("tmux", '#!/bin/bash\nexec %s -S "$HOME/tmux/s" -f /dev/null "$@"\n' % real)):
            (bin_ / name).write_text(text)
            (bin_ / name).chmod(0o755)
        for name, text in (("status", "idle"), ("signed", "0"), ("log", ""), ("rc", "PS1='me@box:~/work$ '\n")):
            (self.dir / name).write_text(text)
        self.enterContext(mock.patch.dict(os.environ, {"HOME": str(self.dir), "PATH": "%s:%s" % (bin_, os.environ["PATH"])}))
        os.environ.pop("TMUX", None)
        self.addCleanup(self.close, real)
        self.pane = self.tmux("new-session", "-d", "-P", "-F", "#{pane_id}", "-x", "150", "-y", "40", "-c", str(self.dir / "work"),
                              "bash --noprofile --rcfile %s -i" % (self.dir / "rc"))
        self.launched = self.enterContext(mock.patch("watchdog.user_unit.launch", return_value=(True, "started")))
        self.transcript = self.dir / ".claude/projects/p/s1.jsonl"
        self.transcript.write_text(json.dumps(row("user", "oprav to")) + "\n")

    def close(self, real):
        subprocess.run([real, "-S", str(self.dir / "tmux/s"), "kill-server"], capture_output=True)
        for _ in range(100):           # the programs write into the folder until they have ended
            if subprocess.run(["pkill", "-KILL", "-f", str(self.dir)], capture_output=True).returncode:
                break
            time.sleep(0.05)

    def tmux(self, *args):
        return subprocess.run(["tmux", *args], capture_output=True, text=True, check=True, timeout=20).stdout.strip()

    def start(self, line):
        self.until(lambda: "$" in self.tmux("capture-pane", "-p", "-t", self.pane))
        self.tmux("send-keys", "-t", self.pane, line, "Enter")
        self.until(lambda: cli_switch.program(self.pane))
        self.until(lambda: "agy" in line or list((self.dir / ".claude/sessions").iterdir()))

    def until(self, ready):
        for _ in range(200):
            if ready():
                return
            time.sleep(0.05)
        self.fail("not ready: " + self.tmux("capture-pane", "-p", "-t", self.pane))

    def request(self, target, user="dfb"):
        return cli_switch.request(target, home=self.dir, user=user, pane=self.pane)

    def refused(self, target, words, **k):
        order = cli_switch.order_file(self.dir, self.pane)
        before = order.exists()
        with self.assertRaises(SystemExit) as e:
            self.request(target, **k)
        self.assertIn(words, str(e.exception))
        self.assertEqual(order.exists(), before)

    def row(self, r, after=5):
        at = datetime.fromtimestamp(time.time() + after, timezone.utc).isoformat().replace("+00:00", "Z")
        with open(self.transcript, "a") as f:
            f.write(json.dumps({**r, "timestamp": at}) + "\n")

    def answered(self):
        r = row("assistant", "hneď som späť")
        r["message"]["stop_reason"] = "end_turn"
        self.row(r)

    def finish(self):
        return cli_switch.finish(self.pane, home=self.dir, sleep=lambda s: time.sleep(s / 10))

    def log(self):
        time.sleep(0.4)
        return (self.dir / "log").read_text().splitlines()

    def runs(self):
        return (cli_switch.program(self.pane) or ("",))[0]

    def goal(self, text):
        self.row({"type": "user", "message": {"content": "<local-command-stdout>Goal set: %s</local-command-stdout>" % text}}, after=-60)

    def test_to_agy_and_the_loop_goes_along(self):
        self.goal("STOP CONDITIONS — x")
        subprocess.run("git init -q . && touch rozrobene.txt", shell=True, check=True, cwd=self.dir / "work")
        old = self.dir / ".claude/projects/a/s1.jsonl"              # the same session, from before it moved
        old.parent.mkdir()
        old.write_text(json.dumps(row("user", "dávno")) + "\n")
        os.utime(old, (1, 1))
        self.start("claude")
        self.assertIn("End the turn now", self.request("agy"))
        unit, folder, argv, seconds = self.launched.call_args[0]
        self.assertEqual((argv[1:], folder), ([str(ROOT / "cli_switch.py"), "finish", self.pane], str(self.dir)))
        self.assertGreater(seconds, cli_switch.TURN_S + cli_switch.CLAUDE_S)
        handover = self.dir / cli_switch.FOLDER / ("handover-%s.md" % self.pane[1:])
        self.assertIn("**owner:** oprav to", handover.read_text())
        self.assertIn("?? rozrobene.txt", handover.read_text())
        self.assertEqual(handover.stat().st_mode & 0o777, 0o600)
        self.answered()
        self.tmux("copy-mode", "-t", self.pane)                    # somebody scrolled up meanwhile
        self.assertEqual(self.finish(), (True, "agy started in " + self.pane))
        self.until(lambda: self.runs() == "agy")
        self.assertEqual(self.log()[-1], "agy --dangerously-skip-permissions -i /autopilot You take over this window from Claude Code, the owner "
                         "switched the program. Read %s first: the end of the conversation and what is not committed. Then go on with what is open." % handover)
        self.assertEqual(list((self.dir / ".claude/sessions").iterdir()), [])
        self.assertFalse(cli_switch.order_file(self.dir, self.pane).exists())

    def test_another_goal_is_a_task_and_no_loop(self):
        self.goal("all tests pass")
        self.start("claude")
        self.request("agy")
        self.assertTrue(cli_switch.ordered(self.dir, self.pane)["text"].startswith("You take over"))
        self.assertIn("all tests pass", (self.dir / cli_switch.FOLDER / ("handover-%s.md" % self.pane[1:])).read_text())

    def here(self, **more):
        _name, pid, start = cli_switch.program(self.pane)
        (self.dir / cli_switch.STATE / "here-c1.jsonl").write_text(json.dumps({"cwd": str(self.dir / "work"), "transcript": "", "loop": "loop-c1.jsonl", "pid": pid, "start": start,
                                                            "busy": True, "event": "PreInvocation", "at": time.time(), **more}))

    def back(self, status):
        self.start("agy")
        (self.dir / cli_switch.STATE / "loop-c1.jsonl").write_text("{}")
        self.here()
        cli_switch.last_file(self.dir, self.dir / "work").write_text("{}")
        self.assertIn("agy ends when", self.request("claude"))
        self.here(busy=False, event="Stop", end="NO_TOOL_CALL", at=time.time() + 1)
        (self.dir / "status").write_text(status)
        self.assertEqual(self.finish()[0], True)
        self.assertEqual(self.runs(), "claude")
        self.assertEqual(list((self.dir / cli_switch.STATE).glob("here-*")), [])           # or the watchdog brings agy back
        self.assertFalse(cli_switch.last_file(self.dir, self.dir / "work").exists())        # or the launcher hands over a second time
        got = self.log()
        self.assertEqual(got[1], "claude ")
        self.assertTrue(got[2].startswith("in: You take over this window from agy"), got)
        self.assertIn("ask the owner to type `/autopilot`", got[2])

    def test_back_to_claude(self):
        self.back("idle")

    def test_the_question_about_a_summary_is_answered_first(self):
        (self.dir / "question").touch()
        self.start("agy")
        self.here()
        self.request("claude")
        self.here(busy=False, event="Stop", end="NO_TOOL_CALL", at=time.time() + 1)
        self.assertTrue(self.finish()[0])
        self.assertEqual(self.log()[2], "key: 2")
        self.assertIn("in: You take over", self.log()[3])

    def test_back_to_a_claude_that_works_at_once(self):
        self.back("busy")

    def test_nothing_is_typed_into_a_claude_that_does_not_come_up(self):
        last = cli_switch.last_file(self.dir, self.dir / "work")
        last.write_text("{}")
        (self.dir / ".local/bin/claude").write_text("#!/bin/bash\nsleep 0.1\n")
        self.start("agy")
        self.here()
        self.request("claude")
        self.here(busy=False, event="Stop", end="NO_TOOL_CALL", at=time.time() + 1)
        with mock.patch.object(cli_switch, "CLAUDE_S", 5):
            ok, said = self.finish()
        self.assertEqual((ok, "takes no message" in said), (False, True))
        self.assertEqual(last.read_text(), "{}")                    # the next `claude` gets it
        self.assertNotIn("take over", self.tmux("capture-pane", "-p", "-t", self.pane))

    def test_nor_into_one_that_asks_or_holds_a_draft(self):
        for name, text in (("draft", "rozpísané"), ("status", "waiting")):
            (self.dir / name).write_text(text)
            self.start("agy")
            self.here()
            self.request("claude")
            self.here(busy=False, event="Stop", end="NO_TOOL_CALL", at=time.time() + 1)
            with mock.patch.object(cli_switch, "CLAUDE_S", 12):
                self.assertIn("takes no message", self.finish()[1], name)
            self.assertFalse([ln for ln in self.log() if ln.startswith("in:")], name)
            (self.dir / name).write_text("" if name == "draft" else "idle")
            self.tmux("respawn-pane", "-k", "-t", self.pane)

    def test_nothing_is_typed_without_an_empty_shell(self):
        for line, what in (("claude; sleep 60", "no empty shell"), ("claude", "does not end")):
            if what == "does not end":
                (self.dir / "stubborn").touch()
            self.start(line)
            self.request("agy")
            self.answered()
            with mock.patch.object(cli_switch, "SHELL_S", 5), mock.patch.object(cli_switch, "END_S", 5):
                self.assertIn(what, self.finish()[1])
            self.assertNotIn("agy", self.tmux("capture-pane", "-p", "-t", self.pane) + "".join(self.log()[1:]).replace("claude", ""))
            self.transcript.write_text(json.dumps(row("user", "oprav to")) + "\n")
            self.tmux("respawn-pane", "-k", "-t", self.pane)

    def test_a_moment_of_quiet_is_not_enough(self):
        seen = iter([True, False, True, True, True])
        self.assertTrue(cli_switch.until(lambda: next(seen), 9, lambda s: None))
        self.assertEqual(list(seen), [True])
        self.assertFalse(cli_switch.until(lambda: False, 3, lambda s: None))

    def test_it_waits_for_the_answer_and_not_for_the_status(self):
        self.start("claude")
        self.request("agy")
        with mock.patch.object(cli_switch, "TURN_S", 9):
            self.assertIn("did not end", self.finish()[1])          # the record says idle, no answer was given
        self.assertEqual(self.runs(), "claude")

    def test_new_words_or_a_stop_take_it_back(self):
        self.start("claude")
        for say in (lambda: self.row({"type": "attachment", "attachment": {"type": "queued_command", "prompt": "počkaj", "origin": {"kind": "human"}}}),
                    lambda: self.row(row("user", "[Request interrupted by user]")), lambda: self.request("stop")):
            self.request("agy")
            say()
            self.answered()
            waits = bool(cli_switch.ordered(self.dir, self.pane))
            self.assertEqual(self.finish(), (False, "taken back" if waits else "no order"))
            self.assertEqual(self.runs(), "claude")
            self.transcript.write_text(json.dumps(row("user", "oprav to")) + "\n")
        self.assertIn("No switch", self.request("stop"))

    def test_only_the_end_of_this_answer_in_agy_counts(self):
        now, order = time.time(), {"source": "agy", "pid": 7, "at": time.time() - 60, "transcript": str(self.transcript)}
        ended = {"pid": 7, "at": now, "busy": False, "event": "Stop", "end": "NO_TOOL_CALL"}
        for here, said in ((ended, "over"), ({**ended, "pid": 8}, ""), ({**ended, "at": now - 90}, ""), ({**ended, "busy": True}, ""),
                           ({**ended, "busy": True, "at": now - 30}, "over"), ({**ended, "end": "USER_CANCELED"}, "back")):
            (self.dir / cli_switch.STATE / "here-c1.jsonl").write_text(json.dumps(here))
            self.assertEqual(cli_switch.turn(order, self.dir), said, here)
        (self.dir / cli_switch.STATE / "here-c1.jsonl").write_text(json.dumps(ended))
        for after, said in ((-90, "over"), (-5, "back")):                       # the order itself, then new words
            at = datetime.fromtimestamp(now + after, timezone.utc).isoformat().replace("+00:00", "Z")
            self.transcript.write_text(json.dumps({"source": "USER_EXPLICIT", "type": "USER_INPUT", "content": "ešte nie", "created_at": at}) + "\n")
            self.assertEqual(cli_switch.turn(order, self.dir), said, after)
        (self.dir / cli_switch.STATE / "here-c1.jsonl").unlink()
        self.transcript.write_text("")
        self.assertEqual(cli_switch.turn(order, self.dir), "")

    def test_words_typed_during_the_last_answer_take_it_back(self):
        """As Claude Code 2.1.355 writes them: queued at once, a row of the owner only after the answer."""
        order = {"source": "claude", "transcript": str(self.transcript), "at": time.time()}
        queued = {"type": "queue-operation", "operation": "enqueue", "content": "počkaj, ešte nie"}
        self.row({**queued, "content": "<task-notification>x</task-notification>"})
        self.answered()
        self.row({"type": "queue-operation", "operation": "remove"})
        self.assertEqual(cli_switch.turn(order, self.dir), "over")
        self.row(queued)
        self.assertEqual(cli_switch.turn(order, self.dir), "back")
        self.assertNotIn("počkaj", str(cli_switch.said_in_claude(self.transcript)))         # it comes again as said

    def test_an_answer_that_ends_in_another_way_is_an_end(self):
        for reason, said in (("refusal", "over"), ("stop_sequence", "over"), ("tool_use", ""), ("max_tokens", ""), (None, "")):
            self.transcript.write_text("")
            r = row("assistant", "x")
            r["message"]["stop_reason"] = reason
            self.row(r)
            self.assertEqual(cli_switch.turn({"source": "claude", "transcript": str(self.transcript), "at": time.time()}, self.dir), said, reason)

    def test_agy_that_ends_at_once_is_not_called_started(self):
        self.start("claude")
        self.request("agy")
        self.answered()
        (self.dir / ".local/bin/agy").write_text("#!/bin/bash\necho broken\n")
        with mock.patch.object(cli_switch, "SHELL_S", 5):
            self.assertIn("did not start", self.finish()[1])

    def test_a_crash_of_agy_leaves_a_note_and_a_free_shell(self):
        for sent, code in ((signal.SIGTERM, None), (signal.SIGHUP, None), (signal.SIGSEGV, "2\n"), (signal.SIGKILL, "137\n")):
            self.start("clear; " + cli_agy.LINE)
            self.until(lambda: "wk 12%" in self.tmux("capture-pane", "-p", "-t", self.pane))
            pid = cli_switch.program(self.pane)[1]
            os.kill(pid, sent)
            self.until(lambda: not cli_switch.program(self.pane) and (sent == signal.SIGHUP or pane_is_bare_idle(self.pane, watchdog._default_run)))
            notes = {f.name: f.read_text() for f in (self.dir / cli_switch.STATE).glob("crash-%d.*" % pid)}
            self.assertEqual(notes, {"crash-%d.jsonl" % pid: code} if code else {}, sent)
            self.tmux("send-keys", "-t", self.pane, "stty -a > ~/tty", "Enter")         # the raw mode of agy is over
            self.until(lambda: (self.dir / "tty").exists() and {"isig", "echo", "opost"} <= set((self.dir / "tty").read_text().split()))
            (self.dir / "tty").unlink()
        self.start("clear; " + cli_agy.LINE)            # opened by hand: the crash before is no matter any more
        self.assertEqual(list((self.dir / cli_switch.STATE).glob("crash-*")), [])

    def test_an_agy_put_aside_has_not_crashed(self):
        self.start("clear; " + cli_agy.LINE)
        self.until(lambda: "wk 12%" in self.tmux("capture-pane", "-p", "-t", self.pane))
        os.kill(cli_switch.program(self.pane)[1], signal.SIGSTOP)
        self.until(lambda: "Stopped" in self.tmux("capture-pane", "-p", "-t", self.pane))
        self.assertEqual(list((self.dir / cli_switch.STATE).glob("crash-*")), [])
        self.tmux("send-keys", "-t", self.pane, "fg", "Enter")

    def test_the_window_itself_says_why_nothing_runs_in_it(self):
        self.until(lambda: "$" in self.tmux("capture-pane", "-p", "-t", self.pane))
        cli_switch.tell(self.pane, "airuleset switch: nothing runs")
        self.until(lambda: "switch: nothing runs" in self.tmux("capture-pane", "-p", "-t", self.pane))
        self.start("claude")
        cli_switch.tell(self.pane, "airuleset switch: taken back")                 # not over the picture of a program
        self.assertNotIn("taken back", self.tmux("capture-pane", "-p", "-t", self.pane))

    def test_every_client_of_the_window_is_told_and_no_other(self):
        asked = []

        def ask(argv, **_k):
            asked.append(argv)
            return "/dev/pts/1\n/dev/pts/2\n" if "list-clients" in argv else ""
        with mock.patch.object(cli_switch, "run", ask):
            cli_switch.tell("%3", "text")
        self.assertIn("%3", asked[0])
        self.assertEqual([a[a.index("-c") + 1] for a in asked if "display-message" in a and "-c" in a], ["/dev/pts/1", "/dev/pts/2"])

    def test_an_escape_in_agy_takes_it_back(self):
        self.start("agy")
        self.here()
        self.request("claude")
        self.here(busy=False, event="Stop", end="USER_CANCELED", at=time.time() + 1)
        self.assertEqual((self.finish(), self.runs()), ((False, "taken back"), "agy"))

    def test_it_refuses_before_it_changes_anything(self):
        self.refused("agy", "neither")
        self.start("claude")
        self.refused("agy", "only Claude Code", user="tally")
        self.refused("claude", "runs here already")
        (self.dir / "signed").write_text("1")
        self.refused("agy", "not signed in")
        (self.dir / "signed").write_text("0")
        record = next((self.dir / ".claude/sessions").iterdir())
        record.write_text(record.read_text().replace('/work"', '/work/wt"'))
        self.refused("agy", "Leave the worktree first")
        record.write_text(record.read_text().replace('/work/wt"', '/work"'))
        self.launched.return_value = (False, "systemd-run rc=1")
        self.refused("agy", "could not start")
        self.launched.return_value = (True, "started")
        self.request("agy")
        self.refused("agy", "under way already")
        (self.dir / ".local/bin/agy").unlink()
        self.request("stop")
        self.refused("agy", "not installed")

    def test_another_conversation_of_agy_is_not_taken_for_this_one(self):
        self.start("agy")
        self.here(pid=1)
        self.refused("claude", "was not found")

    def test_the_stop_hook_lets_go_while_a_switch_waits(self):
        import hook_adapter
        self.start("agy")
        self.here()
        self.request("claude")
        (self.dir / "s").mkdir()
        (self.dir / "s/loop-c.jsonl").write_text("{}")
        stop = {"conversationId": "c", "rootConversationId": "c", "terminationReason": "NO_TOOL_CALL", "fullyIdle": True, "cwd": str(self.dir)}
        with mock.patch.object(hook_adapter, "STATE", self.dir / "s"), mock.patch.object(hook_adapter, "checks", return_value=([], None)), \
                mock.patch.dict(os.environ, {"TMUX_PANE": self.pane}):
            self.assertEqual(hook_adapter.at_stop(stop)["decision"], "stop")
            self.request("stop")
            self.assertEqual(hook_adapter.at_stop(stop)["decision"], "continue")


class Accounts(Tmp):
    def test_the_commands(self):
        env = {**os.environ, "HOME": str(self.dir), "TMUX_PANE": ""}
        for argv, rc, words in ((["cli_switch.py", "finish", "%9"], 1, "no order"), (["airuleset.py", "switch", "stop"], 0, "No switch was under way"),
                                (["airuleset.py", "switch", "vim"], 2, "invalid choice")):
            p = subprocess.run([sys.executable, *argv], cwd=ROOT, env=env, capture_output=True, text=True, timeout=60)
            self.assertEqual((p.returncode, words in p.stdout + p.stderr), (rc, True), (argv, p.stdout, p.stderr))

    def test_an_install_sets_footer_and_command_and_leaves_an_odd_file(self):
        (self.dir / ".bashrc").write_text("alias agy='x'\n")
        (self.dir / ".bashrc").chmod(0o640)
        cli_agy.install_step([], "dfb", self.dir)
        settings = self.dir / ".gemini/antigravity-cli/settings.json"
        self.assertIn("statusline.py", settings.read_text())
        self.assertEqual((settings.stat().st_mode & 0o777, (self.dir / ".bashrc").stat().st_mode & 0o777), (0o600, 0o640))
        p = subprocess.run(["bash", "-ic", "type -t agy"], env={**os.environ, "HOME": str(self.dir)}, capture_output=True, text=True, timeout=20)
        self.assertNotIn("syntax error", p.stderr)
        settings.write_text("{} // moje")
        (self.dir / ".bashrc").write_bytes(b"# \xff\n")
        got = cli_agy.install_step([], "dfb", self.dir)
        self.assertEqual((settings.read_text(), (self.dir / ".bashrc").read_bytes()), ("{} // moje", b"# \xff\n"))
        self.assertEqual(sum("left as it is" in ln for ln in got), 2, got)

    def test_no_odd_file_stops_the_install_and_none_is_cut(self):
        skills, settings, bashrc = self.dir / ".gemini/config/skills.json", self.dir / ".gemini/antigravity-cli/settings.json", self.dir / ".bashrc"
        for f in (skills, settings):
            f.parent.mkdir(parents=True)
        for text in ('{"entries": ["~/x"]}', "[]", '{"entries": null}', "null"):
            skills.write_text(text)
            settings.write_text("null" if text == "[]" else "[1]")
            bashrc.unlink(missing_ok=True)
            cli_agy.install_step([], "dfb", self.dir)
            self.assertEqual(skills.read_text(), text)
            self.assertIn("agy/start.sh", bashrc.read_text())
        real = self.dir / "dotfiles"
        real.write_bytes(b"a=1\rb=2\n# end")
        bashrc.unlink()
        bashrc.symlink_to(real)
        cli_agy.install_step([], "dfb", self.dir)
        self.assertTrue(bashrc.is_symlink())
        self.assertTrue(real.read_bytes().startswith(b"a=1\rb=2\n# end\n. "))

    def test_who_gets_the_skill(self):
        for user in cli_agy.AGY_ACCOUNTS:
            self.assertIn("switch-program", airuleset.skill_names_for_user(user), user)
        for user in ("tally", "newlevel", "david3"):
            self.assertNotIn("switch-program", airuleset.skill_names_for_user(user), user)


if __name__ == "__main__":
    unittest.main()
