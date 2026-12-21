"""#1434 — the restart wrapper Job 57 runs inside the respawned pane.

`cli_session_restart.py` waits for the old Claude Code process (pid + start time,
so a recycled pid is never waited on or signalled; TERM at 30 s, KILL at 60 s),
runs `cli_session_shrink.shrink(min_idle_min=0)` in-process with all its guards,
writes the outcome to `~/.claude/auto-shrink/<sid>.json` (0600), then execs
`~/.claude/airuleset-claude-launch.sh new --resume <sid>` in EVERY outcome, so
the session always comes back on its own id. Real child processes and a real
fake `claude` (the #1395 fixture), a temp HOME.
"""
import json
import os
import signal
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import cli_session_restart as rs                          # noqa: E402
import test_session_shrink_1395 as base                    # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


def _start(pid):
    with open("/proc/%d/stat" % pid) as fh:
        return fh.read().rsplit(")", 1)[1].split()[19]


class ProcIdentity(unittest.TestCase):
    def test_reads_state_and_start_time_of_a_live_process(self):
        st, start = rs.proc_identity(os.getpid())
        self.assertIn(st, ("R", "S", "D"))
        self.assertEqual(start, _start(os.getpid()))

    def test_a_missing_pid_is_none(self):
        self.assertIsNone(rs.proc_identity(2 ** 22 + 7))
        self.assertIsNone(rs.proc_identity("x"))

    def test_a_comm_with_parens_and_spaces_parses(self):
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, "42"))
            with open(os.path.join(d, "42", "stat"), "w") as fh:
                fh.write("42 (a ) b) S 1 " + " ".join(str(i) for i in range(2, 30)) + "\n")
            self.assertEqual(rs.proc_identity(42, proc_dir=d), ("S", "19"))


class WaitOldExit(unittest.TestCase):
    def spawn(self, code):
        ready = tempfile.mktemp(prefix="rs1434-")
        self.addCleanup(lambda: os.path.exists(ready) and os.unlink(ready))
        p = subprocess.Popen([sys.executable, "-c", code, ready])
        self.addCleanup(self._reap, p)
        deadline = time.monotonic() + 10
        while not os.path.exists(ready):
            self.assertLess(time.monotonic(), deadline, "child never got ready")
            time.sleep(0.02)
        return p

    @staticmethod
    def _reap(p):
        if p.poll() is None:
            p.kill()
        p.wait()

    def test_a_process_that_exits_by_itself_gets_no_signal(self):
        p = self.spawn("import sys,time; open(sys.argv[1],'w'); time.sleep(0.3)")
        why = rs.wait_old_exit(p.pid, _start(p.pid), term_after=20, kill_after=40)
        self.assertEqual(why, "")
        self.assertEqual(p.wait(), 0)

    def test_term_after_the_first_deadline(self):
        p = self.spawn("import sys,time; open(sys.argv[1],'w'); time.sleep(60)")
        why = rs.wait_old_exit(p.pid, _start(p.pid), term_after=0.3, kill_after=20)
        self.assertEqual(why, "")
        self.assertEqual(p.wait(), -signal.SIGTERM)

    def test_kill_when_term_is_ignored(self):
        p = self.spawn("import signal,sys,time; signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
                       "open(sys.argv[1],'w'); time.sleep(60)")
        why = rs.wait_old_exit(p.pid, _start(p.pid), term_after=0.2, kill_after=0.6)
        self.assertEqual(why, "")
        self.assertEqual(p.wait(), -signal.SIGKILL)

    def test_a_recycled_pid_is_never_signalled(self):
        p = self.spawn("import sys,time; open(sys.argv[1],'w'); time.sleep(60)")
        why = rs.wait_old_exit(p.pid, str(int(_start(p.pid)) + 1), term_after=0, kill_after=0)
        self.assertEqual(why, "")
        time.sleep(0.2)
        self.assertIsNone(p.poll(), "a process with another start time was signalled")


class Shrink(base._Box):
    def outcome(self, p, mode="gc", extra=()):
        env = {"FAKE_LOG": self.log, "FAKE_TRANSCRIPT": p, "FAKE_MODE": mode}
        with mock.patch.dict(os.environ, env):
            return rs.run_shrink(p, self.home, self.bin, min_bytes=0)

    def test_shrunk(self):
        p = self.write(base._session(self.cwd))
        out = self.outcome(p)
        self.assertEqual(out["result"], "shrunk")
        self.assertLess(out["after"], out["before"])

    def test_a_fresh_file_is_shrunk_because_the_killed_process_wrote_last(self):
        p = self.write(base._session(self.cwd))
        os.utime(p)                       # the exit rows of the killed process
        self.assertEqual(self.outcome(p)["result"], "shrunk")

    def test_refused(self):
        p = self.write(base._session(self.cwd))
        out = self.outcome(p, mode="fail")      # the native run fails: nothing restored
        self.assertEqual(out["result"], "refused")
        self.assertIn("/compact failed", out["why"])

    def test_restored(self):
        p = self.write(base._session(self.cwd))
        before = open(p, "rb").read()
        out = self.outcome(p, mode="noload")
        self.assertEqual(out["result"], "restored")
        self.assertEqual(open(p, "rb").read(), before)

    def test_untouched_under_the_floor(self):
        p = self.write(base._session(self.cwd))
        env = {"FAKE_LOG": self.log, "FAKE_TRANSCRIPT": p}
        with mock.patch.dict(os.environ, env):
            out = rs.run_shrink(p, self.home, self.bin)
        self.assertEqual(out["result"], "untouched")

    def test_an_unexpected_error_is_an_outcome_not_a_crash(self):
        def boom(*a, **k):
            raise ValueError("bad")
        out = rs.run_shrink("/x", self.home, self.bin, shrink_fn=boom)
        self.assertEqual(out["result"], "error")
        self.assertIn("bad", out["why"])

    def test_never_drops_a_goal(self):
        seen = {}

        def spy(path, **kw):
            seen.update(kw)
            return {"action": "skip", "reason": "x"}
        rs.run_shrink("/x", self.home, self.bin, shrink_fn=spy)
        self.assertFalse(seen.get("drop_goal", False))
        self.assertEqual(seen["min_idle_min"], 0)


class Outcome(unittest.TestCase):
    def test_written_0600_in_a_0700_dir(self):
        with tempfile.TemporaryDirectory() as home:
            path = rs.write_outcome(home, base.SID, {"result": "shrunk", "before": 2, "after": 1})
            self.assertEqual(path, os.path.join(home, ".claude", "auto-shrink", base.SID + ".json"))
            self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(os.stat(os.path.dirname(path)).st_mode), 0o700)
            with open(path) as fh:
                self.assertEqual(json.load(fh)["result"], "shrunk")

    def test_claude_bin_prefers_the_local_install(self):
        with tempfile.TemporaryDirectory() as home:
            self.assertEqual(rs.claude_bin(home), "claude")
            b = os.path.join(home, ".local", "bin", "claude")
            os.makedirs(os.path.dirname(b))
            with open(b, "w") as fh:
                fh.write("#!/bin/sh\n")
            os.chmod(b, 0o755)
            self.assertEqual(rs.claude_bin(home), b)

    def test_launch_argv_resumes_the_session_id_through_new_mode(self):
        self.assertEqual(rs.launch_argv("/h", base.SID),
                         ["/h/.claude/airuleset-claude-launch.sh", "new", "--resume", base.SID])


class Main(base._Box):
    """The wrapper end to end: every outcome execs the launcher."""

    def setUp(self):
        super().setUp()
        self.p = self.write(base._session(self.cwd))
        self.execs = []

    def main(self, mode="gc", pid=None, start="1"):
        env = {"FAKE_LOG": self.log, "FAKE_TRANSCRIPT": self.p, "FAKE_MODE": mode}
        argv = ["--sid", base.SID, "--pid", str(pid or os.getpid()), "--proc-start", start,
                "--transcript", self.p]
        with mock.patch.dict(os.environ, env), \
                mock.patch.object(rs, "claude_bin", return_value=self.bin), \
                mock.patch.object(rs, "MIN_BYTES", 0):
            rc = rs.main(argv, exec_fn=lambda f, a: self.execs.append((f, a)), home=self.home)
        with open(rs.outcome_path(self.home, base.SID)) as fh:
            return rc, json.load(fh)

    def test_shrunk_then_exec(self):
        rc, out = self.main()
        self.assertEqual(out["result"], "shrunk")
        self.assertEqual(out["sid"], base.SID)
        self.assertEqual(self.execs, [(rs.launch_argv(self.home, base.SID)[0],
                                       rs.launch_argv(self.home, base.SID))])

    def test_restored_then_exec(self):
        _rc, out = self.main(mode="noload")
        self.assertEqual(out["result"], "restored")
        self.assertEqual(len(self.execs), 1)

    def test_refused_then_exec(self):
        _rc, out = self.main(mode="fail")
        self.assertEqual(out["result"], "refused")
        self.assertEqual(len(self.execs), 1)

    def test_old_process_is_waited_for_first(self):
        child = subprocess.Popen(["sleep", "60"])
        self.addCleanup(lambda: (child.poll() is None and child.kill(), child.wait()))
        with mock.patch.object(rs, "TERM_AFTER_S", 0.2), mock.patch.object(rs, "KILL_AFTER_S", 5):
            _rc, out = self.main(pid=child.pid, start=_start(child.pid))
        self.assertEqual(child.wait(), -signal.SIGTERM)
        self.assertEqual(out["result"], "shrunk")

    def test_a_real_exec_of_the_launcher(self):
        launcher = Path(self.home, ".claude", "airuleset-claude-launch.sh")
        seen = os.path.join(self.root, "argv.json")
        launcher.write_text("#!/bin/sh\nprintf '%%s\\n' \"$@\" > %s\n" % seen)
        launcher.chmod(0o755)
        env = dict(os.environ, HOME=self.home)
        r = subprocess.run([sys.executable, str(ROOT / "cli_session_restart.py"),
                            "--sid", base.SID, "--pid", str(os.getpid()), "--proc-start", "1",
                            "--transcript", self.p], env=env, capture_output=True, text=True,
                           timeout=120)
        self.assertEqual(r.returncode, 0, r.stderr)
        with open(seen) as fh:
            self.assertEqual(fh.read().split(), ["new", "--resume", base.SID])
        with open(rs.outcome_path(self.home, base.SID)) as fh:
            self.assertEqual(json.load(fh)["result"], "untouched")   # under 100 MiB


if __name__ == "__main__":
    unittest.main()
