"""#1434 — the independent review of the automatic shrink (22.12.): a wrapper
that dies half-way, the same session open twice, turns written elsewhere, a
stashed prompt, a restart without an outcome, the session's own model and
environment, the concurrency limits, and the report-only mode.

The fixtures are those of `test_auto_shrink_1434.py` and the #1395 fake `claude`.
"""
import gzip
import json
import os
import shlex
import shutil
import signal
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

import cli_session_restart as rs                           # noqa: E402
import cli_session_shrink as ss                            # noqa: E402
import test_auto_shrink_1434 as jobs                       # noqa: E402
import test_auto_shrink_failsafe_1434 as failsafe          # noqa: E402
import test_session_shrink_1395 as base                    # noqa: E402
from watchdog import auto_shrink as job                    # noqa: E402


class _Wrapper(base._Box):
    """The wrapper in-process with a launcher that is only recorded."""

    def setUp(self):
        super().setUp()
        self.p = self.write(base._session(self.cwd))
        with open(self.p, "rb") as fh:
            self.original = fh.read()
        self.execs = []

    def outcome(self):
        with open(rs.outcome_path(self.home, base.SID)) as fh:
            return json.load(fh)

    def main(self, *extra, mode="gc", **patches):
        argv = ["--sid", base.SID, "--pid", str(os.getpid()), "--proc-start", "1",
                "--transcript", self.p] + list(extra)
        env = {"FAKE_LOG": self.log, "FAKE_TRANSCRIPT": self.p, "FAKE_MODE": mode,
               "AIRULESET_AUTO_SHRINK_LOCK": os.path.join(self.root, "box.lock")}
        with mock.patch.dict(os.environ, env), \
                mock.patch.multiple(rs, claude_bin=lambda _home: self.bin, MIN_BYTES=0, **patches):
            return rs.main(argv, home=self.home, exec_fn=lambda f, a: self.execs.append(a))

    def resumed(self):
        self.assertEqual(self.execs, [rs.launch_argv(self.home, base.SID)])

    def content(self):
        with open(self.p, "rb") as fh:
            return fh.read()

    def killed_after_the_rewrite(self):
        """What a wrapper killed between the rewrite and its check leaves."""
        st = os.stat(self.p)
        rs.write_outcome(self.home, base.SID, {
            "result": "started", "pid": 1, "start": "0", "size": st.st_size,
            "stamp": [st.st_size, st.st_mtime_ns]})
        ss.backup(self.p, st)
        with open(self.p + ".new", "w") as fh:
            fh.write("{}\n")
        os.replace(self.p + ".new", self.p)


class WrapperDies(_Wrapper):
    def test_a_started_outcome_exists_while_it_works(self):
        seen = []

        def shrink(*_a, **_kw):
            seen.append(self.outcome())
            return {"result": "shrunk", "before": 2, "after": 1}
        self.main(run_shrink=shrink)
        st = os.stat(self.p)
        self.assertEqual(seen[0]["result"], "started")
        self.assertEqual(seen[0]["stamp"], [st.st_size, st.st_mtime_ns])
        self.assertTrue(rs.same_process(seen[0]["pid"], seen[0]["start"]))

    def test_the_second_run_restores_and_resumes(self):
        self.killed_after_the_rewrite()
        self.main("--recover")
        self.assertEqual(self.content(), self.original)
        self.assertEqual(self.outcome()["result"], "restored")
        self.resumed()

    def test_the_second_run_leaves_an_untouched_transcript(self):
        st = os.stat(self.p)
        rs.write_outcome(self.home, base.SID, {
            "result": "started", "pid": 1, "start": "0", "size": st.st_size,
            "stamp": [st.st_size, st.st_mtime_ns]})
        half = os.path.join(self.proj, ".%s.jsonl.shrink-0123456789ab.tmp" % base.SID)
        with open(half, "w") as fh:
            fh.write("half a backup")
        self.main("--recover")
        self.assertEqual(os.stat(self.p).st_ino, st.st_ino)
        self.assertEqual(self.outcome()["result"], "error")
        self.assertFalse(os.path.exists(half))
        self.assertFalse(os.path.exists(self.log), "the second run must not shrink")
        self.resumed()

    def test_the_second_run_ends_the_orphaned_compactor_first(self):
        self.killed_after_the_rewrite()
        orphan = subprocess.Popen(["bash", "-c", 'exec -a claude "$@"', "_", sys.executable, "-c",
                                   "import time; time.sleep(60)", "--resume", base.SID, "-p",
                                   "/compact"] + ss.ISOLATION_ARGS)
        self.addCleanup(lambda: (orphan.poll() is None and orphan.kill(), orphan.wait()))
        deadline = time.monotonic() + 10
        while b"/compact" not in Path("/proc/%d/cmdline" % orphan.pid).read_bytes().split(b"\0") \
                or not Path("/proc/%d/cmdline" % orphan.pid).read_bytes().startswith(b"claude"):
            self.assertLess(time.monotonic(), deadline)
            time.sleep(0.02)
        self.main("--recover")
        self.assertEqual(orphan.wait(10), -signal.SIGKILL)
        self.assertEqual(self.content(), self.original)
        self.resumed()

    def test_a_session_somebody_opened_meanwhile_is_left_alone(self):
        self.killed_after_the_rewrite()
        rewrite = self.content()
        with open(os.path.join(self.home, ".claude", "sessions", "7.json"), "w") as fh:
            json.dump({"pid": os.getpid(), "sessionId": base.SID}, fh)
        self.assertEqual(self.main("--recover"), 1)
        self.assertEqual(self.content(), rewrite)
        self.assertEqual(self.execs, [])

    def test_after_a_finished_run_the_second_does_nothing(self):
        self.main()
        done, self.execs = self.outcome(), []
        self.assertEqual(self.main("--recover"), 0)
        self.assertEqual(self.execs, [])
        self.assertEqual(self.outcome(), done)

    def test_a_first_run_that_never_started_is_made_up_for(self):
        rs.write_outcome(self.home, base.SID, {"result": "issued"})
        self.main("--recover")
        self.assertEqual(self.outcome()["result"], "shrunk")
        self.resumed()

    def test_a_tool_that_cannot_be_imported_still_resumes(self):
        with mock.patch.dict(sys.modules, {"cli_session_shrink": None}):
            self.main()
        self.assertEqual(self.outcome()["result"], "error")
        self.assertEqual(self.content(), self.original)
        self.resumed()

    def test_an_unexpected_error_is_made_up_for_by_the_second_run(self):
        with self.assertRaises(ZeroDivisionError):
            self.main(run_shrink=lambda *a, **k: 1 / 0)
        self.assertEqual(self.outcome()["result"], "started")
        self.main("--recover")
        self.resumed()

    def test_an_outcome_that_cannot_be_written_restarts_nothing_later(self):
        rs.write_outcome(self.home, base.SID, {"result": "issued"})
        self.main(write_outcome=mock.Mock(side_effect=OSError("disk full")))
        self.assertEqual(self.content(), self.original)
        self.resumed()
        self.execs = []
        self.assertEqual(self.main("--recover"), 0)      # the owner has left the session
        self.assertEqual(self.execs, [])


class ShellFallback(jobs._Job):
    """The command in the pane: the wrapper, its second run, and the launcher
    itself when no Python started at all."""

    def in_shell(self, wrapper):
        out = os.path.join(self.root, "launched")
        with open(self.launcher, "w") as fh:
            fh.write("#!/bin/bash\nprintf '%%s ' \"$@\" >> %s\n" % out)
        os.unlink(os.path.join(self.sessions, "%d.json" % self.child.pid))   # it has ended
        rs.write_outcome(self.home, self.sid, {"result": "issued"})
        with mock.patch.object(job, "WRAPPER", wrapper), mock.patch.object(job, "GRACE_S", 0):
            cmd = job.restart_command(self.home, self.sid, 1, "0", self.tpath)
        subprocess.run(["bash", "-c", cmd], stdin=subprocess.DEVNULL, capture_output=True,
                       timeout=60, env=dict(os.environ, HOME=self.home))
        return Path(out).read_text() if os.path.exists(out) else ""

    def test_a_wrapper_that_does_not_start(self):
        self.assertEqual(self.in_shell(Path("/nonexistent/wrapper.py")),
                         "new --resume %s " % self.sid)

    def test_a_wrapper_that_works_is_the_only_launch(self):
        self.assertEqual(self.in_shell(job.WRAPPER), "new --resume %s " % self.sid)


class OpenTwice(jobs._Job):
    def second_record(self, pid, start, pane="%9"):
        with open(os.path.join(self.sessions, "%d.json" % self.child.pid)) as fh:
            rec = dict(json.load(fh), pid=pid, procStart=start, tmux="main:@9." + pane)
        with open(os.path.join(self.sessions, "%d.json" % pid), "w") as fh:
            json.dump(rec, fh)

    def test_the_same_session_in_two_panes(self):
        other = self.spawn({"PATH": "/usr/bin:/bin"})
        self.second_record(other.pid, jobs._start(other.pid))
        logs = self.run_job(panes=[(self.pane, self.cwd), ("%9", self.cwd)])
        self.assertEqual(len(logs), 2, logs)
        self.assertTrue(all("skip:in-use" in ln for ln in logs), logs)
        self.assertEqual(self.tmux.respawns(), [])

    def test_a_stale_record_whose_pid_is_somebody_elses(self):
        self.second_record(1, "1")
        self.assertTrue(self.decision().startswith("restart"))
        self.assertEqual(rs.resume_blocker(self.tpath, self.home, but=self.child.pid), "")
        self.assertEqual(ss.live_reason(self.tpath, home=self.home, min_idle_min=0,
                                        but=self.child.pid), "")

    def test_a_record_that_cannot_be_read_of_a_live_process(self):
        with open(os.path.join(self.sessions, "%d.json" % os.getpid()), "w") as fh:
            fh.write("{")
        self.assertIn("skip:in-use", self.decision())


class ReaderBeforeClaude(base._Box):
    def test_a_reader_with_a_lower_pid_does_not_hide_a_claude(self):
        p = self.write(base._session(self.cwd))
        proc = os.path.join(self.root, "proc")
        for pid, cmd in ((11, b"less\0"), (222, b"claude\0-c\0")):
            os.makedirs(os.path.join(proc, str(pid), "fd"))
            with open(os.path.join(proc, str(pid), "cmdline"), "wb") as fh:
                fh.write(cmd)
            os.symlink(os.path.realpath(p), os.path.join(proc, str(pid), "fd", "3"))
        with mock.patch.object(os, "listdir", side_effect=lambda d, real=os.listdir: sorted(real(d))):
            self.assertIn("claude pid 222", ss.live_reason(p, home=self.home, proc_dir=proc))
            self.assertIn("claude pid 222", ss.claude_reason(p, home=self.home, proc_dir=proc))


class TurnsWrittenElsewhere(base._Box):
    """Somebody resumed the session in another window after the rewrite."""

    TURN = '{"type":"user","uuid":"PERSON","message":{"role":"user","content":"hi"}}\n'

    def refused_after(self, act):
        p = self.write(base._session(self.cwd))
        real = ss.unloadable

        def meanwhile(path):
            act(path)
            return real(path)
        with mock.patch.object(ss, "unloadable", meanwhile), \
                self.assertRaises(ss.Refused) as cm:
            self.shrink(p, mode="noload")
        with open(p) as fh:
            return str(cm.exception), fh.read()

    def test_a_turn_of_a_session_that_is_gone_again_is_kept(self):
        def write(path):
            with open(path, "a") as fh:
                fh.write(self.TURN)
        why, text = self.refused_after(write)
        self.assertIn("PERSON", text)
        self.assertIn("not restored", why)

    def test_a_live_session_is_never_overwritten(self):
        def resume(path):
            with open(os.path.join(self.home, ".claude", "sessions", "7.json"), "w") as fh:
                json.dump({"pid": os.getpid(), "sessionId": ss.session_id(path)}, fh)
        why, text = self.refused_after(resume)
        self.assertIn("not restored", why)
        self.assertIn("b-new", text)              # still the rewrite the person works on
        (kept,) = self.backups()
        self.assertTrue(kept.endswith(".failed.gz"), kept)


class UsageLimit(base._Box):
    """A usage limit passes by itself, so it must not block later runs."""

    LIMIT = "You've hit your limit · resets 3pm (Europe/Bratislava)"

    def limited(self, where):
        with open(self.bin) as fh:
            text = fh.read()
        text = text.replace(where, where + "    print(%r); sys.exit(1)\n" % self.LIMIT, 1)
        with open(self.bin, "w") as fh:
            fh.write(text)

    def check_later_run(self, p, before):
        with open(p, "rb") as fh:
            self.assertEqual(fh.read(), before)
        self.assertEqual(self.backups(), [])
        with open(self.bin, "w") as fh:
            fh.write(base.FAKE)
        self.assertEqual(self.shrink(p)["action"], "shrunk")

    def test_the_compactor_hits_it(self):
        self.limited('if mode == "fail":\n')
        p = self.write(base._session(self.cwd))
        with open(p, "rb") as fh:
            before = fh.read()
        with mock.patch.dict(os.environ, {"FAKE_LOG": self.log, "FAKE_TRANSCRIPT": p,
                                          "FAKE_MODE": "fail"}):
            out = rs.run_shrink(p, self.home, self.bin, min_bytes=0)
        self.assertEqual(out["result"], "limit", out)
        self.check_later_run(p, before)

    def test_the_load_probe_hits_it(self):
        self.limited('    if mode == "noload":\n')
        p = self.write(base._session(self.cwd))
        with open(p, "rb") as fh:
            before = fh.read()
        with self.assertRaises(ss.Limited):
            self.shrink(p, mode="noload")
        self.check_later_run(p, before)


class SessionState(jobs._Job):
    def test_a_stashed_prompt(self):
        for capture in (jobs.box(above="● done\n\n  › stashed\n"),
                        "● done\n\n" + "─" * 100 + " › stashed ─\n❯\xa0\n" + jobs.SEP + "\n"
                        + jobs.FOOT + "\n"):
            self.tmux.capture = capture
            self.assertEqual(self.decision(), "skip:stashed")
        self.assertEqual(self.tmux.respawns(), [])

    def relaunch(self, flags):
        self.child = self.spawn({"PATH": "/usr/bin:/bin"}, flags=flags)
        for f in os.listdir(self.sessions):
            os.unlink(os.path.join(self.sessions, f))
        self.record()

    def test_a_model_given_on_the_command_line(self):
        self.relaunch(["--dangerously-skip-permissions", "--model", "claude-fable-5-2",
                       "-r", self.sid])
        self.assertTrue(self.decision().startswith("skip:other-model"))

    def test_a_model_the_last_reply_used(self):
        self.append(jobs._reply("claude-fable-5-2"))
        self.assertTrue(self.decision().startswith("skip:other-model"))

    def test_a_model_picked_after_the_last_reply(self):
        self.append(json.dumps({"type": "system", "subtype": "local_command", "isMeta": False,
                                "content": "<local-command-stdout>Set model to `Fable 5.2`"
                                           "</local-command-stdout>"}))
        self.assertTrue(self.decision().startswith("skip:other-model"))

    def test_rows_that_name_a_model_without_switching(self):
        self.append(json.dumps({"type": "system", "subtype": "local_command",
                                "content": "<local-command-stdout>Kept model as `Opus 5.5`"
                                           "</local-command-stdout>"}),
                    jobs._reply("claude-haiku-5-5", isSidechain=True), jobs._reply("<synthetic>"))
        self.assertTrue(self.decision().startswith("restart"))

    def test_a_dated_model_id_is_the_same_model(self):
        self.append(jobs._reply("claude-opus-5-5-20261001"))
        self.assertTrue(self.decision().startswith("restart"))

    def test_a_launcher_whose_model_cannot_be_read(self):
        with open(self.launcher, "w") as fh:
            fh.write("#!/bin/sh\n")
        self.assertTrue(self.decision().startswith("skip:other-model"))


class NoOutcome(jobs._Job):
    def test_a_restart_that_left_no_outcome_is_not_repeated(self):
        seen, first = [], self.now
        for day in range(3):
            self.now = first + day * (job.LATCH_S + 60)
            self.tmux.activity = int(self.now) - 7200
            os.utime(self.tpath, (self.now - 7200, self.now - 7200))
            self.record()
            self.heartbeat()
            seen.append(self.run_job()[-1].split(" -> ")[1])
            path = rs.outcome_path(self.home, self.sid)
            if day == 0:
                with open(path) as fh:            # written before the pane was touched
                    self.assertEqual(json.load(fh)["result"], "issued")
                os.unlink(path)
        self.assertTrue(seen[0].startswith("restart"), seen)
        self.assertEqual(seen[1:], ["skip:held-no-outcome"] * 2)

    def test_an_unfinished_wrapper_is_journalled_once_it_is_gone(self):
        self.record(status="busy")
        rs.write_outcome(self.home, self.sid, {"result": "started", "pid": self.child.pid,
                                               "start": jobs._start(self.child.pid)})
        self.assertEqual(len(self.run_job()), 1)              # it still works
        rs.write_outcome(self.home, self.sid, {"result": "started", "pid": 1, "start": "1"})
        self.assertIn("result:unfinished", self.run_job()[0])
        self.assertEqual(len(self.run_job()), 1)


class Limits(jobs._Job):
    def second_session(self, pane):
        other = self.spawn({"PATH": "/usr/bin:/bin"})
        sid = str(uuid.uuid4())
        path = os.path.join(self.proj, sid + ".jsonl")
        shutil.copy2(self.tpath, path)
        with open(os.path.join(self.sessions, "%d.json" % self.child.pid)) as fh:
            rec = dict(json.load(fh), pid=other.pid, sessionId=sid, tmux="main:@2." + pane,
                       procStart=jobs._start(other.pid))
        with open(os.path.join(self.sessions, "%d.json" % other.pid), "w") as fh:
            json.dump(rec, fh)
        beat = os.path.join(self.status, sid + ".json")
        shutil.copy2(os.path.join(self.status, self.sid + ".json"), beat)
        pids = {self.pane: self.child.pid, pane: other.pid}
        self.tmux.pane_pid = lambda p: pids[p]

    def test_one_restart_per_sweep(self):
        self.second_session("%7")
        logs = self.run_job(panes=[(self.pane, self.cwd), ("%7", self.cwd)])
        self.assertEqual(sorted(ln.split(" -> ")[1].split(" ")[0] for ln in logs),
                         ["restart", "skip:one-per-sweep"], logs)
        self.assertEqual(len(self.tmux.respawns()), 1)

    def test_a_shrink_of_another_account_on_the_box(self):
        lock = rs.box_lock()
        self.addCleanup(lambda: lock is not None and os.close(lock))
        self.assertEqual(self.decision(), "skip:box-busy")
        self.assertEqual(self.tmux.respawns(), [])

    def test_the_lock_can_be_opened_by_every_account(self):
        old = os.umask(0o077)
        try:
            os.close(rs.box_lock())
        finally:
            os.umask(old)
        mode = os.stat(os.environ["AIRULESET_AUTO_SHRINK_LOCK"]).st_mode
        self.assertEqual(mode & 0o777, 0o644)

    def test_the_default_lock_is_shared_by_the_accounts(self):
        with mock.patch.dict(os.environ):
            del os.environ["AIRULESET_AUTO_SHRINK_LOCK"]
            self.assertTrue(rs.lock_path().startswith("/run/lock/"))

    def test_results_that_pass_by_themselves_hold_only_a_day(self):
        for result in ("limit", "busy"):
            rs.write_outcome(self.home, self.sid, {"result": result, "size": 10 ** 9})
            self.state[job.STATE_KEY] = {self.sid: {"ts": self.now - 3600}}
            self.assertEqual(self.run_job()[-1].split(" -> ")[1], "skip:latched")
            self.state[job.STATE_KEY] = {self.sid: {"ts": self.now - job.LATCH_S - 1}}
            self.assertTrue(self.run_job(dry_run=True)[-1].split(" -> ")[1]
                            .startswith("would restart"), result)


class BoxBusyWrapper(_Wrapper):
    def test_it_resumes_without_a_shrink(self):
        with mock.patch.dict(os.environ, {
                "AIRULESET_AUTO_SHRINK_LOCK": os.path.join(self.root, "box.lock")}):
            lock = rs.box_lock()
        self.addCleanup(os.close, lock)
        self.main()
        self.assertEqual(self.outcome()["result"], "busy")
        self.assertEqual(self.content(), self.original)
        self.assertFalse(os.path.exists(self.log))
        self.resumed()

    def test_the_lock_is_held_during_the_shrink_and_free_afterwards(self):
        seen = []

        def shrink(*_a, **_kw):
            seen.append(rs.box_lock())
            return {"result": "shrunk", "before": 2, "after": 1}
        self.main(run_shrink=shrink)
        self.assertEqual(seen, [None])
        with mock.patch.dict(os.environ, {
                "AIRULESET_AUTO_SHRINK_LOCK": os.path.join(self.root, "box.lock")}):
            free = rs.box_lock()
        self.assertIsNotNone(free)
        os.close(free)


class ReportOnly(jobs._Job):
    def test_an_account_that_is_not_listed_only_reports(self):
        with mock.patch.object(job, "RESTART_ACCOUNTS", ("someone@elsewhere",)):
            line = self.decision(persist=mock.Mock(side_effect=AssertionError))
        self.assertTrue(line.startswith("would restart -- report-only: idle 60 min"), line)
        self.assertIn(self.cwd, line)
        self.assertEqual(self.tmux.respawns(), [])
        self.assertNotIn(self.sid, self.state.get(job.STATE_KEY, {}))
        self.assertFalse(os.path.exists(rs.outcome_path(self.home, self.sid)))

    def test_an_account_is_a_user_on_one_box(self):
        import pwd
        import socket
        self.assertEqual(job.account(), "%s@%s" % (pwd.getpwuid(os.geteuid()).pw_name,
                                                   socket.gethostname()))

    def test_the_reason_still_wins(self):
        self.record(status="busy")
        with mock.patch.object(job, "RESTART_ACCOUNTS", ()):
            self.assertEqual(self.decision(), "skip:status-busy")

    def test_switched_off_it_does_not_even_look(self):
        rs.write_outcome(self.home, self.sid, {"result": "refused", "why": "x"})
        with mock.patch.dict(os.environ, {job.ENV: "0"}):
            self.assertEqual(self.run_job(), [])
        self.assertEqual(self.tmux.calls, [])


class RealTmuxDeath(failsafe.RealTmuxRestart):
    """Box-bound (`.github/box-bound-tests.txt`): a wrapper killed in the middle
    of the shrink, in a real pane."""

    test_the_session_comes_back_shrunk_on_its_own_id = None

    def test_a_wrapper_killed_during_the_shrink_brings_the_session_back(self):
        size = os.path.getsize(self.tpath)
        d = self.decision(run=self.run_tmux, min_bytes=None)
        self.assertTrue(d.startswith("restart (cwd"), d)
        self.until(lambda: os.path.exists(self.log))           # the compactor runs
        with open(rs.outcome_path(self.home, self.sid)) as fh:
            os.kill(json.load(fh)["pid"], signal.SIGTERM)
        self.until(lambda: os.path.exists(self.resumed))
        with open(self.resumed) as fh:
            self.assertEqual(fh.read().splitlines()[1:], ["new", "--resume", self.sid])
        self.assertEqual(os.path.getsize(self.tpath), size)
        with open(rs.outcome_path(self.home, self.sid)) as fh:
            self.assertIn(json.load(fh)["result"], ("error", "restored"))


class RealTmuxLoginShell(unittest.TestCase):
    """Box-bound: the pane's shell reads the account's profile."""

    def test_the_restarted_session_gets_the_exports_of_the_profile(self):
        self.assertIsNotNone(shutil.which("tmux"), "tmux binary required (box-bound test)")
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        with open(os.path.join(d.name, ".profile"), "w") as fh:
            fh.write("export RUSTUP_HOME=/data/rustup\n")
        env = {k: v for k, v in os.environ.items() if k not in ("TMUX", "TMUX_PANE")}
        env["HOME"], sock = d.name, "l1434-%s" % uuid.uuid4().hex[:12]
        path = Path(os.environ.get("TMUX_TMPDIR", "/tmp"), "tmux-%d" % os.getuid(), sock)

        def tmux(*args):
            return subprocess.run(["tmux", "-L", sock, "-f", "/dev/null", *args], env=env,
                                  capture_output=True, text=True, timeout=10)
        self.addCleanup(lambda: path.is_socket() and path.unlink())
        self.addCleanup(tmux, "kill-server")
        out = os.path.join(d.name, "env")
        r = tmux("new-session", "-d", "-s", "t", job.pane_shell(
            "env > %s.tmp; mv %s.tmp %s" % ((shlex.quote(out),) * 3)))
        self.assertEqual(r.returncode, 0, r.stderr)
        deadline = time.monotonic() + 20
        while not os.path.exists(out):
            self.assertLess(time.monotonic(), deadline)
            time.sleep(0.05)
        with open(out) as fh:
            self.assertIn("RUSTUP_HOME=/data/rustup\n", fh.read())


class BackupIsTheOriginal(_Wrapper):
    def test_a_backup_of_an_earlier_run_is_never_put_back(self):
        old = self.p + ".shrink-20200101T000000Z.gz"
        with gzip.open(old, "wb") as fh:
            fh.write(b"an older state\n")
        self.killed_after_the_rewrite()
        for n in self.backups():
            if not n.endswith("20200101T000000Z.gz"):
                os.unlink(os.path.join(self.proj, n))
        rewrite = self.content()
        self.main("--recover")
        self.assertEqual(self.content(), rewrite)
        self.assertEqual(self.outcome()["result"], "error")
        self.assertIn("no backup", self.outcome()["why"])


if __name__ == "__main__":
    unittest.main()
