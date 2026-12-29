"""#1631: agy as a full stand-in: the loop, the rules of an area, the footer, the switch of a window."""
import json
import os
import re
import signal
import subprocess
import sys
import tempfile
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
        rows += [{"headSha": "a", "workflowName": "CI", "status": "completed", "conclusion": "failure"}] if runs else []

        def ask(argv, cwd):
            self.asked.append((argv, cwd))
            if "--left" in argv:
                return rc, left
            return (0 if branch else 1, branch) if "view" in argv else (0, json.dumps(rows)) if argv[argv.index("-b") + 1] == "main" else (1, "")
        return ask

    def stop(self, ask, tool=True, **agy):
        self.calls += tool
        rows = [row("assistant", "x", tool=True, at="2026-12-29T20:%04d" % self.calls)]
        return loop.at_stop(self.path, {"cwd": "/p/sub", "workspacePaths": ["/p"], "fullyIdle": True, **agy}, rows, ask)

    def test_only_the_typed_command_starts_it(self):
        for text in ("oprav to", "pozri /autopilot", "/autopilots", "/autopilot-master", "/autopilot status", "/autopilot status?", "/goal all tests pass", "", None):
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
        self.assertGreaterEqual(cli_agy.LOOP_SECONDS, 3 * loop.SECONDS)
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

    def call(self, event, **agy):
        given = {"conversationId": "c1", "rootConversationId": "c1", "cwd": str(self.dir), "workspacePaths": [str(self.dir)],
                 "transcriptPath": str(self.dir / "t.jsonl"), **agy}
        (self.dir / "home").mkdir(exist_ok=True)
        p = subprocess.run([sys.executable, "-I", str(ROOT / "agy/hook_adapter.py"), event], input=json.dumps(given), text=True,
                           capture_output=True, timeout=120, env={**os.environ, "HOME": str(self.dir / "home"),
                                                                  "AIRULESET_AGY_STATE": str(self.dir / "s")})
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
        self.said(self.typed("ahoj", "2026-12-29T20:00:00Z"))
        self.call("PreInvocation", invocationNum=0, lastUserInput="ahoj")
        here = json.loads((self.dir / "s/here.json").read_text())
        self.assertEqual((here["cwd"], here["busy"], here["loop"]), (str(self.dir), True, "loop-c1.jsonl"))
        self.call("PreInvocation", invocationNum=0, conversationId="sub")
        self.call("Stop", terminationReason="USER_CANCELED", fullyIdle=True)
        here = json.loads((self.dir / "s/here.json").read_text())
        self.assertEqual((here["loop"], here["busy"]), ("loop-c1.jsonl", False))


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
    def test_what_was_said_in_claude(self):
        f = self.dir / "t.jsonl"
        rows = [row("user", "oprav to"), row("assistant", "robím", tool=True), row("user", "<task-notification>x"), row("user", "meta", isMeta=True),
                row("assistant", "vedľa", isSidechain=True), row("user", "zhrnutie", isCompactSummary=True),
                {"type": "user", "message": {"content": [{"type": "tool_result", "content": "OUTPUT"}]}}, {"type": "system"}, [1]]
        f.write_text("cut row\n" + "".join(json.dumps(r) + "\n" for r in rows))
        self.assertEqual(cli_switch.said_in_claude(f), [("owner", "oprav to"), ("Claude Code", "robím"), ("summary", "zhrnutie")])

    def test_what_was_said_in_agy(self):
        f = self.dir / "t.jsonl"
        f.write_text("".join(json.dumps(r) + "\n" for r in (
            {"source": "USER_EXPLICIT", "type": "USER_INPUT", "content": "oprav to", "created_at": "2026-12-29T20:00:00Z"},
            {"source": "MODEL", "type": "PLANNER_RESPONSE", "content": "", "tool_calls": [{"name": "run_command", "args": {}}]},
            {"source": "MODEL", "type": "PLANNER_RESPONSE", "content": "hotovo"})))
        self.assertEqual(cli_switch.said_in_agy(str(f)), [("owner", "oprav to"), ("agy", "hotovo")])

    def test_the_end_of_it_fits_and_the_newest_stays(self):
        said = [("owner", "%03d " % n + "x" * 3000) for n in range(200)]
        text = cli_switch.handover("agy", said, True, str(self.dir), ask=lambda *a, **k: "")
        self.assertLess(len(text), cli_switch.TOTAL_MAX + 2000)
        self.assertIn("199 x", text)
        self.assertNotIn("000 x", text)
        self.assertLess(text.index("198 x"), text.index("199 x"))
        self.assertIn("it was running", text)

    def test_a_goal_of_its_own_becomes_a_task(self):
        def ask(*_a, **_k):
            return ""
        self.assertIn("all tests pass", cli_switch.handover("Claude Code", [], False, "/", ask, "all tests pass"))
        self.assertNotIn("STOP COND", cli_switch.handover("Claude Code", [], True, "/", ask, "STOP CONDITIONS x"))

    def test_the_goal_of_autopilot_begins_as_the_switch_expects(self):
        goals = re.findall(r"^/goal (.{15})", (ROOT / "skills/autopilot/SKILL.md").read_text(), re.M)
        self.assertEqual(set(goals), {"STOP CONDITIONS"})


class Switch(Tmp):
    """`finish` against a real process, with a pane that is only noted."""

    def setUp(self):
        super().setUp()
        self.typed, self.killed = [], []
        for name, stub in (("watchdog._type_literal", lambda pane, run, text, *a, **k: self.typed.append(text)),
                           ("watchdog.keys", lambda pane, *k, **kw: self.typed.append(k[0])),
                           ("watchdog.resurrect.pane_is_bare_idle", lambda pane, run: True),
                           ("watchdog.capture_pane", lambda *a, **k: ""), ("watchdog.pane_at_idle_prompt", lambda c: True),
                           ("watchdog.start_again._summary_question", lambda *a: False)):
            self.enterContext(mock.patch(name, stub))
        (self.dir / ".claude/sessions").mkdir(parents=True)
        self.run_one()

    def run_one(self):
        self.proc = proc = subprocess.Popen(["sleep", "60"])
        self.addCleanup(lambda: (proc.poll() is None and proc.kill(), proc.wait()))
        self.start = cli_switch.proc_identity(proc.pid)[1]
        self.status(proc.pid, "idle")

    def status(self, pid, status):
        (self.dir / (".claude/sessions/%d.json" % pid)).write_text(json.dumps({"status": status}))

    def kill(self, pid, sig):
        self.killed.append((pid, sig))
        os.kill(pid, sig)

    def finish(self, source="claude", target="agy", start=None):
        return cli_switch.finish(source, self.proc.pid, start or self.start, "%0", target, "it's yours", home=self.dir, kill=self.kill,
                                 sleep=lambda s: time.sleep(0.001), tmux=lambda argv: "")

    def test_to_agy(self):
        self.assertIn("agy started", self.finish())
        self.assertEqual(self.killed, [(self.proc.pid, signal.SIGTERM)])
        self.assertEqual(self.typed, [cli_agy.START + " --dangerously-skip-permissions -i 'it'\"'\"'s yours'", "Enter"])

    def test_agy_starts_as_if_not_over_ssh(self):
        """Measured on dfb, 29.12.2026: with SSH_CONNECTION or SSH_CLIENT it says `not signed in`."""
        (self.dir / ".local/bin").mkdir(parents=True)
        fake = self.dir / ".local/bin/agy"
        fake.write_text("#!/bin/bash\nenv | grep -cE '^SSH_(CONN|CLI|TTY)'; echo \"$@\"\n")
        fake.chmod(0o755)
        rc = self.dir / ".bashrc"
        rc.write_text("alias x=y")
        self.assertEqual((cli_agy.set_command(rc), cli_agy.set_command(rc)), (1, 0))
        rc.write_text(rc.read_text().replace("-u SSH_TTY ", ""))        # an older line of ours is replaced
        self.assertEqual((cli_agy.set_command(rc), rc.read_text().count("agy()")), (1, 1))
        env = {**os.environ, "HOME": str(self.dir), "SSH_CONNECTION": "x", "SSH_CLIENT": "x", "SSH_TTY": "x"}
        for line in (cli_agy.START + " a 'b c'", ". ~/.bashrc; agy a 'b c'"):
            got = subprocess.run(["bash", "-c", line], env=env, capture_output=True, text=True, timeout=20).stdout
            self.assertEqual(got, "0\na b c\n", line)

    def test_nothing_ends_while_the_turn_runs(self):
        self.status(self.proc.pid, "busy")
        self.assertIn("nothing was ended", self.finish())
        self.assertEqual((self.killed, self.typed), ([], []))

    def test_another_process_with_that_number_is_left_alone(self):
        self.assertIn("ended before", self.finish(start="1"))
        self.assertEqual((self.killed, self.typed), ([], []))

    def test_back_to_claude_the_message_waits_for_its_prompt(self):
        here = self.dir / cli_switch.HERE
        here.parent.mkdir(parents=True)
        here.write_text('{"busy": false}')
        self.status(7, "idle")
        with mock.patch.object(cli_switch, "program", lambda pane, ask: ("claude", 7, "1")):
            self.assertIn("has the message", self.finish("agy", "claude"))
        self.assertEqual(self.typed, ["claude", "Enter", "it's yours", "Enter"])
        self.typed.clear()
        self.run_one()
        with mock.patch.object(cli_switch, "program", lambda pane, ask: None):
            self.assertIn("takes no message", self.finish("agy", "claude"))
        self.assertEqual(self.typed, ["claude", "Enter"])


class Request(Tmp):
    def request(self, target, runs="claude", user="dfb"):
        def ask(argv, **_k):
            return {"tmux": "/dev/pts/1\n", "ps": "  30 node\n  10 bash\n  20 %s\n" % runs}.get(argv[0], "")
        with mock.patch.object(cli_switch.subprocess, "run", return_value=mock.Mock(returncode=0)) as started:
            return cli_switch.request(target, home=self.dir, ask=ask, user=user, pane="%0"), started

    def refused(self, *a, **k):
        with self.assertRaises(SystemExit) as e:
            self.request(*a, **k)
        self.assertFalse((self.dir / cli_switch.HANDOVER).exists())
        return str(e.exception)

    def test_it_refuses_before_it_changes_anything(self):
        self.assertIn("only Claude Code", self.refused("agy", user="tally"))
        self.assertIn("runs here already", self.refused("claude"))
        self.assertIn("neither", self.refused("claude", runs="vim"))

    def claude(self, *rows):
        (self.dir / ".claude/sessions").mkdir(parents=True)
        (self.dir / ".claude/sessions/20.json").write_text(json.dumps({"sessionId": "s1", "cwd": str(self.dir)}))
        (self.dir / ".claude/projects/p").mkdir(parents=True)
        (self.dir / ".claude/projects/p/s1.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))

    def goal(self, text):
        return {"type": "user", "timestamp": "2026-12-29T20:00:00Z",
                "message": {"content": "<local-command-stdout>Goal set: %s</local-command-stdout>" % text}}

    def test_from_claude_with_its_loop(self):
        self.claude(row("user", "oprav to"), self.goal("STOP CONDITIONS — x"))
        text, started = self.request("agy")
        self.assertIn("End the turn now", text)
        argv = started.call_args[0][0]
        self.assertEqual(argv[argv.index("finish") + 1:argv.index("finish") + 3], ["claude", "20"])
        self.assertTrue(argv[-1].startswith("/autopilot You take over"), argv[-1])
        out = self.dir / cli_switch.HANDOVER
        self.assertIn("**owner:** oprav to", out.read_text())
        self.assertEqual(out.stat().st_mode & 0o777, 0o600)

    def test_from_claude_with_another_goal(self):
        self.claude(self.goal("all tests pass"))
        _text, started = self.request("agy")
        self.assertTrue(started.call_args[0][0][-1].startswith("You take over"))
        self.assertIn("all tests pass", (self.dir / cli_switch.HANDOVER).read_text())

    def test_from_agy(self):
        here = self.dir / cli_switch.HERE
        here.parent.mkdir(parents=True)
        here.write_text(json.dumps({"cwd": str(self.dir), "transcript": "", "loop": "loop-c1.jsonl", "busy": True}))
        here.with_name("loop-c1.jsonl").write_text("{}")
        text, started = self.request("claude", runs="agy")
        self.assertIn("agy ends when", text)
        self.assertEqual(started.call_args[0][0][-2], "claude")
        self.assertTrue(started.call_args[0][0][-1].startswith("You take over"))
        self.assertIn("it was running", (self.dir / cli_switch.HANDOVER).read_text())


class Accounts(unittest.TestCase):
    def test_who_gets_the_skill(self):
        self.assertIn("switch-program", airuleset.skill_names_for_user("songplayer"))
        for user in ("tally", "newlevel", "david3"):
            self.assertNotIn("switch-program", airuleset.skill_names_for_user(user), user)


if __name__ == "__main__":
    unittest.main()
