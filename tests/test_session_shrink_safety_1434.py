"""#1434: `session-shrink` never loses a turn. What it does when the compactor fails
half-way, when somebody opens the session meanwhile, and when a restore fails.

The fixtures are those of `test_session_shrink_1395.py` (a temp home, a fake `claude`).
"""
import json
import os
import subprocess
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import cli_session_live as live                            # noqa: E402
import cli_session_shrink as ss                            # noqa: E402
import test_session_shrink_1395 as base                    # noqa: E402


def _bytes(path):
    with open(path, "rb") as fh:
        return fh.read()


class _Fake(base._Box):
    def before(self, where, code):
        """Let the fake `claude` run `code` right after the line `where`."""
        with open(self.bin) as fh:
            text = fh.read()
        self.assertIn(where, text)
        with open(self.bin, "w") as fh:
            fh.write(text.replace(where, where + code, 1))

    def refused(self, p, **kw):
        with self.assertRaises(ss.Refused) as cm:
            self.shrink(p, **kw)
        return str(cm.exception)


class CompactorFails(_Fake):
    """The compactor can exit non-zero after it touched the file."""

    def test_a_rewrite_before_the_failure_is_undone(self):
        self.before('if mode == "fail":\n', "    open(path, 'w').write('{}\\n')\n")
        p = self.write(base._session(self.cwd))
        original = _bytes(p)
        why = self.refused(p, mode="fail")
        self.assertIn("exit 3", why)
        self.assertIn("the original is restored", why)
        self.assertEqual(_bytes(p), original)

    def test_a_check_that_crashes_restores_the_original(self):
        p = self.write(base._session(self.cwd))
        original = _bytes(p)
        with mock.patch.object(ss, "unloadable", side_effect=OSError("I/O error")):
            self.assertIn("the original is restored", self.refused(p))
        self.assertEqual(_bytes(p), original)

    def test_a_failed_restore_names_the_clean_copy_and_keeps_it(self):
        p = self.write(base._session(self.cwd))
        with mock.patch.object(ss, "_restore", side_effect=OSError("disk full")):
            why = self.refused(p, mode="noload")
        (kept,) = self.backups()
        self.assertTrue(kept.endswith(".failed.gz"), kept)
        self.assertIn("could NOT be restored (disk full)", why)
        self.assertIn(kept, why)

    def test_the_compactor_does_not_share_the_terminal_session(self):
        out = os.path.join(self.root, "sid.txt")
        self.before('if mode == "fail":\n',
                    "    open(%r, 'w').write('%%d %%d' %% (os.getsid(0), os.getpid()))\n" % out)
        self.refused(self.write(base._session(self.cwd)), mode="fail")
        sid, pid = _bytes(out).split()
        self.assertEqual(sid, pid)        # a Ctrl-C in the terminal cannot reach it


class TurnsWrittenElsewhere(_Fake):
    """Somebody resumed the session in another window after the rewrite."""

    TURN = '{"type":"user","uuid":"PERSON","message":{"role":"user","content":"hi"}}\n'

    def refused_after(self, act):
        p = self.write(base._session(self.cwd))
        real = ss.unloadable

        def meanwhile(path):
            act(path)
            return real(path)
        with mock.patch.object(ss, "unloadable", meanwhile):
            why = self.refused(p, mode="noload")
        self.assertIn("not restored", why)
        (kept,) = self.backups()
        self.assertTrue(kept.endswith(".failed.gz"), kept)
        return _bytes(p).decode()

    def test_a_turn_of_a_session_that_is_gone_again_is_kept(self):
        def write(path):
            with open(path, "a") as fh:
                fh.write(self.TURN)
        self.assertIn("PERSON", self.refused_after(write))

    def test_a_live_session_is_never_overwritten(self):
        def resume(path):
            with open(os.path.join(self.home, ".claude", "sessions", "7.json"), "w") as fh:
                json.dump({"pid": os.getpid(), "sessionId": ss.session_id(path)}, fh)
        self.assertIn("b-new", self.refused_after(resume))   # the rewrite the person works on


class Holders(_Fake):
    """A Claude Code that has the file open counts, a passing reader does not."""

    def setUp(self):
        super().setUp()
        self.p = self.write(base._session(self.cwd))

    def holder(self, name):
        child = subprocess.Popen(
            ["bash", "-c", "exec 9<\"$1\"; echo ok; exec -a \"$2\" sleep 60", "_", self.p, name],
            stdout=subprocess.PIPE)
        self.addCleanup(lambda: (child.kill(), child.wait(), child.stdout.close()))
        self.assertEqual(child.stdout.readline(), b"ok\n")
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            if _bytes("/proc/%d/cmdline" % child.pid).startswith(name.encode() + b"\0"):
                return child.pid
            time.sleep(0.02)
        self.fail("the holder did not start")

    def test_a_reader_does_not_block_a_restore(self):
        pid = self.holder("less")
        self.assertEqual(ss.claude_reason(self.p, home=self.home), "")
        self.assertEqual(ss.live_reason(self.p, home=self.home, min_idle_min=0),
                         "pid %d holds the file open" % pid)

    def test_a_claude_holding_the_file_blocks(self):
        pid = self.holder("claude")
        self.assertEqual(ss.claude_reason(self.p, home=self.home),
                         "claude pid %d holds the file open" % pid)

    def test_a_reader_with_a_lower_pid_does_not_hide_a_claude(self):
        proc = os.path.join(self.root, "proc")
        for pid, cmd in ((11, b"less\0"), (222, b"claude\0-c\0")):
            os.makedirs(os.path.join(proc, str(pid), "fd"))
            with open(os.path.join(proc, str(pid), "cmdline"), "wb") as fh:
                fh.write(cmd)
            os.symlink(os.path.realpath(self.p), os.path.join(proc, str(pid), "fd", "3"))
        with mock.patch.object(os, "listdir", side_effect=lambda d, real=os.listdir: sorted(real(d))):
            self.assertIn("claude pid 222", ss.live_reason(self.p, home=self.home, proc_dir=proc))
            self.assertIn("claude pid 222", ss.claude_reason(self.p, home=self.home, proc_dir=proc))

    def test_a_process_that_exited_but_was_not_collected_is_gone(self):
        child = subprocess.Popen(["true"])
        self.addCleanup(child.wait)
        start = live.proc_identity(child.pid)[1]
        deadline = time.monotonic() + 10
        while live.proc_identity(child.pid)[0] != "Z" and time.monotonic() < deadline:
            time.sleep(0.02)
        self.assertFalse(live.same_process(child.pid, start))

    def test_no_idle_time_asked_means_a_file_written_just_now_is_fine(self):
        os.utime(self.p)
        self.assertEqual(self.shrink(self.p, min_idle_min=0)["action"], "shrunk")


class UsageLimit(_Fake):
    """A usage limit passes by itself, so it must not block later runs."""

    HIT = "print(\"You've hit your limit · resets 3pm (Europe/Bratislava)\"); sys.exit(1)\n"

    def limited(self, where, mode):
        indent = " " * (len(where) - len(where.lstrip()) + 4)
        self.before(where, indent + self.HIT)
        compile(_bytes(self.bin), self.bin, "exec")
        p = self.write(base._session(self.cwd))
        original = _bytes(p)
        with self.assertRaises(ss.Limited):
            self.shrink(p, mode=mode)
        self.assertEqual(_bytes(p), original)
        self.assertEqual(self.backups(), [])
        with open(self.bin, "w") as fh:
            fh.write(base.FAKE)
        self.assertEqual(self.shrink(p)["action"], "shrunk")

    def test_the_compactor_hits_it(self):
        self.limited('if mode == "fail":\n', "fail")

    def test_the_load_probe_hits_it(self):
        self.limited('    if mode == "noload":\n', "noload")
        self.assertTrue(os.path.exists(self.log + ".probe"))   # it got as far as the probe


if __name__ == "__main__":
    unittest.main()
