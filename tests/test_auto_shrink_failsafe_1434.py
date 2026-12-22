"""#1434 — what the last read-through of the automatic shrink found: inputs that
read as "go ahead" although they said nothing, and failures after the respawn
that would have left a rewritten transcript or a pane without its session.

The fixtures are those of `test_auto_shrink_1434.py` (a temp home, a real child
process as the session, a fake tmux) and of the #1395 fake `claude`.
"""
import json
import os
import shlex
import shutil
import subprocess
import sys
import time
import unittest
import uuid
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import cli_claude_scripts                                  # noqa: E402
import cli_session_restart as rs                           # noqa: E402
import cli_session_shrink as ss                            # noqa: E402
import test_auto_shrink_1434 as jobs                       # noqa: E402
import test_session_shrink_1395 as base                    # noqa: E402
import watchdog                                            # noqa: E402
from watchdog import auto_shrink as job                    # noqa: E402
from watchdog import goal as wgoal                         # noqa: E402
from watchdog import goal_scan                             # noqa: E402

HOUR = 3600


def small_goal_caps():
    return mock.patch.multiple(goal_scan, GOAL_MARK_TAIL_BYTES=256, GOAL_MARK_SEED_CAP_BYTES=512)


class ClockSkew(jobs._Job):
    """A time in the future says nothing about how long the session is idle."""

    def test_an_idle_flip_in_the_future(self):
        self.record(statusUpdatedAt=int((self.now + 5 * HOUR) * 1000))
        self.assertEqual(self.decision(), "skip:recent-input")

    def test_a_tmux_key_in_the_future(self):
        self.tmux.activity = int(self.now) + 5 * HOUR
        self.assertEqual(self.decision(), "skip:recent-input")

    def test_a_transcript_from_the_future(self):
        os.utime(self.tpath, (self.now + 5 * HOUR, self.now + 5 * HOUR))
        self.assertEqual(self.decision(), "skip:recent-input")


class GoalRecordWithoutAMark(jobs._Job):
    """`goal_dark_watch` stores `mark: None` also when its own scan gave up at
    the seed cap, so None alone does not mean "no goal"."""

    def mark(self, **kw):
        self.state["goal_mark"] = {self.sid: dict(
            {"off": os.path.getsize(self.tpath), "mark": None, "tmtime": 0,
             "pv": wgoal._GOAL_MARK_PARSER_VERSION}, **kw)}

    def test_a_goal_deeper_than_the_seed_cap_is_found(self):
        self.tpath = self.transcript([jobs._goal(False)] + base._session(self.cwd))
        self.mark()
        with small_goal_caps():
            self.assertEqual(self.decision(), "skip:goal-active")

    def test_a_transcript_read_to_its_start_without_a_goal_restarts(self):
        self.mark()
        with small_goal_caps():
            self.assertTrue(self.decision().startswith("restart"))

    def test_a_dry_run_does_not_read_the_whole_transcript(self):
        self.mark()
        with mock.patch.object(goal_scan, "seed_goal_marker", side_effect=AssertionError):
            self.assertTrue(self.decision(dry_run=True).startswith("would restart -- dry-run"))

    def test_an_offset_past_the_end_of_a_rewritten_file_is_reseeded(self):
        self.tpath = self.transcript(base._session(self.cwd) + [jobs._goal(False)])
        self.mark(off=os.path.getsize(self.tpath) + 10 ** 6, mark={"state": "cleared"})
        with small_goal_caps():
            self.assertNotIn("restart", self.decision())


class DoomedShrink(jobs._Job):
    """A restart whose shrink cannot succeed only costs the session its pane."""

    def test_a_session_stopped_on_an_api_error(self):
        self.append(json.dumps({"type": "assistant", "isApiErrorMessage": True, "uuid": "e1",
                                "message": {"role": "assistant", "content": [
                                    {"type": "text", "text": "You've hit your limit"}]}}))
        self.assertEqual(self.decision(), "skip:api-error")

    def test_a_disk_without_room_for_the_backup_and_a_restore(self):
        full = shutil._ntuple_diskusage(10 ** 9, 10 ** 9 - 100, 100)
        with mock.patch("shutil.disk_usage", return_value=full):
            self.assertEqual(self.decision(), "skip:no-space")

    def test_a_session_that_stays_big_is_not_restarted_every_day(self):
        d = os.path.join(self.home, ".claude", "auto-shrink")
        os.makedirs(d)
        size = os.path.getsize(self.tpath)
        with open(os.path.join(d, self.sid + ".json"), "w") as fh:
            json.dump({"ts": self.now - 30 * HOUR, "result": "shrunk", "size": size * 2,
                       "before": size * 2, "after": size - 1}, fh)
        self.state[job.STATE_KEY] = {self.sid: {"seen": self.now - 30 * HOUR}}
        self.assertEqual(self.decision(), "skip:held-shrunk")


class LastLook(jobs._Job):
    """The owner comes back while the gates are being read."""

    def on_capture(self, number, act):
        seen = []

        def hook():
            seen.append(1)
            if len(seen) == number:
                act()
        self.tmux.on_capture = hook

    def test_a_key_pressed_during_the_sweep(self):
        self.on_capture(1, lambda: setattr(self.tmux, "activity", int(self.now)))
        self.assertEqual(self.decision(), "skip:recent-input")
        self.assertEqual(self.tmux.respawns(), [])

    def test_a_draft_typed_during_the_sweep(self):
        self.on_capture(2, lambda: setattr(self.tmux, "capture", jobs.box("wait")))
        self.assertEqual(self.decision(), "skip:draft")
        self.assertEqual(self.tmux.respawns(), [])

    def test_a_skipped_restart_leaves_no_latch(self):
        self.tmux.on_capture = lambda: self.record(status="busy")
        self.assertEqual(self.decision(persist=lambda: True), "skip:changed")
        self.assertNotIn(self.sid, self.state[job.STATE_KEY])


class ShellJobs(jobs._Job):
    """A session started from a shell: the respawn ends that shell too."""

    def shell(self, before):
        """An interactive-like shell that runs `before`, then the session."""
        ready = os.path.join(self.root, "pid")
        code = "import os,sys,time; open(sys.argv[1],'w').write(str(os.getpid())); time.sleep(600)"
        p = subprocess.Popen(["bash", "-c", "set -m\n" + before + '\n"$@"\n:', "_", sys.executable,
                              "-c", code, ready] + jobs.MANAGED, start_new_session=True)
        self.addCleanup(lambda: (subprocess.run(["pkill", "-KILL", "-s", str(p.pid)]), p.wait()))
        deadline = time.monotonic() + 20
        while not (os.path.exists(ready) and os.path.getsize(ready)):
            self.assertLess(time.monotonic(), deadline, "the session did not start")
            time.sleep(0.05)
        with open(ready) as fh:
            self.child = mock.Mock(pid=int(fh.read()))
        for f in os.listdir(self.sessions):
            os.unlink(os.path.join(self.sessions, f))
        self.record()
        self.tmux.pane_pid = lambda pane: p.pid

    def test_a_shell_with_nothing_else_restarts(self):
        self.shell(":")
        self.assertTrue(self.decision().startswith("restart"))

    def test_a_background_job_of_the_shell(self):
        self.shell("sleep 600 &")
        self.assertEqual(self.decision(), "skip:pane-jobs")
        self.assertEqual(self.tmux.respawns(), [])


class HeartbeatScan(jobs._Job):
    def test_a_prompt_row_across_a_block_boundary_is_read(self):
        self.append(jobs._user(self.now - 3400), json.dumps({"type": "system", "x": "y" * 90}),
                    jobs._reply())
        for block in (7, 64, 151):
            with mock.patch.object(job, "USER_BLOCK", block):
                self.assertEqual(self.decision(), "skip:no-bg-signal", block)

    def test_no_prompt_row_within_the_cap(self):
        with mock.patch.object(job, "USER_BLOCK", 16), mock.patch.object(job, "USER_CAP", 32):
            self.assertEqual(self.decision(), "skip:no-bg-signal")


class LauncherLine(jobs._Job):
    def test_every_mode_of_the_installed_launcher_is_managed(self):
        script = os.path.join(self.root, "launch.sh")
        text = cli_claude_scripts.render_claude_launch_script()
        for path in (script, self.launcher):
            with open(path, "w") as fh:
                fh.write(text)
        bin_dir = os.path.join(self.home, ".local", "bin")
        os.makedirs(bin_dir)
        pinned = os.path.join(self.root, "devel", "pz-server")      # has its own main model
        os.makedirs(pinned)
        proc = os.path.join(self.root, "proc", "7")
        os.makedirs(proc)
        with open(os.path.join(bin_dir, "claude"), "w") as fh:
            fh.write("#!/bin/bash\nprintf '%%s\\0' claude \"$@\" > %s/cmdline\n" % proc)
        os.chmod(os.path.join(bin_dir, "claude"), 0o755)
        open(os.path.join(self.home, ".claude", "airuleset-peer-channel.on"), "w").close()
        env = {"HOME": self.home, "PATH": bin_dir + ":/usr/bin:/bin"}
        seen = set()
        for args in (["default"], ["new"], ["new", "--resume", self.sid], ["ultracode"]):
            for cwd in (self.cwd, pinned):
                subprocess.run(["bash", script] + args, env=env, cwd=cwd, check=True, timeout=30)
                flags = job._managed(7, os.path.join(self.root, "proc"))
                self.assertEqual(flags["--model"], job._launcher_model(self.home, cwd), args)
                seen.add(flags["--model"])
        self.assertEqual(len(seen), 2, seen)

    def test_an_owner_model_on_top_of_the_managed_one(self):
        self.child = self.spawn({"PATH": "/usr/bin:/bin"},
                                flags=jobs.MANAGED + ["--model", "claude-fable-5-2"])
        for f in os.listdir(self.sessions):
            os.unlink(os.path.join(self.sessions, f))
        self.record()
        self.assertEqual(self.decision(), "skip:unmanaged-launcher")


class Wiring(unittest.TestCase):
    def test_a_save_that_failed_quietly_is_journalled(self):
        self.assertEqual(job._save(lambda: watchdog.save_state("/proc/none/x.json", {})),
                         " (latch not saved)")

    def test_a_save_that_worked_says_nothing(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "s.json")
            self.assertEqual(job._save(lambda: watchdog.save_state(path, {"a": 1})), "")
            with open(path) as fh:
                self.assertEqual(json.load(fh), {"a": 1})

    def test_run_once_hands_the_job_a_save_of_its_state(self):
        import tempfile
        seen = {}

        def spy(now, state, panes, **kw):
            state["probe"] = 1
            kw["persist"]()
            with open(path) as fh:
                seen.update(json.load(fh))
            return []
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "s.json")
            with mock.patch.object(job, "run_job", spy), mock.patch.dict(os.environ, {"HOME": d}):
                watchdog.run_once(now=time.time(), run=lambda argv, timeout=8: "",
                                  send_fn=lambda *a, **k: None, projects_dir=Path(d),
                                  state_path=path, pending_prefix=os.path.join(d, "p-"),
                                  auto_shrink_enabled=True)
        self.assertEqual(seen.get("probe"), 1)

    def test_a_session_that_was_not_resumed_is_journalled(self):
        self.assertEqual(job._describe({"result": "shrunk", "before": 2 * job.MIB,
                                        "after": job.MIB, "resume": "it runs"}),
                         "shrunk 2.0MiB->1.0MiB; NOT resumed: it runs")


class NativeRunFails(base._Box):
    """The compactor can exit non-zero after it touched the file."""

    def failing(self, code):
        with open(self.bin) as fh:
            text = fh.read()
        with open(self.bin, "w") as fh:
            fh.write(text.replace('if mode == "fail":\n', 'if mode == "fail":\n' + code, 1))

    def outcome(self, p):
        with mock.patch.dict(os.environ, {"FAKE_LOG": self.log, "FAKE_TRANSCRIPT": p,
                                          "FAKE_MODE": "fail"}):
            return rs.run_shrink(p, self.home, self.bin, min_bytes=0)

    def test_a_rewrite_before_the_failure_is_undone(self):
        self.failing("    open(path, 'w').write('{}\\n')\n")
        p = self.write(base._session(self.cwd))
        with open(p, "rb") as fh:
            before = fh.read()
        out = self.outcome(p)
        self.assertEqual(out["result"], "restored")
        self.assertIn("exit 3", out["why"])
        with open(p, "rb") as fh:
            self.assertEqual(fh.read(), before)

    def test_a_file_in_live_use_is_not_overwritten(self):
        self.failing("    open(path, 'a').write('{\"type\":\"user\",\"uuid\":\"new\"}\\n')\n")
        p = self.write(base._session(self.cwd))
        real, calls = ss.live_reason, []

        def live(*a, **kw):
            calls.append(1)
            return "running claude pid 7 has this session id" if len(calls) > 2 else real(*a, **kw)
        with mock.patch.object(ss, "live_reason", live), self.assertRaises(ss.Refused) as cm:
            self.shrink(p, mode="fail")
        self.assertIn("not restored", str(cm.exception))
        with open(p) as fh:
            self.assertIn('"uuid":"new"', fh.read())

    def test_a_check_that_crashes_restores_the_original(self):
        p = self.write(base._session(self.cwd))
        with open(p, "rb") as fh:
            before = fh.read()
        with mock.patch.object(ss, "unloadable", side_effect=OSError("I/O error")), \
                self.assertRaises(ss.Refused) as cm:
            self.shrink(p)
        self.assertIn("the original is restored", str(cm.exception))
        with open(p, "rb") as fh:
            self.assertEqual(fh.read(), before)

    def test_a_failed_restore_names_the_clean_copy_and_keeps_it(self):
        p = self.write(base._session(self.cwd))
        with mock.patch.object(ss, "_restore", side_effect=OSError("disk full")), \
                self.assertRaises(ss.Refused) as cm:
            self.shrink(p, mode="noload")
        (kept,) = self.backups()
        self.assertTrue(kept.endswith(".failed.gz"), kept)
        self.assertIn("could NOT be restored (disk full)", str(cm.exception))
        self.assertIn(kept, str(cm.exception))

    def test_the_compactor_does_not_share_the_panes_terminal_session(self):
        out = os.path.join(self.root, "sid.txt")
        self.failing("    open(%r, 'w').write('%%d %%d' %% (os.getsid(0), os.getpid()))\n" % out)
        self.outcome(self.write(base._session(self.cwd)))
        with open(out) as fh:
            sid, pid = fh.read().split()
        self.assertEqual(sid, pid)        # a Ctrl-C in the pane cannot reach it


class WrapperGoal(base._Box):
    """The restarted session has often no goal record near its end; the wrapper
    reads the whole file instead of refusing after the session was ended."""

    def shrink_in_wrapper(self, lines):
        p = self.write(lines)
        with mock.patch.dict(os.environ, {"FAKE_LOG": self.log, "FAKE_TRANSCRIPT": p,
                                          "FAKE_MODE": "gc"}), small_goal_caps():
            return rs.run_shrink(p, self.home, self.bin, min_bytes=0)

    def test_no_goal_anywhere_is_shrunk(self):
        out = self.shrink_in_wrapper(base._session(self.cwd, pad=200))
        self.assertEqual(out["result"], "shrunk", out)

    def test_an_active_goal_at_the_start_is_refused(self):
        out = self.shrink_in_wrapper([jobs._goal(False)] + base._session(self.cwd, pad=200))
        self.assertEqual(out["result"], "refused", out)
        self.assertIn("ACTIVE", out["why"])


class Resume(base._Box):
    """Another Claude Code on the session blocks the resume; a process that only
    reads the transcript does not."""

    def setUp(self):
        super().setUp()
        self.p = self.write(base._session(self.cwd))

    def holder(self, name, seconds=60):
        child = subprocess.Popen(
            ["bash", "-c", "exec 9<\"$1\"; echo ok; exec -a \"$2\" sleep \"$3\"", "_", self.p,
             name, str(seconds)], stdout=subprocess.PIPE)
        self.addCleanup(lambda: (child.poll() is None and child.kill(), child.wait(),
                                 child.stdout.close()))
        self.assertEqual(child.stdout.readline(), b"ok\n")
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            with open("/proc/%d/cmdline" % child.pid, "rb") as fh:
                if fh.read().startswith(name.encode() + b"\0"):
                    return child
            time.sleep(0.02)
        self.fail("the holder did not start")

    def test_a_reader_does_not_block(self):
        self.holder("less")
        self.assertEqual(rs.resume_blocker(self.p, self.home), "")

    def test_a_claude_holding_the_file_blocks(self):
        child = self.holder("claude")
        self.assertEqual(rs.resume_blocker(self.p, self.home),
                         "claude pid %d holds the file open" % child.pid)

    def test_a_passing_reader_does_not_refuse_the_shrink(self):
        self.holder("grep", seconds=1)
        with mock.patch.dict(os.environ, {"FAKE_LOG": self.log, "FAKE_TRANSCRIPT": self.p}):
            out = rs.run_shrink(self.p, self.home, self.bin, min_bytes=0)
        self.assertEqual(out["result"], "shrunk", out)

    def test_a_check_that_fails_leaves_the_session_records(self):
        # the old process is gone by then: a dead pane is the worse outcome
        with mock.patch.object(ss, "live_reason", side_effect=ValueError("x")):
            self.assertEqual(rs.resume_blocker(self.p, self.home), "")
            with open(os.path.join(self.home, ".claude", "sessions", "7.json"), "w") as fh:
                json.dump({"pid": os.getpid(), "sessionId": base.SID}, fh)
            self.assertIn("running claude pid %d" % os.getpid(),
                          rs.resume_blocker(self.p, self.home))


class ClosedPane(base._Box):
    """SIGHUP is ignored, so the wrapper outlives a pane the owner closed and
    writes to a terminal that is gone."""

    class Gone:
        def write(self, _text):
            raise OSError(5, "Input/output error")

        flush = write

    def test_a_note_of_the_tool_does_not_stop_the_shrink(self):
        p = self.write(base._session(self.cwd))
        with open(p + ".compact.tmp.old1", "w") as fh:
            fh.write("x")                    # makes the tool print between rewrite and check
        with mock.patch.dict(os.environ, {"FAKE_LOG": self.log, "FAKE_TRANSCRIPT": p}), \
                mock.patch.object(sys, "stdout", self.Gone()), \
                mock.patch.object(sys, "stderr", self.Gone()):
            out = rs.run_shrink(p, self.home, self.bin, min_bytes=0)
        self.assertEqual(out["result"], "shrunk", out)


class RealTmuxRestart(jobs._Job):
    """The job, the respawn and the wrapper together on a private `tmux -L`
    server: Ctrl-C and typed text during the shrink change nothing, and the
    session is resumed on its own id. Box-bound (`.github/box-bound-tests.txt`)."""

    def setUp(self):
        super().setUp()
        self.assertIsNotNone(shutil.which("tmux"), "tmux binary required (box-bound test)")
        self.sock = "f1434-%s" % uuid.uuid4().hex[:12]
        self.addCleanup(self.unlink_socket)
        self.addCleanup(self.real, "kill-server")
        pad = json.dumps({"type": "api-request", "x": "a" * job.MIB}, separators=(",", ":"))
        self.transcript([pad] * 101 + base._session(self.cwd), pad=0)    # over the real floor
        self.log, self.resumed = os.path.join(self.root, "f.json"), os.path.join(self.root, "r")
        bin_dir = os.path.join(self.home, ".local", "bin")
        os.makedirs(bin_dir)
        with open(os.path.join(bin_dir, "claude"), "w") as fh:
            fh.write(base.FAKE.replace("path = os.environ", "import time; time.sleep(3)\n"
                                       "path = os.environ", 1))
        os.chmod(os.path.join(bin_dir, "claude"), 0o755)
        with open(self.launcher, "w") as fh:
            fh.write("#!/bin/bash\n_model='claude-opus-5-5[1m]'\ntimeout 2 cat > %s.typed\nprintf '%%s\\n' \"$PWD\" \"$@\" > "
                     "%s.tmp; mv %s.tmp %s\n" % ((self.resumed,) * 4))
        env = {k: v for k, v in os.environ.items() if k not in ("TMUX", "TMUX_PANE")}
        self.env = dict(env, HOME=self.home, FAKE_LOG=self.log, FAKE_TRANSCRIPT=self.tpath)
        r = self.real("new-session", "-d", "-s", "t", "-x", "120", "-y", "30", "exec " + " ".join(
            map(shlex.quote, [sys.executable, "-c", "import time; time.sleep(600)"] + jobs.MANAGED)))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.pane = self.real("display-message", "-p", "-t", "t", "#{pane_id}").stdout.strip()
        pid = int(self.real("display-message", "-p", "-t", "t", "#{pane_pid}").stdout)
        self.until(lambda: job._managed(pid, "/proc"))
        for f in os.listdir(self.sessions):
            os.unlink(os.path.join(self.sessions, f))
        self.child = mock.Mock(pid=pid)
        self.record()
        self.state["goal_mark"] = {self.sid: {     # what goal_dark_watch keeps
            "off": os.path.getsize(self.tpath), "mark": None, "tmtime": 0,
            "pv": wgoal._GOAL_MARK_PARSER_VERSION}}

    def unlink_socket(self):
        sock = Path(os.environ.get("TMUX_TMPDIR", "/tmp"), "tmux-%d" % os.getuid(), self.sock)
        if sock.is_socket():
            sock.unlink()

    def real(self, *args):
        return subprocess.run(["tmux", "-L", self.sock, "-f", "/dev/null", *args],
                              capture_output=True, text=True, timeout=10, env=self.env)

    def run_tmux(self, argv, timeout=8):
        if argv[-1] == "#{session_activity}":
            return "%d\n" % (self.now - 7200)         # this session has just been made
        if argv[1] == "capture-pane":
            return jobs.box()                         # no Claude Code draws the prompt here
        r = self.real(*argv[1:])
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout

    def until(self, pred, seconds=60):
        deadline = time.monotonic() + seconds
        while not pred():
            self.assertLess(time.monotonic(), deadline, self.real(
                "capture-pane", "-p", "-t", "t").stdout)
            time.sleep(0.1)

    def test_the_session_comes_back_shrunk_on_its_own_id(self):
        d = self.decision(run=self.run_tmux, min_bytes=None)
        self.assertTrue(d.startswith("restart (cwd"), d)
        self.until(lambda: os.path.exists(self.log))   # the compactor runs
        self.real("send-keys", "-t", self.pane, "C-c")
        self.real("send-keys", "-t", self.pane, "typed too early", "Enter")
        self.until(lambda: os.path.exists(self.resumed))
        with open(self.resumed) as fh:
            self.assertEqual(fh.read().splitlines(), [os.path.realpath(self.cwd), "new",
                                                      "--resume", self.sid])
        with open(self.resumed + ".typed") as fh:
            self.assertEqual(fh.read(), "")
        with open(rs.outcome_path(self.home, self.sid)) as fh:
            out = json.load(fh)
        self.assertEqual((out["result"], out["resume"]), ("shrunk", ""), out)
        self.assertLess(os.path.getsize(self.tpath), job.MIB)
        self.until(lambda: self.real("display-message", "-p", "-t", "t",
                                     "#{pane_current_command}").stdout.strip() == "bash")


if __name__ == "__main__":
    unittest.main()
