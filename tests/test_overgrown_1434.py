"""#1434 (owner, 29.12.2026: yes, in every project): the watchdog ends an overgrown window that is at
rest and `start_again` opens it again, where the launcher shrinks the file of the conversation."""
import json
import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]

import cli_fleet  # noqa: E402
import watchdog  # noqa: E402
import test_session_shrink_goal_1434 as goals  # noqa: E402
from test_start_again_1536 import NOW, SHELL, Tmux, _Box  # noqa: E402
from watchdog import goal, overgrown, pane_classify, send_outcome, session_status  # noqa: E402
from watchdog import start_again as sr  # noqa: E402

PROMPT = "● hotovo\n────\n❯ \n────\n"
WAIT = "python3 ~/devel/airuleset/airuleset.py stream-wait"


class Panes(Tmux):
    def __call__(self, argv, **kw):
        if argv[-1] == "#{pane_pid}":
            return argv[argv.index("-t") + 1].strip("%") + "\n"          # pane %3 has the process 3
        return super().__call__(argv, **kw)


class Heartbeat(unittest.TestCase):
    """What the Stop hook notes about the background work of a window."""

    def note(self, *commands, **more):
        tasks = [{"id": "b", "type": "shell", "status": "running", "command": c} for c in commands]
        return session_status.build_heartbeat({"background_tasks": tasks, "session_crons": [], **more}, "stop")

    def test_only_the_waiter_of_an_idle_goal_is_a_wait(self):
        for command in (WAIT, 'nohup python3 "$HOME/devel/airuleset/airuleset.py" stream-wait', "timeout -k 5 600 " + WAIT,
                        "A=1 /usr/bin/python3 -u /x/airuleset.py stream-wait --max 60", "# waits\n" + WAIT + " | head -5", "cd /x && " + WAIT, WAIT + " 2>&1 | tail -30", "sleep 6; " + WAIT, WAIT + " --rest"):
            self.assertEqual(self.note(command)["running"], ["wait"], command)
        for command in ("cargo build", "cargo build && " + WAIT, WAIT + " & cargo build", "cd /x & cargo build; " + WAIT, "echo $(./deploy.sh); " + WAIT,
                        "echo `./deploy.sh`; " + WAIT, WAIT + " > >(./x)", WAIT + " <<EOF\nx\nEOF", WAIT + "; echo " + "x" * 1000, WAIT + " && ./deploy.sh", WAIT + " --left",
                        "gh run watch 1", "sleep 600", "echo 'airuleset.py stream-wait'", ""):
            self.assertEqual(self.note(command)["running"], ["shell"], command)

    def test_what_ended_does_not_count_and_no_command_is_kept(self):
        tasks = [{"type": "shell", "status": "completed", "command": "x SECRETWORD"},
                 {"type": "subagent", "status": "running", "description": "SECRETWORD"}]
        got = session_status.build_heartbeat({"background_tasks": tasks, "session_crons": [{}]}, "stop")
        self.assertEqual((got["running"], got["crons"]), (["subagent"], 1))
        tasks[1]["status"] = "pending"                       # listed, so it is in flight
        self.assertEqual(session_status.running_tasks({"background_tasks": tasks}), ["subagent"])
        self.assertNotIn("SECRETWORD", json.dumps(got))

    def test_an_unknown_shape_is_said_as_unknown(self):
        for payload in ({}, {"background_tasks": None}, {"background_tasks": "x"}):
            self.assertIsNone(session_status.build_heartbeat(payload, "stop")["running"])
        self.assertEqual(self.note()["running"], [])
        self.assertEqual(session_status.build_heartbeat({"background_tasks": ["?"], "session_crons": []}, "stop")["running"], ["?"])
        self.assertNotIn("running", session_status.build_heartbeat({"background_tasks": []}, "session_start"))

    def test_when_the_next_reminder_is_due_is_kept_without_its_text(self):
        """Read on 2.1.2027 from a Stop of Claude Code 2.1.358."""
        once = {"id": "c94eb4db", "schedule": "7 10 8 2 *", "recurring": False, "prompt": "SECRETWORD", "next_fire_at": 1802077620000}
        daily = {"id": "8aa5a84b", "schedule": "13 4 * * *", "recurring": True, "prompt": "SECRETWORD", "next_fire_at": 1798861380000}
        for crons, want in (([], (0, None)), ([once], (1, 1802077620)), ([once, daily], (2, 1798861380)),
                            ([once, {"id": "x"}], (2, None)), (["?"], (1, None)), (None, (None, None))):
            got = self.note(session_crons=crons)
            self.assertEqual((got["crons"], got["cron_next"]), want)
            self.assertNotIn("SECRETWORD", json.dumps(got))


class _Window(_Box):
    """One overgrown window at rest: its goal has nothing to do, one `stream-wait` runs."""

    def setUp(self):
        super().setUp()
        self.person = self.errors = False
        self.killed, self.stubborn, self.free, self.memory = [], False, 10**12, 10**12
        self.argv, self.pane_of = {}, {}
        for target, name, value in (
                (overgrown, "MIN_BYTES", 5000), (overgrown, "same_process", lambda pid, start: int(pid) in self.alive),
                (overgrown, "_kill", self.kill), (overgrown, "_argv", lambda pid: self.argv.get(int(pid))), (overgrown, "_free", lambda _p: self.free),
                (overgrown, "_memory", lambda _pid: self.memory), (overgrown, "_command", lambda _pid: self.shell),
                (overgrown, "_folder", lambda pid: os.path.realpath(self.shell_in or self.tmux.panes["%" + pid][2])),
                (goal, "_recovery_recent_human", lambda *_a, **_k: self.person),
                (watchdog, "transcript_last_error", lambda _t: "API Error" if self.errors else "")):
            p = mock.patch.object(target, name, value)
            p.start()
            self.addCleanup(p.stop)
        self.tmux = Panes()
        self.shell, self.shell_in = "bash", None
        self.window()

    def window(self, sid="s1", pid=100, size=9000, recorded=None, status="shell", rest=600, running=("wait",), crons=0, due=None, model="claude-opus-5-6",
               argv=("--dangerously-skip-permissions", "--model", "claude-opus-5-6[1m]", "-c"), **kw):
        self.session(sid, pid, status=status, statusUpdatedAt=int((self.now - rest) * 1000), **kw)
        self.tpath = self.projects / watchdog.encode_project_dir(kw.get("cwd") or self.app) / (sid + ".jsonl")
        at = time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime(self.now - rest - 5))
        rows = [{"type": "user", "timestamp": at, "cwd": recorded or kw.get("cwd") or self.app, "message": {"content": "x" * size}},
                {"type": "assistant", "timestamp": at, "message": {"model": model, "content": []}}]
        self.tpath.write_text("".join(json.dumps(r, separators=(",", ":")) + "\n" for r in rows))        # as Claude Code writes them
        os.utime(self.tpath, (self.now - rest, self.now - rest))
        d = self.home / ".claude" / "session-status"
        d.mkdir(exist_ok=True)
        self.beat = d / (sid + ".json")
        self.beat.write_text(json.dumps({"sid": sid, "kind": "main", "last_turn": "stop",
                                         "running": None if running is None else list(running), "crons": crons,
                                         "cron_next": due and self.now + due}))
        os.utime(self.beat, (self.now - rest, self.now - rest))
        self.argv[pid] = list(argv)
        self.pane_of[pid] = "%" + kw.get("tmux", "app:@0.%0").rsplit("%", 1)[1]
        self.tmux.panes[self.pane_of[pid]] = [kw.get("tmux", "app:").split(":")[0], "claude", kw.get("cwd") or self.app, PROMPT]

    def send(self, pane, text, run=None, tpath=None, **kw):
        return super().send(pane, text, **kw)

    def kill(self, pid, sig):
        self.killed.append((pid, sig))
        if self.stubborn and sig == signal.SIGTERM:
            return
        self.ends(pid, crash=sig == signal.SIGKILL)
        self.tmux.panes[self.pane_of[pid]][1::2] = ["bash", SHELL]

    def sweep(self, minutes=1, dry_run=False):
        """The order of `run_once`: observe, this job, start-again."""
        self.now += minutes * 60

        def save():
            if not self.full:
                self.saved.append(json.dumps(self.state))
            return not self.full

        def nap(_s):
            if self.killed and self.killed[0][0] in self.alive and not self.stubborn:
                raise AssertionError("waits for a process that ended")
        args = self.state, self.projects, self.now, self.tmux
        return (sr.observe(*args, save) + overgrown.run_job(*args, nap, save, dry_run)
                + sr.job(*args, lambda _s: None, save))


class AtRest(_Window):
    def test_it_is_ended_and_opened_again_in_its_pane_in_one_sweep(self):
        logs = " ".join(self.sweep())
        self.assertEqual(self.killed, [(100, signal.SIGTERM)])
        self.assertEqual(self.starts(), ["%0"])
        self.assertIn("overgrown", logs)
        saved = json.loads(self.saved[0])                    # known before the window was ended
        self.assertEqual(saved[sr.KEY]["todo"]["s1"]["why"], "size")
        self.window(pid=101, size=10, status="busy", rest=0)              # the launcher made the file small
        self.assertIn("works", " ".join(self.sweep()))
        self.assertIn("0.0 MB before, 0.0 MB after", " ".join(self.sweep()))
        self.assertEqual((self.sent, self.starts(), len(self.killed)), ([], ["%0"], 1))
        self.assertEqual(self.sweep(), [])

    def test_a_window_without_a_goal_is_told_to_start_its_waits_again(self):
        self.sweep()
        self.window(pid=101, size=10, status="idle", rest=0, running=())
        self.sweep()
        self.assertEqual(len(self.sent), 1)
        self.assertIn("200 MB", self.sent[0][1])

    def test_an_idle_one_is_only_opened_again(self):
        self.window(status="idle", running=())
        self.sweep()
        self.window(pid=101, size=10, status="idle", rest=0, running=())
        self.assertIn("nothing to go on with", " ".join(self.sweep()))
        self.assertEqual((self.starts(), self.sent), (["%0"], []))

    def test_a_small_one_never(self):
        self.window(size=100)
        self.assertEqual((self.sweep(), self.killed), ([], []))

    def test_a_compaction_after_the_last_turn_is_no_work(self):
        at = time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime(self.now - 400))
        with open(self.tpath, "a") as f:
            for row in ({"isCompactSummary": True, "message": {"content": "y"}},
                        {"message": {"content": "<command-name>/compact</command-name>"}},
                        {"message": {"content": "<local-command-stdout>Compacted</local-command-stdout>"}},
                        {"isSidechain": True, "message": {"content": "y"}}):
                f.write(json.dumps({"type": "user", "timestamp": at, **row}) + "\n")
        self.sweep()
        self.assertEqual(len(self.killed), 1)


class WentOnInAWorktree(_Window):
    def test_it_is_ended_too(self):
        """30.12.2026: the last rows of codex-bridge name a worktree, 8 MB back the project."""
        self.window(size=100)
        away = {"type": "assistant", "timestamp": "2026-12-29T00:00:00.000Z", "cwd": self.app + "/.claude/worktrees/issue-1",
                "message": {"model": "claude-opus-5-6", "content": [{"type": "text", "text": "x" * (5 << 20)}]}}
        rows = self.tpath.read_text() + json.dumps(away, separators=(",", ":")) + "\n"
        st = self.tpath.stat()
        self.tpath.write_text(rows)
        os.utime(self.tpath, (st.st_mtime, st.st_mtime))
        self.assertIn("ended and opened again", "\n".join(self.sweep()))
        self.assertEqual(self.killed, [(100, signal.SIGTERM)])


class ShrunkBefore(_Window):
    """31.12.2026: vswitcher rested all night with 254 MB. The launcher leaves the goal of a shrink beside
    the file until the next start, and the job took that note for a shrink that was cut off."""

    def note(self, goal, *rows):
        Path(str(self.tpath) + ".shrink-goal").write_text(goal)
        st = self.tpath.stat()
        with open(self.tpath, "a") as f:
            f.writelines(row + "\n" for row in rows)
        os.utime(self.tpath, (st.st_mtime, st.st_mtime))

    def test_it_is_ended_again_once_its_goal_is_back(self):
        cleared = json.dumps({"type": "user", "message": {"content": "<local-command-stdout>Goal cleared: x</local-command-stdout>"}})
        for owed, rows in (("x", (goals._arm(), goals._goal(False))), ("x", (goals._arm(), cleared)), ("", ())):
            self.setUp()
            self.note(owed, *rows)
            self.assertIn("ended and opened again", "\n".join(self.sweep()), rows)
            self.assertEqual(self.killed, [(100, signal.SIGTERM)])

    def test_it_stays_while_the_next_start_would_only_give_the_goal_back(self):
        self.note("x")
        logs = " ".join(self.sweep())
        self.assertIn("would not make it smaller: its goal", logs)
        self.assertEqual((self.killed, self.tmux.typed), ([], []))

    def test_the_whole_file_is_read_once_while_the_window_rests(self):
        """The look at the prompt stays the last one before the end: nobody loses what they began to type."""
        import cli_session_shrink as css
        self.note("x", goals._arm())
        free, self.tmux.panes["%0"][3] = self.tmux.panes["%0"][3], PROMPT + "  › stashed"
        with mock.patch.object(css, "owed_goal", wraps=css.owed_goal) as read:
            for _ in range(3):
                self.sweep()
            self.assertEqual((self.killed, read.call_count), ([], 1))
            self.tmux.panes["%0"][3] = free
            self.assertIn("ended and opened again", "\n".join(self.sweep()))
            self.assertEqual(read.call_count, 1)


    def test_another_process_of_the_conversation_is_looked_at_anew(self):
        import cli_session_shrink as css
        self.tmux.panes["%0"][3] = PROMPT + "  › stashed"
        self.sweep()
        self.ends(100)
        self.window(pid=101)
        self.tmux.panes["%0"][3] = PROMPT + "  › stashed"
        with mock.patch.object(css, "owed_goal", wraps=css.owed_goal) as read:
            self.sweep()
        self.assertEqual(read.call_count, 1)

    def test_the_note_of_an_older_conversation_is_no_obstacle(self):
        """Shrunk with a goal, then `/clear`: the launcher uses up only the note of the newest file (review)."""
        for kept in (True, False):
            self.setUp()
            older = self.tpath.with_name("s0.jsonl")
            older.with_name("s0.jsonl.shrink-goal").write_text("x")
            if kept:
                older.write_text('{"type":"user","entrypoint":"cli","cwd":"%s"}\n' % self.app)
                os.utime(older, (self.now - 86400, self.now - 86400))
            self.assertIn("ended and opened again", "\n".join(self.sweep()), kept)

    def test_a_file_whose_launcher_died_right_after_the_rewrite_is_still_its_window(self):
        """It begins with a row of the compactor then, and the next start puts that right (review)."""
        rows = self.tpath.read_text()
        self.tpath.write_text('{"type":"user","entrypoint":"sdk-cli","cwd":"%s"}\n' % self.app + rows)
        self.note("x", goals._arm())
        self.assertIn("ended and opened again", "\n".join(self.sweep()))

    def test_what_the_launcher_noted_meanwhile_counts_although_the_file_was_read(self):
        """Opened by hand while the job waited for the prompt, and the shrink failed at the same size (review)."""
        free, self.tmux.panes["%0"][3] = self.tmux.panes["%0"][3], PROMPT + "  › stashed"
        self.sweep()
        size = self.tpath.stat().st_size
        (self.home / ".claude" / "airuleset-session-shrink.json").write_text(json.dumps({"s1": size}))
        self.tmux.panes["%0"][3] = free
        self.sweep(61)
        self.assertEqual(self.killed, [])


class NotAtRest(_Window):
    def stays(self, why, minutes=1):
        logs = " ".join(self.sweep(minutes))
        self.assertEqual((self.killed, self.tmux.typed), ([], []), why)
        self.assertIn(why, logs)
        self.assertNotIn("todo\": {\"s1", json.dumps(self.state))

    def test_it_works_or_only_just_stopped(self):
        for kw in ({"status": "busy"}, {"status": "waiting"}, {"rest": 100}):
            self.setUp()
            self.window(**kw)
            self.stays("works")

    def test_something_runs_in_the_background(self):
        for kw in ({"running": ("wait", "shell")}, {"running": ("subagent",)}, {"running": None}):
            self.setUp()
            self.window(**kw)
            self.stays("background")

    def test_a_reminder_for_later_holds_no_window(self):
        """Claude Code brings it back with the conversation. Not one that was due meanwhile, and not a `/loop` that
        sets its own pace, at most an hour ahead (streamer rested for an hour in vain, 2.1.2027)."""
        for crons, due in ((3, None), (None, None), (3, -60), (3, 600), (3, 3600), (3, 71 * 60)):
            self.setUp()
            self.window(crons=crons, due=due)
            self.stays("reminder")
        self.setUp()
        self.window(crons=3, due=72 * 60)          # the sweep comes a minute later
        self.sweep()
        self.assertEqual(self.killed, [(100, signal.SIGTERM)])

    def test_a_helper_that_was_started_without_a_turn(self):
        """No Stop follows it, so the last record does not know it. What it wrote before that is over."""
        d = self.tpath.parent / "s1" / "subagents" / "workflows"
        d.mkdir(parents=True)
        (d / "agent-a1.jsonl").write_text("{}")
        os.utime(d / "agent-a1.jsonl", (self.now - 400, self.now - 400))
        self.stays("background")
        os.utime(d / "agent-a1.jsonl", (self.now - 900, self.now - 900))
        self.assertIn("ended and opened again", "\n".join(self.sweep()))

    def test_a_record_that_is_not_of_a_finished_turn(self):
        for more in ({"last_turn": "session_start"}, {"kind": "subagent"}):
            self.setUp()
            self.beat.write_text(json.dumps(dict(json.loads(self.beat.read_text()), **more)))
            os.utime(self.beat, (self.now - 600, self.now - 600))
            self.stays("background")

    def test_a_turn_after_the_last_stop(self):
        at = time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime(self.now - 400))
        with open(self.tpath, "a") as f:
            f.write(json.dumps({"type": "user", "timestamp": at, "message": {"content": "y"}}) + "\n")
        self.stays("background")

    def test_a_person(self):
        self.person = True
        self.stays("person")
        for screen in ("❯ rozpisany text", "Do you want to proceed?\n 1. Yes"):
            self.setUp()
            self.tmux.panes["%0"][3] = screen.replace("❯", "") if "Do" in screen else screen
            self.stays("prompt")
        self.setUp()
        self.tmux.scrolled = True
        self.stays("prompt")

    def test_what_stands_in_the_input_box(self):
        """Line breaks alone are no words of a person, and the new start takes the box away with them.
        What is out of sight, or a word under an empty first line, holds the window."""
        rule, chrome = "─" * 20, "  ⏵⏵ bypass permissions on (shift+tab to cycle)"
        def shows(top, box, bottom):
            self.setUp()
            self.tmux.panes["%0"][3] = "\n".join(["● hotovo", top, box, bottom, chrome])
            return mock.patch.object(watchdog, "pane_at_idle_prompt", pane_classify.pane_at_idle_prompt)
        for box, top, bottom in (("❯ \n  \n  rozpisany text", rule, rule), ("❯ \n  \n  ", rule, rule[:3] + " ↓ 3 more " + rule),
                                 ("  \n  ", rule[:3] + " ↑ 3 more " + rule, rule), ("❯ 1. Yes\n  2. No", rule, rule)):
            with shows(top, box, bottom), self.subTest(box=box, top=top, bottom=bottom):
                self.stays("prompt")
        for rows in (1, 2, 3):
            with shows(rule, "❯ " + "\n  " * (rows - 1), rule), self.subTest(rows=rows):
                self.sweep()
                self.assertEqual(self.killed, [(100, signal.SIGTERM)])

    def test_the_owner_stopped_it(self):
        self.latch = "stopped"
        self.stays("owner")

    def test_an_error_stands_there(self):
        self.errors = True
        self.stays("error")

    def test_another_model_or_another_kind_of_start(self):
        for kw in ({"model": "claude-fable-5-2"}, {"argv": ("--dangerously-skip-permissions",)},
                   {"argv": ("--model", "claude-opus-5-6[1m]")},
                   {"argv": ("--dangerously-skip-permissions", "--model", "claude-opus-5-5", "--model", "claude-opus-5-6")},
                   {"argv": ("--dangerously-skip-permissions", "--model", "claude-opus-5-6", "--add-dir", "/x")}):
            self.setUp()
            self.window(**kw)
            self.stays("launcher")

    def test_two_conversations_in_one_folder(self):
        self.window("s2", 101, size=10, tmux="app:@1.%1")
        self.stays("folder")
        self.setUp()
        self.window("s2", 101, size=10)                       # one that no terminal of ours shows
        rec = json.loads((self.sessions / "101.json").read_text())
        (self.sessions / "101.json").write_text(json.dumps(dict(rec, tmux=None)))
        self.stays("folder")
        self.setUp()
        cut = self.tpath.with_name("s9.jsonl")                # its shrink was cut off here: the launcher makes it a window again
        cut.write_text('{"type":"user","entrypoint":"sdk-cli","cwd":"%s"}\n' % self.app)
        os.utime(cut, (self.now, self.now))
        cut.with_name("s9.jsonl.shrink-goal").write_text("x")
        self.stays("folder")
        self.setUp()
        newer = self.tpath.with_name("s9.jsonl")              # `claude` would open that one
        newer.write_text(json.dumps({"type": "user", "entrypoint": "cli", "cwd": self.app}) + "\n")
        os.utime(newer, (self.now, self.now))
        self.stays("folder")

    def test_a_program_in_the_folder_is_no_other_conversation(self):
        other = self.tpath.with_name("s9.jsonl")
        other.write_text('{"type":"user","entrypoint":"sdk-cli","cwd":"%s"}\n' % self.app)
        os.utime(other, (self.now, self.now))
        self.sweep()
        self.assertEqual(len(self.killed), 1)

    def test_no_shell_under_it(self):
        self.shell = "claude"
        self.stays("shell")

    def test_the_session_moved_into_a_worktree(self):
        """Its record names the worktree, the shell stands in the project: `claude` would open elsewhere."""
        self.shell_in = str(self.home)
        self.stays("shell")
        self.setUp()
        link = str(self.home / "devel" / "link")              # `start_again` compares the names as they are
        os.symlink(self.app, link)
        self.window(cwd=link)
        self.tmux.panes["%0"][2] = self.app
        self.stays("shell")

    def test_a_prompt_that_is_not_free(self):
        self.tmux.panes["%0"][3] = PROMPT + "  › stashed"
        self.stays("prompt")

    def test_what_a_goal_leaves_on_the_screen_is_no_helper(self):
        """30.12.2026: codex-bridge rested for hours under the line that its goal goes on."""
        self.tmux.panes["%0"][3] = "◯ Goal not yet met… continuing (ctrl+o to expand)\n● Hotovo.\n" + PROMPT
        self.assertIn("ended and opened again", "\n".join(self.sweep()))
        self.assertEqual(self.killed, [(100, signal.SIGTERM)])

    def test_a_restart_would_not_make_it_smaller(self):
        (self.home / ".claude" / "airuleset-session-shrink.json").write_text(json.dumps({"s1": 9000}))
        self.stays("smaller")
        self.setUp()
        Path(str(self.tpath) + ".shrink-20261229T000000Z.failed.gz").write_text("x")
        self.stays("smaller")

    def test_the_launcher_would_refuse_it(self):
        """30.12.2026: codex-bridge was ended and opened again, and its file stayed as big as it was."""
        self.window(recorded="/somewhere/else")
        self.stays("smaller: no recorded cwd")
        with mock.patch("cli_session_shrink.fit", side_effect=AssertionError("read again")):      # until it has changed
            self.sweep(61)
        self.assertEqual(self.killed, [])
        self.window(size=9001)
        self.assertIn("ended and opened again", "\n".join(self.sweep()))

    def test_an_account_without_a_limit_left(self):
        """2.1.2027: david4's window was ended and came back as big, its week was used up."""
        cache = self.home / ".claude" / "airuleset-usage-cache.json"

        def week(percent, resets=3600, model=None):
            at = time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime(self.now + resets))
            cache.write_text(json.dumps({"ts": self.now, "windows": [{"percent": 3, "model": None, "resets_at": at},
                                                                    {"percent": percent, "model": model, "resets_at": at}]}))
        week(100)
        self.stays("no limit left")
        for kw in ({"percent": 99}, {"percent": 100, "resets": -5}, {"percent": 100, "model": "Fable"}):
            self.setUp()
            cache = self.home / ".claude" / "airuleset-usage-cache.json"
            week(**kw)
            self.assertIn("ended and opened again", "\n".join(self.sweep()), kw)
        for odd in ('{"windows": [{"percent": 100, "resets_at": "?"}, 1]}', '{"windows": 5}', "[]", "?"):
            self.setUp()
            (self.home / ".claude" / "airuleset-usage-cache.json").write_text(odd)
            self.assertIn("ended and opened again", "\n".join(self.sweep()), odd)

    def test_no_room(self):
        self.free = 100
        self.stays("room")
        self.setUp()
        self.memory = 100
        self.stays("room")

    def test_once_a_day(self):
        self.state = {overgrown.KEY: {"s1": {"ts": self.now - 3600, "size": 9000, "process": "99:5", "after": 9000}}}
        self.stays("day")
        self.sweep(24 * 60)
        self.assertEqual(len(self.killed), 1)

    def test_switched_off_and_dry(self):
        (self.home / ".claude" / overgrown.FLAG).write_text("")
        self.assertEqual((self.sweep(), self.killed), ([], []))
        (self.home / ".claude" / overgrown.FLAG).unlink()
        self.assertIn("at rest", " ".join(self.sweep(dry_run=True)))
        self.assertEqual((self.killed, self.tmux.typed), ([], []))

    def test_the_same_reason_is_said_once_an_hour(self):
        said = []
        for i in range(10):                                   # two reasons by turns
            self.window(status="busy" if i % 2 else "shell", running=("shell",))
            said += self.sweep()
        self.assertEqual(len(said), 2, said)
        self.window(status="busy")
        self.assertEqual(len(self.sweep(61)), 1)


class AskedForARest(_Window):
    """31.12.2026: david3's window had 859 MB and had not rested for nine days: a test run or a wait
    for CI always went on behind its prompt."""

    def works(self, minutes, **kw):
        """Sweeps while it works, its file growing with every turn. Returns the journal lines."""
        lines = []
        for i in range(minutes // 60 + 1):
            self.window(size=9000 + len(self.saved) * 10 + i, **{"running": ("shell", "wait"), "rest": 100, **kw})
            lines += self.sweep(60)
        return " ".join(lines)

    def test_a_window_that_works_for_half_a_day_is_asked_once_a_day(self):
        self.works(10 * 60)
        self.assertEqual(self.sent, [])
        self.assertIn("asked for a rest", self.works(3 * 60))
        self.assertEqual(len(self.sent), 1)
        pane, text = self.sent[0]
        self.assertEqual(pane, "%0")
        for part in ("stream-wait --rest", "start nothing new", "MB"):
            self.assertIn(part, text)
        self.assertNotIn("\n", text)
        self.works(20 * 60)
        self.assertEqual((len(self.sent), self.killed), (1, []))
        self.works(6 * 60)
        self.assertEqual(len(self.sent), 2)

    def test_then_it_rests_and_is_opened_again(self):
        self.works(14 * 60)
        self.window(size=9900, running=("wait",))
        self.assertIn("ended and opened again", " ".join(self.sweep()))
        self.window(pid=101, size=9950, running=("shell",), rest=100)      # it did not get smaller
        self.sweep()
        self.assertIn("Go on with your work", self.sent[-1][1])
        self.works(22 * 60, pid=101)
        self.assertEqual(len(self.sent), 2)                               # a day passes before the next one
        self.works(3 * 60, pid=101)
        self.assertEqual(len(self.sent), 3)

    def test_never_a_window_that_could_not_be_opened_again(self):
        for name, value in (("person", True), ("errors", True), ("free", 100), ("memory", 100), ("shell", "claude")):
            self.setUp()
            setattr(self, name, value)
            self.works(20 * 60)
            self.assertEqual(self.sent, [], name)
        self.setUp()
        self.latch = True
        self.works(20 * 60)
        self.assertEqual(self.sent, [], "the owner stopped it")
        self.setUp()
        self.works(20 * 60, argv=("--dangerously-skip-permissions", "--model", "claude-opus-5-6", "--add-dir", "/x"))
        self.assertEqual(self.sent, [], "another kind of start")
        self.setUp()
        Path(str(self.tpath) + ".shrink-goal").write_text("x")
        self.works(20 * 60)
        self.assertEqual(self.sent, [], "its goal is still owed")

    def test_the_prompt_has_to_be_free(self):
        self.works(11 * 60)
        self.window(running=("shell",), rest=100, size=9500)
        self.tmux.panes["%0"][3] = PROMPT + "  › stashed"
        self.sweep(120)
        self.assertEqual(self.sent, [])
        self.window(running=("shell",), rest=0, status="busy", size=9500)
        self.sweep(0)
        self.assertEqual(self.sent, [], "a turn runs")

    def test_a_message_that_was_not_typed_is_tried_again(self):
        self.works(11 * 60)
        with mock.patch.object(watchdog, "send_verified", lambda *a, **kw: send_outcome.SendOutcome("not-typed")):
            self.works(120)
        self.assertEqual(self.sent, [])
        self.works(60)
        self.assertEqual(len(self.sent), 1)

    def test_whatever_was_typed_counts_as_asked(self):
        """An answer that came late, or an Enter that was swallowed: 13 times a day the same text (review)."""
        for kind in ("delivered-unconfirmed", "unconfirmed", "swallowed", "typed-stranded"):
            self.setUp()
            seen = []
            with mock.patch.object(watchdog, "send_verified",
                                   lambda *a, **kw: seen.append(1) or send_outcome.SendOutcome(kind)):
                self.works(30 * 60)
            self.assertEqual(len(seen), 1, kind)

    def test_a_window_with_scheduled_tasks_or_an_unknown_background_is_not_asked(self):
        for kw in ({"crons": 2}, {"crons": None}, {"running": None}, {"crons": 1, "due": 600}, {"crons": 1, "due": 3 * 3600}):           # the sweep comes an hour later
            self.setUp()
            self.works(20 * 60, **kw)
            self.assertEqual(self.sent, [], kw)
        self.setUp()
        self.works(20 * 60, crons=1, due=86400)                # two hours ahead it would rest in vain (review)
        self.assertEqual(len(self.sent), 1)

    def test_a_window_that_waits_for_its_helpers_is_not_asked(self):
        """Enter is swallowed there (#714, review)."""
        self.works(11 * 60)
        self.window(running=("subagent",), rest=100, size=9500)
        self.tmux.panes["%0"][3] = "✻ Waiting for 2 background agents to finish\n" + PROMPT
        self.sweep(120)
        self.assertEqual(self.sent, [])

    def test_a_turn_that_begins_during_the_look_into_the_file(self):
        self.works(11 * 60)
        look = overgrown._no_start

        def slow(*a):
            why = look(*a)
            rec = json.loads((self.sessions / "100.json").read_text())
            (self.sessions / "100.json").write_text(json.dumps(dict(rec, status="busy")))
            return why
        with mock.patch.object(overgrown, "_no_start", slow):
            self.works(120)
        self.assertEqual(self.sent, [])

    def test_the_switch_of_this_message(self):
        """A new kind of message to the owner's windows starts switched off, and they decide."""
        self.assertIn(overgrown.KIND, watchdog.MACHINE_NUDGE_KINDS)
        self.assertFalse(any(overgrown.KIND in kinds for kinds in cli_fleet.NUDGE_PROFILES.values()))
        with mock.patch.object(watchdog, "nudges_enabled", lambda kind=None, home=None: kind != overgrown.KIND):
            self.works(20 * 60)
        self.assertEqual(self.sent, [])

    def test_two_windows_are_asked_one_after_the_other(self):
        other = str(self.home / "devel" / "other")
        os.makedirs(other)
        for i in range(14):
            self.window(running=("shell",), rest=100, size=9000 + i)
            self.window("s2", 102, running=("shell",), rest=100, size=9000 + i, cwd=other, tmux="other:@1.%1")
            before = len(self.sent)
            self.sweep(60)
            self.assertLessEqual(len(self.sent) - before, 1)
        self.assertEqual(sorted(p for p, _t in self.sent), ["%0", "%1"])

    def test_one_without_a_goal_that_obeys_and_only_stops_is_told_to_go_on(self):
        """It had been told to start nothing new, and stood still for good afterwards (review)."""
        self.works(14 * 60)
        self.window(size=9900, status="idle", running=())
        self.assertIn("ended and opened again", " ".join(self.sweep()))
        self.window(pid=101, size=10, status="idle", rest=0, running=())
        self.sweep()
        self.assertIn("Go on with your work", self.sent[-1][1])

    def test_an_ask_of_long_ago_starts_no_work(self):
        """Asked, opened again small by its owner, finished and idle for days (review)."""
        self.works(14 * 60)
        self.assertEqual(len(self.sent), 1)
        self.window(size=10, status="idle", running=())
        self.sweep()
        self.window(size=9900, status="idle", running=())
        self.assertIn("ended and opened again", " ".join(self.sweep()))
        self.window(pid=101, size=10, status="idle", rest=0, running=())
        self.assertIn("nothing to go on with", " ".join(self.sweep()))
        self.assertEqual(len(self.sent), 1)

    def test_nor_does_one_of_the_day_before(self):
        self.works(14 * 60)
        self.window(size=9900, status="idle", running=(), rest=600)
        self.person = True
        self.sweep(25 * 60)
        self.person = False
        self.window(size=9900, status="idle", running=())
        self.assertIn("ended and opened again", " ".join(self.sweep()))
        self.window(pid=101, size=10, status="idle", rest=0, running=())
        self.assertIn("nothing to go on with", " ".join(self.sweep()))

    def test_it_counts_as_a_message_of_the_day(self):
        self.works(14 * 60)
        self.assertIn(overgrown.KIND, self.state["nudge_cadence"]["s1"])

    def test_the_time_starts_anew_once_the_file_is_small(self):
        self.works(11 * 60)
        self.window(size=10)
        self.sweep()
        self.works(11 * 60)
        self.assertEqual(self.sent, [])
        self.works(2 * 60)
        self.assertEqual(len(self.sent), 1)

    def test_the_disk_knows_it_before_the_message_is_typed(self):
        self.works(11 * 60)
        self.full = True
        self.works(120)
        self.assertEqual(self.sent, [])                                   # what cannot be saved is not asked
        self.full, seen = False, []
        with mock.patch.object(watchdog, "send_verified", lambda *a, **kw: seen.append(json.loads(self.saved[-1]))):
            self.works(60)
        self.assertGreater(seen[0][overgrown.KEY]["s1"]["ask_at"], self.now + 20 * 3600)
        self.assertIn("asked", seen[0][overgrown.KEY]["s1"])

    def test_an_ask_that_breaks_does_not_stop_the_sweep(self):
        self.works(11 * 60)
        with mock.patch.object(watchdog, "send_verified", side_effect=OSError("no tmux")):
            self.assertIn("cannot be read", self.works(120))

    def test_a_dry_look_and_the_switch_ask_nothing(self):
        self.works(11 * 60)
        self.window(running=("shell",), rest=100)
        self.now += 7200
        self.sweep(1, dry_run=True)
        (self.home / ".claude" / overgrown.FLAG).write_text("")
        self.works(180)
        self.assertEqual(self.sent, [])


class ThingsGoWrong(_Window):
    def test_a_state_that_cannot_be_saved_ends_nothing(self):
        self.sweep_ok = self.full = True
        self.saved.append(json.dumps(self.state))
        self.now += 60
        lines = sr.observe(self.state, self.projects, self.now, self.tmux, lambda: False)
        lines += overgrown.run_job(self.state, self.projects, self.now, self.tmux, lambda _s: None, lambda: False)
        self.assertEqual(self.killed, [])
        self.assertIn("cannot be saved", " ".join(lines))
        self.assertEqual(self.state[sr.KEY]["todo"], {})

    def test_a_turn_that_starts_at_the_last_moment(self):
        def save():
            rec = json.loads((self.sessions / "100.json").read_text())
            (self.sessions / "100.json").write_text(json.dumps(dict(rec, status="busy")))
            return True
        self.now += 60
        sr.observe(self.state, self.projects, self.now, self.tmux, save)
        (self.sessions / "100.json").write_text(json.dumps(dict(json.loads((self.sessions / "100.json").read_text()), status="shell")))
        overgrown.run_job(self.state, self.projects, self.now, self.tmux, lambda _s: None, save)
        self.assertEqual((self.killed, self.state[sr.KEY]["todo"]), ([], {}))

    def test_a_turn_that_starts_during_the_last_look(self):
        def pane(*_a):
            rec = json.loads((self.sessions / "100.json").read_text())
            looks.append(1)
            if len(looks) == 2:
                (self.sessions / "100.json").write_text(json.dumps(dict(rec, status="busy", statusUpdatedAt=self.now * 1000)))
            return ""
        looks = []
        with mock.patch.object(overgrown, "_pane", pane):
            self.assertIn("works", " ".join(self.sweep()))
        self.assertEqual((len(looks), self.killed, self.state[sr.KEY]["todo"]), (2, [], {}))

    def leftover(self):
        """The sweep was cut off between the saved state and the signal."""
        with mock.patch.object(overgrown, "_kill", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                self.sweep()
        self.state = json.loads(self.saved[-1])
        self.assertIn("s1", self.state[sr.KEY]["todo"])

    def test_a_window_that_was_never_told_to_end_is_not_killed(self):
        self.leftover()
        self.window(status="busy", rest=0)
        self.assertIn("goes on", " ".join(self.sweep()))
        self.assertEqual((self.killed, self.state[sr.KEY]["todo"], self.starts()), ([], {}, []))
        self.window()                                         # and its turn comes again at once
        self.sweep()
        self.assertEqual(self.killed, [(100, signal.SIGTERM)])

    def test_nor_when_the_job_is_switched_off_or_only_looks(self):
        self.leftover()
        self.sweep(dry_run=True)
        self.assertEqual(self.killed, [])
        (self.home / ".claude" / overgrown.FLAG).write_text("")
        self.sweep()
        self.assertEqual((self.killed, self.state[sr.KEY]["todo"]), ([], {}))

    def test_the_owner_closes_it_before_it_was_told(self):
        self.leftover()
        (self.home / ".claude" / "history.jsonl").write_text(json.dumps(
            {"display": "/exit", "timestamp": (self.now + 30) * 1000, "sessionId": "s1"}) + "\n")
        self.ends()
        self.tmux.panes["%0"][1::2] = ["bash", SHELL]
        self.sweep(), self.sweep()
        self.assertEqual(self.starts(), [])

    def test_the_sweep_was_cut_off_right_after_the_signal(self):
        def cut(pid, sig):
            self.kill(pid, sig)
            raise KeyboardInterrupt
        with mock.patch.object(overgrown, "_kill", cut), self.assertRaises(KeyboardInterrupt):
            self.sweep()
        self.state = json.loads(self.saved[-1])               # known, but not that it was told
        self.assertEqual(self.killed, [(100, signal.SIGTERM)])
        self.sweep()
        self.assertEqual(self.starts(), ["%0"])

    def test_a_cut_between_claude_and_enter_is_made_good_once(self):
        self.sweep()
        for _ in range(4):
            self.sweep()
        self.assertEqual(self.starts(), ["%0"])
        self.sweep(2), self.sweep()
        self.assertEqual(self.starts(), ["%0", "%0"])
        self.sweep(6), self.sweep()
        self.assertEqual(self.starts(), ["%0", "%0"])

    def typed_only(self, children):
        self.sweep()
        self.tmux.panes["%0"][3] = SHELL + "claude"
        typed = len(self.tmux.typed)
        with mock.patch.object(sr, "_children", lambda _p: children):
            self.sweep(3)
            self.assertEqual(len(self.tmux.typed), typed)
            self.sweep(4), self.sweep(2)
        return self.tmux.typed[typed:]

    def test_only_enter_was_missing(self):
        self.assertEqual(self.typed_only(""), [("%0", "Enter")])
        self.setUp()
        self.assertEqual(self.typed_only("4711"), [])         # the launcher works, it has only said nothing yet
        self.setUp()
        self.assertEqual(self.typed_only(None), [])

    def test_the_owner_opened_and_left_it_meanwhile(self):
        self.sweep()
        (self.home / ".claude" / "history.jsonl").write_text(json.dumps(
            {"display": "/exit", "timestamp": (self.now + 30) * 1000, "sessionId": "s1"}) + "\n")
        for _ in range(9):
            self.sweep()
        self.assertEqual(self.starts(), ["%0"])

    def test_the_process_and_its_file_are_gone(self):
        self.stubborn = True
        self.sweep()
        self.tpath.unlink()
        self.alive.clear()                                    # its record stays, the number may be another's soon
        self.sweep(), self.sweep()
        self.assertEqual(len(self.killed), 1)

    def test_one_that_does_not_end_is_killed_a_minute_later_and_comes_back(self):
        self.stubborn = True
        self.sweep()
        self.sweep(0.5)
        self.assertEqual(len(self.killed), 1)
        self.assertEqual((self.killed, self.starts(), self.sent), ([(100, signal.SIGTERM)], [], []))
        self.sweep()
        self.assertEqual(self.killed[-1], (100, signal.SIGKILL))
        self.sweep()
        self.assertEqual(self.starts(), ["%0"])

    def test_one_that_ends_late_is_not_taken_for_closed_by_the_owner(self):
        self.stubborn = True
        self.sweep()
        self.stubborn = False
        self.ends()
        os.utime(self.tpath, (self.now + 50, self.now + 50))           # it wrote its last rows as it ended
        self.tmux.panes["%0"] = ["app", "bash", self.app, SHELL]
        self.sweep()
        self.assertEqual((self.starts(), len(self.killed)), (["%0"], 1))

    def test_one_that_never_came_back_is_said(self):
        self.sweep()
        self.sweep(), self.sweep(20)
        self.assertIn("did not come back", " ".join(self.sweep()))
        self.assertEqual(self.sweep(), [])

    def test_one_at_a_time(self):
        self.window("s2", 101, cwd=str(self.home / "devel" / "two"), tmux="two:@0.%1")
        self.sweep()
        self.assertEqual(len(self.killed), 1)
        first, other = self.killed[0][0], {100: 101, 101: 100}[self.killed[0][0]]
        self.sweep()                                          # the first is still being opened
        self.assertEqual(len(self.killed), 1)
        name, cwd = ("app", self.app) if first == 100 else ("two", str(self.home / "devel" / "two"))
        self.window("s1" if first == 100 else "s2", first + 100, size=10, status="busy", rest=0, cwd=cwd, tmux="%s:@0.%s" % (name, self.pane_of[first]))
        self.sweep(), self.sweep()
        self.assertEqual([p for p, _sig in self.killed], [first, other])

    def test_an_unreadable_window_does_not_stop_the_sweep(self):
        (self.home / ".claude" / "session-status" / "s1.json").write_text("{")
        self.assertIn("background", " ".join(self.sweep()))
        self.assertEqual(self.killed, [])
        self.setUp()
        self.window("s0", 99, cwd=str(self.home / "devel" / "a"), tmux="a:@0.%1")
        self.state[overgrown.KEY] = {"s1": None, "s0": {"ts": "x"}, "s7": 5}
        self.assertIn("cannot be read", " ".join(self.sweep() + self.sweep()))
        self.assertEqual(self.killed, [(100, signal.SIGTERM)])

    def test_a_link_to_nowhere_in_the_folder(self):
        os.symlink("/nowhere/x", self.tpath.with_name("s8.jsonl"))
        self.sweep()
        self.assertEqual(len(self.killed), 1)


class Machine(unittest.TestCase):
    """What the other classes replace, on this very machine."""

    def started(self, *argv, **kw):
        """It has spoken, so it runs: before that /proc shows its name, but no arguments yet."""
        p = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, **kw)
        p.stdout.readline()
        return p

    def test_memory_command_and_folder(self):
        me = os.getpid()
        used = int(next(x for x in Path("/proc/self/status").read_text().splitlines() if x.startswith("VmRSS")).split()[1]) * 1024
        gone = subprocess.Popen(["true"])
        gone.wait()
        extra = overgrown._memory(me) - overgrown._memory(gone.pid)
        self.assertLess(abs(extra - used), 200 * 10**6)
        self.assertGreater(overgrown._memory(gone.pid), 10**7)
        with tempfile.TemporaryDirectory() as d:
            shell = self.started("bash", "-c", "echo; read x; exit 0", cwd=d)
            try:
                self.assertEqual((overgrown._command(shell.pid), overgrown._folder(shell.pid)), ("bash", os.path.realpath(d)))
                self.assertEqual(overgrown._argv(shell.pid), ["-c", "echo; read x; exit 0"])
            finally:
                shell.communicate(b"\n")
        self.assertEqual((overgrown._command("x"), overgrown._folder(""), overgrown._argv(gone.pid)), ("", "", None))

    def test_another_service_behind_the_window(self):
        env = dict(os.environ, ANTHROPIC_BASE_URL="http://x")
        with mock.patch.object(overgrown, "_argv", lambda _p: ["--dangerously-skip-permissions", "--model", "m[1m]"]):
            for e, other in ((env, True), ({k: v for k, v in env.items() if k != "ANTHROPIC_BASE_URL"}, False)):
                p = self.started("bash", "-c", "echo; read x", env=e)
                try:
                    self.assertIs(overgrown._other_start(p.pid, "m"), other)
                finally:
                    p.communicate(b"\n")


class Wired(unittest.TestCase):
    def test_the_timer_runs_it_with_the_state_it_saves(self):
        got = []
        with tempfile.TemporaryDirectory() as d, mock.patch.object(overgrown, "run_job", lambda *a: got.append(a) or ["overgrown x"]):
            for on in (True, False):
                logs = watchdog.run_once(now=NOW, run=lambda *_a, **_k: "", send_fn=lambda *_a, **_k: True, projects_dir=Path(d) / "projects",
                                         state_path=Path(d) / "state.json", overgrown_enabled=on)
                self.assertEqual("overgrown x" in str(logs), on)
        self.assertEqual((len(got), got[0][1], got[0][2]), (1, Path(d) / "projects", NOW))

    def test_the_job_stands_before_start_again_and_the_timer_switches_it_on(self):
        src = (ROOT / "watchdog" / "__init__.py").read_text()
        self.assertLess(src.index('_add("overgrown"'), src.index('_add("start_again"'))
        self.assertIn("overgrown_enabled=True", (ROOT / "airuleset.py").read_text())

    def test_nothing_is_ended_in_a_test_run(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(RuntimeError):
                overgrown._kill(os.getpid(), 0)
            self.assertEqual(overgrown.run_job({}, Path(d), NOW, Tmux(), None, lambda: True), [])


if __name__ == "__main__":
    unittest.main()
