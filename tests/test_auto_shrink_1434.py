"""#1434 — Job 57 `auto-shrink`: an idle session with a transcript of at least
100 MiB is restarted through the shrink, never anything else.

A candidate is a `~/.claude/sessions/<pid>.json` record (`kind: interactive`,
the pid alive with the recorded start time, a tmux pane) whose transcript is at
or over the floor. It gets exactly ONE journal line per sweep, and every gate
fails closed. Fixtures: a temp HOME, a REAL child process as the session's pid
(start time and `/proc/<pid>/environ` are real), a fake tmux runner, the #486
heartbeat in a temp status dir. The restart itself is the real `relaunch_pane`
driven through the fake runner, so the respawn argv is what tmux would get.
"""
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
import time
import unittest
import uuid
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import test_session_shrink_1395 as base                    # noqa: E402
from watchdog import auto_shrink as job                    # noqa: E402
from watchdog import goal as wgoal                         # noqa: E402
from watchdog import goal_scan                             # noqa: E402

MIB = 1024 * 1024
SEP = "─" * 120
FOOT = "  ⏵⏵ auto mode on (shift+tab to cycle)"
FLOOR = 2048


def box(row="", above="● done\n\n"):
    return above + SEP + "\n❯\xa0" + row + "\n" + SEP + "\n" + FOOT + "\n"


def _start(pid):
    with open("/proc/%d/stat" % pid) as fh:
        return fh.read().rsplit(")", 1)[1].split()[19]


class FakeTmux:
    """Answers the reads the job makes; records every call."""

    def __init__(self, activity, in_mode="0", capture=None, clients=""):
        self.activity, self.in_mode = activity, in_mode
        self.capture = box() if capture is None else capture
        self.clients, self.calls = clients, []

    def __call__(self, argv, timeout=8):
        self.calls.append(list(argv))
        if argv[:2] == ["tmux", "display-message"]:
            if argv[-1] == "#{session_activity}":
                return "" if self.activity is None else "%d\n" % self.activity
            if argv[-1] == "#{pane_in_mode}":
                return self.in_mode + "\n"
        if argv[:2] == ["tmux", "capture-pane"]:
            return self.capture
        if argv[:2] == ["tmux", "list-clients"]:
            return self.clients
        return ""

    def respawns(self):
        return [c for c in self.calls if c[:2] == ["tmux", "respawn-pane"]]


class _Job(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.root = d.name
        self.home = os.path.join(d.name, "home")
        self.cwd = os.path.join(d.name, "work")
        os.makedirs(self.cwd)
        self.sessions = os.path.join(self.home, ".claude", "sessions")
        os.makedirs(self.sessions)
        self.proj = os.path.join(self.home, ".claude", "projects", base.sanitize(self.cwd))
        os.makedirs(self.proj)
        self.status = os.path.join(d.name, "status")
        os.makedirs(self.status)
        self.now = time.time()
        self.sid = str(uuid.uuid4())
        self.pane = "%5"
        env = mock.patch.dict(os.environ, {"HOME": self.home})
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop(job.ENV, None)
        latch = mock.patch("watchdog.owner_stop.pane_latch", return_value=None)
        latch.start()
        self.addCleanup(latch.stop)
        self.child = self.spawn({"PATH": os.environ.get("PATH", "/usr/bin:/bin")})
        self.launcher = os.path.join(self.home, ".claude", "airuleset-claude-launch.sh")
        with open(self.launcher, "w") as fh:
            fh.write("#!/bin/sh\n")
        os.chmod(self.launcher, 0o755)
        self.tpath = self.transcript(base._session(self.cwd))
        self.record()
        self.heartbeat()
        self.state = {}
        self.tmux = FakeTmux(activity=int(self.now) - 7200)

    def spawn(self, env):
        p = subprocess.Popen(["sleep", "600"], env=env)
        self.addCleanup(lambda: (p.poll() is None and p.kill(), p.wait()))
        return p

    def transcript(self, lines, pad=FLOOR * 2, age=7200):
        p = os.path.join(self.proj, self.sid + ".jsonl")
        body = "\n".join(lines) + "\n"
        with open(p, "w") as fh:
            fh.write("\n" * max(0, pad - len(body)) + body)
        os.utime(p, (self.now - age, self.now - age))
        return p

    def append(self, *rows):
        st = os.stat(self.tpath)
        with open(self.tpath, "a") as fh:
            fh.write("".join(r + "\n" for r in rows))
        os.utime(self.tpath, (st.st_atime, st.st_mtime))

    def record(self, **kw):
        rec = {"pid": self.child.pid, "sessionId": self.sid, "cwd": self.cwd,
               "procStart": _start(self.child.pid), "kind": "interactive",
               "tmux": "main:@1." + self.pane, "status": "idle",
               "statusUpdatedAt": int((self.now - 3600) * 1000), "version": "2.1.353"}
        rec.update(kw)
        for k in [k for k, v in rec.items() if v is None]:
            del rec[k]
        with open(os.path.join(self.sessions, "%d.json" % self.child.pid), "w") as fh:
            json.dump(rec, fh)
        return rec

    def heartbeat(self, age=3500, **kw):
        hb = {"schema": 1, "sid": self.sid, "kind": "main", "last_turn": "stop",
              "ts": int(self.now - age), "bg_tasks": [], "crons": 0}
        hb.update(kw)
        for k in [k for k, v in hb.items() if v is None]:
            del hb[k]
        p = os.path.join(self.status, self.sid + ".json")
        with open(p, "w") as fh:
            json.dump(hb, fh)
        os.utime(p, (self.now - age, self.now - age))

    def run_job(self, panes=None, **kw):
        kw.setdefault("run", self.tmux)
        kw.setdefault("home", self.home)
        kw.setdefault("status_dir", self.status)
        kw.setdefault("min_bytes", FLOOR)
        return job.run_job(self.now, self.state, [(self.pane, self.cwd)] if panes is None
                           else panes, **kw)

    def decision(self, **kw):
        logs = self.run_job(**kw)
        self.assertEqual(len(logs), 1, logs)
        m = re.match(r"auto-shrink (\S+) sid=(\S+) (\d+)MiB -> (.*)$", logs[0])
        self.assertIsNotNone(m, logs[0])
        self.assertEqual(m.group(1), self.pane)
        self.assertEqual(m.group(2), self.sid[:8])
        return m.group(4)


class Restart(_Job):
    def test_every_gate_passing_restarts_through_the_wrapper(self):
        self.assertTrue(self.decision().startswith("restart"))
        (argv,) = self.tmux.respawns()
        self.assertEqual(argv[:7], ["tmux", "respawn-pane", "-k", "-t", self.pane, "-c", self.cwd])
        cmd = argv[7]
        self.assertTrue(cmd.startswith("bash --norc --noprofile -ic "), cmd)
        inner = shlex.split(cmd)[-1]
        self.assertTrue(inner.endswith("; exec bash -l"), inner)
        words = shlex.split(inner[:-len("; exec bash -l")])
        self.assertEqual(words[0], sys.executable)
        self.assertTrue(words[1].endswith("cli_session_restart.py"))
        self.assertTrue(os.path.isfile(words[1]))
        self.assertEqual(words[2:], ["--sid", self.sid, "--pid", str(self.child.pid),
                                     "--proc-start", _start(self.child.pid),
                                     "--transcript", self.tpath])

    def test_the_latch_is_stamped(self):
        self.decision()
        self.assertEqual(self.state[job.STATE_KEY][self.sid]["ts"], self.now)

    def test_the_goal_mark_record_is_never_written(self):
        self.state["goal_mark"] = {}
        self.decision()
        self.assertEqual(self.state["goal_mark"], {})

    def test_below_the_floor_is_silent(self):
        self.assertEqual(self.run_job(min_bytes=10 * MIB), [])
        self.assertEqual(self.tmux.calls, [])

    def test_the_default_floor_is_the_shrink_tools(self):
        import cli_session_shrink
        self.assertEqual(job.default_min_bytes(),
                         cli_session_shrink.DEFAULT_MIN_MIB * cli_session_shrink.MIB)

    def test_one_line_per_candidate(self):
        other = self.spawn({"PATH": os.environ.get("PATH", "/usr/bin:/bin")})
        sid2 = str(uuid.uuid4())
        p2 = os.path.join(self.proj, sid2 + ".jsonl")
        with open(self.tpath) as src, open(p2, "w") as dst:
            dst.write(src.read())
        os.utime(p2, (self.now - 7200, self.now - 7200))
        rec = {"pid": other.pid, "sessionId": sid2, "cwd": self.cwd,
               "procStart": _start(other.pid), "kind": "interactive",
               "tmux": "main:@2.%7", "status": "busy",
               "statusUpdatedAt": int((self.now - 3600) * 1000)}
        with open(os.path.join(self.sessions, "%d.json" % other.pid), "w") as fh:
            json.dump(rec, fh)
        logs = self.run_job(panes=[(self.pane, self.cwd), ("%7", self.cwd)])
        self.assertEqual(len(logs), 2, logs)
        self.assertTrue(any("%7 sid=" + sid2[:8] in ln and "skip:status-busy" in ln
                            for ln in logs), logs)


class NotCandidates(_Job):
    def test_a_dead_pid(self):
        self.child.kill()
        self.child.wait()
        self.assertEqual(self.run_job(), [])

    def test_a_recycled_pid(self):
        self.record(procStart=str(int(_start(self.child.pid)) + 1))
        self.assertEqual(self.run_job(), [])

    def test_not_interactive(self):
        self.record(kind="sdk")
        self.assertEqual(self.run_job(), [])

    def test_no_pane(self):
        self.record(tmux=None)
        self.assertEqual(self.run_job(), [])

    def test_a_symlinked_transcript(self):
        real = os.path.join(self.root, "real.jsonl")
        os.rename(self.tpath, real)
        os.symlink(real, self.tpath)
        self.assertEqual(self.run_job(), [])

    def test_a_pane_the_sweep_did_not_see(self):
        self.assertEqual(self.decision(panes=[("%9", self.cwd)]), "skip:pane-unseen")


class Gates(_Job):
    def test_latched_for_24_hours(self):
        self.state[job.STATE_KEY] = {self.sid: {"ts": self.now - 3600}}
        self.assertEqual(self.decision(), "skip:latched")
        self.state[job.STATE_KEY] = {self.sid: {"ts": self.now - job.LATCH_S - 1}}
        self.assertTrue(self.decision().startswith("restart"))

    def test_a_failed_backup(self):
        open(self.tpath + ".shrink-20261221T000000Z.failed.gz", "wb").close()
        self.assertEqual(self.decision(), "skip:failed-backup")

    def test_owner_stop(self):
        with mock.patch("watchdog.owner_stop.pane_latch", return_value={"stop": 1}):
            self.assertEqual(self.decision(), "skip:owner-stop")
        self.assertEqual(self.tmux.respawns(), [])

    def test_status_not_idle(self):
        for status in ("busy", "shell"):
            self.record(status=status)
            self.assertEqual(self.decision(), "skip:status-" + status)
        self.record(status=None)
        self.assertEqual(self.decision(), "skip:status-none")

    def test_no_heartbeat(self):
        os.unlink(os.path.join(self.status, self.sid + ".json"))
        self.assertEqual(self.decision(), "skip:no-bg-signal")

    def test_a_heartbeat_without_the_fields(self):
        self.heartbeat(bg_tasks=None)
        self.assertEqual(self.decision(), "skip:no-bg-signal")
        self.heartbeat(crons=None)
        self.assertEqual(self.decision(), "skip:no-bg-signal")

    def test_a_corrupt_heartbeat(self):
        with open(os.path.join(self.status, self.sid + ".json"), "w") as fh:
            fh.write("{")
        with mock.patch("sys.stderr"):
            self.assertEqual(self.decision(), "skip:no-bg-signal")

    def test_a_heartbeat_older_than_the_idle_flip(self):
        self.heartbeat(age=3600 + job.HB_SLACK_S + 60)
        self.assertEqual(self.decision(), "skip:no-bg-signal")

    def test_a_subagent_heartbeat_is_no_signal(self):
        self.heartbeat(kind="subagent")
        self.assertEqual(self.decision(), "skip:no-bg-signal")

    def test_a_running_background_task(self):
        self.heartbeat(bg_tasks=[{"type": "shell", "status": "running"}])
        self.assertEqual(self.decision(), "skip:bg-tasks")

    def test_an_unknown_task_status_counts_as_running(self):
        self.heartbeat(bg_tasks=[{"type": "subagent", "status": "?"}])
        self.assertEqual(self.decision(), "skip:bg-tasks")

    def test_a_finished_task_does_not_hold(self):
        self.heartbeat(bg_tasks=[{"type": "subagent", "status": "completed"}])
        self.assertTrue(self.decision().startswith("restart"))

    def test_a_pending_loop_wakeup(self):
        self.heartbeat(crons=1)
        self.assertEqual(self.decision(), "skip:crons")


def _goal(met):
    return json.dumps({"type": "attachment", "isSidechain": False, "sessionId": "x",
                       "uuid": "g-%s" % met, "timestamp": "2026-12-21T03:00:00Z",
                       "attachment": {"type": "goal_status", "met": met, "condition": "x"}},
                      separators=(",", ":"))


class Goal(_Job):
    def test_an_active_goal_in_the_transcript(self):
        self.append(_goal(False))
        self.assertEqual(self.decision(), "skip:goal-active")

    def test_an_ended_goal(self):
        self.append(_goal(False), _goal(True))
        self.assertTrue(self.decision().startswith("restart"))

    def test_the_persisted_record_is_read_first(self):
        size = os.path.getsize(self.tpath)
        self.state["goal_mark"] = {self.sid: {"off": size, "mark": {"state": "set"},
                                              "tmtime": 0, "pv": wgoal._GOAL_MARK_PARSER_VERSION}}
        self.assertEqual(self.decision(), "skip:goal-active")

    def test_bytes_after_the_persisted_offset_are_read(self):
        size = os.path.getsize(self.tpath)
        self.state["goal_mark"] = {self.sid: {"off": size, "mark": None, "tmtime": 0,
                                              "pv": wgoal._GOAL_MARK_PARSER_VERSION}}
        self.append(_goal(False))
        self.assertEqual(self.decision(), "skip:goal-active")

    def test_a_record_of_an_older_parser_is_reseeded(self):
        self.state["goal_mark"] = {self.sid: {"off": 0, "mark": {"state": "set"},
                                              "tmtime": 0, "pv": -1}}
        self.assertTrue(self.decision().startswith("restart"))

    def test_a_marker_past_the_seed_cap_is_unknown(self):
        with mock.patch.object(goal_scan, "GOAL_MARK_TAIL_BYTES", 256), \
                mock.patch.object(goal_scan, "GOAL_MARK_SEED_CAP_BYTES", 512):
            self.assertEqual(self.decision(), "skip:goal-unknown")


class RecentInput(_Job):
    def test_a_fresh_transcript(self):
        os.utime(self.tpath, (self.now - 60, self.now - 60))
        self.assertEqual(self.decision(), "skip:recent-input")

    def test_a_fresh_idle_flip(self):
        self.record(statusUpdatedAt=int((self.now - 60) * 1000))
        self.heartbeat(age=60)
        self.assertEqual(self.decision(), "skip:recent-input")

    def test_a_fresh_tmux_key(self):
        self.tmux.activity = int(self.now) - 60
        self.assertEqual(self.decision(), "skip:recent-input")

    def test_an_unreadable_tmux_activity(self):
        self.tmux.activity = None
        self.assertEqual(self.decision(), "skip:recent-input")

    def test_the_presence_marker(self):
        marker = "/tmp/claude-user-active-%s" % self.sid
        open(marker, "w").close()
        self.addCleanup(os.unlink, marker)
        self.assertEqual(self.decision(), "skip:recent-input")


class Pane(_Job):
    def test_thrash_held(self):
        self.append(json.dumps({"type": "assistant", "isApiErrorMessage": True,
                                "apiError": "autocompact_thrashing", "uuid": "t1",
                                "message": {"role": "assistant", "content": [
                                    {"type": "text", "text": "Autocompact is thrashing"}]}}))
        self.assertEqual(self.decision(), "skip:thrash-held")

    def test_copy_mode(self):
        self.tmux.in_mode = "1"
        self.assertEqual(self.decision(), "skip:in-mode")

    def test_an_unreadable_mode_counts_as_copy_mode(self):
        self.tmux.in_mode = ""
        self.assertEqual(self.decision(), "skip:in-mode")

    def test_a_typed_draft(self):
        self.tmux.capture = box("half a thought")
        self.assertEqual(self.decision(), "skip:draft")

    def test_waiting_on_a_background_agent(self):
        self.tmux.capture = box(above="✻ Waiting for 1 background agent to finish\n\n")
        self.assertEqual(self.decision(), "skip:busy-waiting")

    def test_an_agent_strip_row(self):
        self.tmux.capture = box() + "  ◯ autopilot-worker  run\n"
        self.assertEqual(self.decision(), "skip:busy-waiting")

    def test_the_implementer_window(self):
        self.child = self.spawn({"PATH": os.environ.get("PATH", "/usr/bin:/bin"),
                                 "ANTHROPIC_BASE_URL": "http://127.0.0.1:9/x"})
        for f in os.listdir(self.sessions):
            os.unlink(os.path.join(self.sessions, f))
        self.record()
        self.assertEqual(self.decision(), "skip:foreign-launcher")

    def test_an_unreadable_environ(self):
        fake = os.path.join(self.root, "proc")
        os.makedirs(os.path.join(fake, str(self.child.pid)))
        with open("/proc/%d/stat" % self.child.pid) as src, \
                open(os.path.join(fake, str(self.child.pid), "stat"), "w") as dst:
            dst.write(src.read())
        self.assertEqual(self.decision(proc_dir=fake), "skip:foreign-launcher")

    def test_a_record_cwd_that_is_not_the_transcripts(self):
        other = os.path.join(self.root, "elsewhere")
        os.makedirs(other)
        self.record(cwd=other)
        self.assertEqual(self.decision(), "skip:cwd-unresolved")

    def test_a_vanished_cwd(self):
        os.rmdir(self.cwd)
        self.assertEqual(self.decision(), "skip:cwd-unresolved")

    def test_no_launcher(self):
        os.unlink(self.launcher)
        self.assertEqual(self.decision(), "skip:no-launcher")


class Switches(_Job):
    def test_the_env_kill_switch(self):
        for value in ("0", "off", "false", "no", "OFF"):
            with mock.patch.dict(os.environ, {job.ENV: value}):
                self.assertEqual(self.decision(), "would restart -- disabled")
        self.assertEqual(self.tmux.respawns(), [])
        self.assertNotIn(self.sid, self.state.get(job.STATE_KEY, {}))

    def test_the_flag_file(self):
        open(os.path.join(self.home, ".claude", "watchdog-disable-auto-shrink"), "w").close()
        self.assertEqual(self.decision(), "would restart -- disabled")
        self.assertEqual(self.tmux.respawns(), [])

    def test_on_by_default_and_on_values(self):
        with mock.patch.dict(os.environ, {job.ENV: "1"}):
            self.assertTrue(self.decision().startswith("restart"))

    def test_dry_run(self):
        self.assertEqual(self.decision(dry_run=True), "would restart -- dry-run")
        self.assertEqual(self.tmux.respawns(), [])
        self.assertNotIn(self.sid, self.state.get(job.STATE_KEY, {}))

    def test_refused_under_test_without_an_injected_runner(self):
        self.assertEqual(self.run_job(run=None), ["auto-shrink -> refused: under test"])
        self.assertEqual(self.tmux.calls, [])

    def test_refused_under_test_without_an_injected_home(self):
        self.assertEqual(self.run_job(home=None), ["auto-shrink -> refused: under test"])
        self.assertEqual(self.tmux.calls, [])


class Outcome(_Job):
    def write(self, **kw):
        d = os.path.join(self.home, ".claude", "auto-shrink")
        os.makedirs(d, exist_ok=True)
        out = {"sid": self.sid, "ts": self.now - 10}
        out.update(kw)
        with open(os.path.join(d, self.sid + ".json"), "w") as fh:
            json.dump(out, fh)

    def outcome_lines(self, **kw):
        return [ln for ln in self.run_job(**kw) if "-> result:" in ln]

    def test_shrunk_is_journalled_once(self):
        self.state[job.STATE_KEY] = {self.sid: {"ts": self.now - 60}}
        self.write(result="shrunk", before=300 * MIB, after=5 * MIB)
        self.assertEqual(self.outcome_lines(),
                         ["auto-shrink sid=%s -> result:shrunk 300.0MiB->5.0MiB" % self.sid[:8]])
        self.assertEqual(self.outcome_lines(), [])

    def test_refused_and_restored_carry_the_reason(self):
        self.write(result="refused", why="no new compact boundary")
        self.assertEqual(self.outcome_lines(),
                         ["auto-shrink sid=%s -> result:refused no new compact boundary"
                          % self.sid[:8]])
        self.write(result="restored", why="probe failed", ts=self.now - 5)
        self.assertEqual(self.outcome_lines(),
                         ["auto-shrink sid=%s -> result:restored probe failed" % self.sid[:8]])

    def test_an_old_outcome_is_not_journalled(self):
        self.write(result="shrunk", before=1, after=0, ts=self.now - job.PRUNE_S - 1)
        self.assertEqual(self.outcome_lines(), [])

    def test_a_dry_run_records_nothing(self):
        self.write(result="refused", why="x")
        self.assertEqual(len(self.outcome_lines(dry_run=True)), 1)
        self.assertEqual(len(self.outcome_lines(dry_run=True)), 1)

    def test_old_latches_are_pruned(self):
        self.state[job.STATE_KEY] = {"gone": {"ts": self.now - job.PRUNE_S - 1}}
        self.run_job()
        self.assertNotIn("gone", self.state[job.STATE_KEY])


if __name__ == "__main__":
    unittest.main()
