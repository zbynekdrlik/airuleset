"""#1434 (owner, 29.12.2026: yes, in every project): the watchdog ends an overgrown window that is at
rest and `start_again` opens it again, where the launcher shrinks the file of the conversation."""
import json
import os
import signal
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]

import watchdog  # noqa: E402
from test_start_again_1536 import NOW, SHELL, Tmux, _Box  # noqa: E402
from watchdog import goal, overgrown, session_status  # noqa: E402
from watchdog import start_again as sr  # noqa: E402

PROMPT = "● hotovo\n────\n❯ \n────\n"
WAIT = "python3 ~/devel/airuleset/airuleset.py stream-wait"


class Panes(Tmux):
    def __call__(self, argv, **kw):
        if argv[-1] == "#{pane_pid}":
            return "7\n"
        return super().__call__(argv, **kw)


class Heartbeat(unittest.TestCase):
    """What the Stop hook notes about the background work of a window."""

    def note(self, *commands, **more):
        tasks = [{"id": "b", "type": "shell", "status": "running", "command": c} for c in commands]
        return session_status.build_heartbeat({"background_tasks": tasks, "session_crons": [], **more}, "stop")

    def test_only_the_waiter_of_an_idle_goal_is_a_wait(self):
        for command in (WAIT, "cd /x && " + WAIT, WAIT + " 2>&1 | tail -30", "sleep 6; " + WAIT):
            self.assertEqual(self.note(command)["running"], ["wait"], command)
        for command in ("cargo build", "cargo build && " + WAIT, WAIT + " && ./deploy.sh", WAIT + " --left",
                        "gh run watch 1", "sleep 600", "echo 'airuleset.py stream-wait'", ""):
            self.assertEqual(self.note(command)["running"], ["shell"], command)

    def test_what_ended_does_not_count_and_no_command_is_kept(self):
        tasks = [{"type": "shell", "status": "completed", "command": "x SECRETWORD"},
                 {"type": "subagent", "status": "running", "description": "SECRETWORD"}]
        got = session_status.build_heartbeat({"background_tasks": tasks, "session_crons": [{}]}, "stop")
        self.assertEqual((got["running"], got["crons"]), (["subagent"], 1))
        self.assertNotIn("SECRETWORD", json.dumps(got))

    def test_an_unknown_shape_is_said_as_unknown(self):
        for payload in ({}, {"background_tasks": None}, {"background_tasks": "x"}):
            self.assertIsNone(session_status.build_heartbeat(payload, "stop")["running"])
        self.assertEqual(self.note()["running"], [])
        self.assertEqual(session_status.build_heartbeat({"background_tasks": ["?"], "session_crons": []}, "stop")["running"], ["?"])
        self.assertNotIn("running", session_status.build_heartbeat({"background_tasks": []}, "session_start"))


class _Window(_Box):
    """One overgrown window at rest: its goal has nothing to do, one `stream-wait` runs."""

    def setUp(self):
        super().setUp()
        self.person = self.errors = False
        self.killed, self.stubborn, self.free, self.memory = [], False, 10**12, 10**12
        for target, name, value in (
                (overgrown, "MIN_BYTES", 5000), (overgrown, "same_process", lambda pid, start: int(pid) in self.alive),
                (overgrown, "_kill", self.kill), (overgrown, "_free", lambda _p: self.free),
                (overgrown, "_memory", lambda _pid: self.memory), (overgrown, "_command", lambda _pid: self.shell),
                (goal, "_recovery_recent_human", lambda *_a, **_k: self.person),
                (watchdog, "transcript_last_error", lambda _t: "API Error" if self.errors else "")):
            p = mock.patch.object(target, name, value)
            p.start()
            self.addCleanup(p.stop)
        self.tmux = Panes()
        self.shell = "bash"
        self.window()

    def window(self, sid="s1", pid=100, size=9000, status="shell", rest=600, running=("wait",), crons=0, model="claude-opus-5-6",
               argv=("--dangerously-skip-permissions", "--model", "claude-opus-5-6[1m]", "-c"), **kw):
        self.session(sid, pid, status=status, statusUpdatedAt=int((self.now - rest) * 1000), **kw)
        self.tpath = self.projects / watchdog.encode_project_dir(kw.get("cwd") or self.app) / (sid + ".jsonl")
        at = time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime(self.now - rest - 5))
        rows = [{"type": "user", "timestamp": at, "message": {"content": "x" * size}},
                {"type": "assistant", "timestamp": at, "message": {"model": model, "content": []}}]
        self.tpath.write_text("".join(json.dumps(r) + "\n" for r in rows))
        os.utime(self.tpath, (self.now - rest, self.now - rest))
        d = self.home / ".claude" / "session-status"
        d.mkdir(exist_ok=True)
        self.beat = d / (sid + ".json")
        self.beat.write_text(json.dumps({"sid": sid, "kind": "main", "last_turn": "stop",
                                         "running": None if running is None else list(running), "crons": crons}))
        os.utime(self.beat, (self.now - rest, self.now - rest))
        self.argv = {pid: list(argv)}
        p = mock.patch.object(overgrown, "_argv", lambda pid: self.argv.get(int(pid)))
        p.start()
        self.addCleanup(p.stop)
        self.tmux.panes["%0"] = ["app", "claude", self.app, PROMPT]

    def kill(self, pid, sig):
        self.killed.append((pid, sig))
        if self.stubborn and sig == signal.SIGTERM:
            return
        self.ends(pid, crash=sig == signal.SIGKILL)
        self.tmux.panes["%0"] = ["app", "bash", self.app, SHELL]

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

    def test_an_idle_compaction_after_the_last_turn_is_no_work(self):
        at = time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime(self.now - 400))
        with open(self.tpath, "a") as f:
            f.write(json.dumps({"type": "user", "isCompactSummary": True, "timestamp": at, "message": {"content": "y"}}) + "\n")
        self.sweep()
        self.assertEqual(len(self.killed), 1)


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
        for kw in ({"running": ("wait", "shell")}, {"running": ("subagent",)}, {"crons": 1}, {"running": None}):
            self.setUp()
            self.window(**kw)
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
            with mock.patch.object(watchdog, "pane_at_idle_prompt", lambda cap: False):
                self.stays("prompt")
        self.setUp()
        self.tmux.scrolled = True
        self.stays("prompt")

    def test_the_owner_stopped_it(self):
        self.latch = "stopped"
        self.stays("owner")

    def test_an_error_stands_there(self):
        self.errors = True
        self.stays("error")

    def test_another_model_or_another_kind_of_start(self):
        for kw in ({"model": "claude-fable-5-2"}, {"argv": ("--dangerously-skip-permissions",)},
                   {"argv": ("--model", "claude-opus-5-6[1m]")},
                   {"argv": ("--dangerously-skip-permissions", "--model", "claude-opus-5-6", "--add-dir", "/x")}):
            self.setUp()
            self.window(**kw)
            self.stays("launcher")

    def test_two_conversations_in_one_folder(self):
        self.window("s2", 101, size=10, tmux="app:@1.%1")
        self.stays("folder")
        self.setUp()
        newer = self.tpath.with_name("s9.jsonl")              # `claude` would open that one
        newer.write_text(json.dumps({"type": "user", "entrypoint": "cli", "cwd": self.app}) + "\n")
        os.utime(newer, (self.now, self.now))
        self.stays("folder")

    def test_no_shell_under_it(self):
        self.shell = "claude"
        self.stays("shell")

    def test_a_restart_would_not_make_it_smaller(self):
        (self.home / ".claude" / "airuleset-session-shrink.json").write_text(json.dumps({"s1": 9000}))
        self.stays("smaller")
        self.setUp()
        Path(str(self.tpath) + ".shrink-20261229T000000Z.failed.gz").write_text("x")
        self.stays("smaller")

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
        self.window(status="busy")
        self.assertIn("works", " ".join(self.sweep()))
        self.assertEqual(self.sweep(), [])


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

    def test_one_that_does_not_end_is_killed_a_minute_later_and_comes_back(self):
        self.stubborn = True
        self.sweep()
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
        self.tmux.panes["%1"] = ["two", "claude", str(self.home / "devel" / "two"), PROMPT]
        self.argv = {100: ["--dangerously-skip-permissions", "--model", "claude-opus-5-6[1m]"],
                     101: ["--dangerously-skip-permissions", "--model", "claude-opus-5-6[1m]"]}
        self.sweep()
        self.assertEqual(len(self.killed), 1)

    def test_an_unreadable_window_does_not_stop_the_sweep(self):
        (self.home / ".claude" / "session-status" / "s1.json").write_text("{")
        self.assertIn("background", " ".join(self.sweep()))
        self.assertEqual(self.killed, [])


class Wired(unittest.TestCase):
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
