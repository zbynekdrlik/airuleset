"""#1434 — `relaunch_pane` respawned a pane into a command that does not exist.

`watchdog/tmux_io.py::relaunch_pane` defaulted to `launcher="claude-continue"`
and the #1075 credential-dead caller hard-coded the same string. No such
command is installed anywhere (`cli_claude_scripts` installs
`~/.claude/airuleset-claude-launch.sh`), so the respawn would land in a dead
pane the moment `AIRULESET_AUTHDEAD_ACTION` was switched on.

Now the default is the managed launcher, resolved at call time (a test HOME
works), and `cwd=` adds `-c <cwd>` so the automatic shrink (Job 57) restarts a
session in its own project dir. The restart command Job 57 respawns runs its
wrapper under `bash --norc --noprofile -ic '…; exec bash -l'`: an interactive
shell gives the child its own foreground process group, so tmux reports the
child (not `bash`) as the pane's command, and the pane ends in a login shell.
"""
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
import uuid
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from watchdog import tmux_io  # noqa: E402
import cli_claude_scripts  # noqa: E402


def _recorder(calls):
    def run(argv, timeout=8):
        calls.append(list(argv))
        return ""
    return run


class DefaultLauncher(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.home = d.name
        p = mock.patch.dict(os.environ, {"HOME": self.home})
        p.start()
        self.addCleanup(p.stop)
        q = mock.patch("watchdog.owner_stop.pane_latch", return_value=None)
        q.start()
        self.addCleanup(q.stop)

    def test_the_default_is_the_managed_launcher_not_claude_continue(self):
        calls = []
        self.assertTrue(tmux_io.relaunch_pane("%3", run=_recorder(calls)))
        self.assertEqual(len(calls), 1)
        argv = calls[0]
        self.assertEqual(argv[:5], ["tmux", "respawn-pane", "-k", "-t", "%3"])
        launcher = os.path.join(self.home, ".claude", "airuleset-claude-launch.sh")
        self.assertEqual(argv[-1], shlex.quote(launcher) + " default")
        self.assertNotIn("claude-continue", " ".join(argv))

    def test_the_default_names_the_script_install_writes(self):
        calls = []
        tmux_io.relaunch_pane("%3", run=_recorder(calls))
        script = shlex.split(calls[0][-1])[0]
        self.assertEqual(os.path.basename(script),
                         cli_claude_scripts.CLAUDE_LAUNCH_SCRIPT_DEST.name)

    def test_the_default_is_resolved_at_call_time(self):
        calls = []
        tmux_io.relaunch_pane("%3", run=_recorder(calls))
        other = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, other, True)
        with mock.patch.dict(os.environ, {"HOME": other}):
            tmux_io.relaunch_pane("%3", run=_recorder(calls))
        self.assertIn(self.home, calls[0][-1])
        self.assertIn(other, calls[1][-1])

    def test_a_home_with_a_space_stays_one_shell_word(self):
        spaced = os.path.join(self.home, "a b")
        os.makedirs(spaced)
        calls = []
        with mock.patch.dict(os.environ, {"HOME": spaced}):
            tmux_io.relaunch_pane("%3", run=_recorder(calls))
        words = shlex.split(calls[0][-1])
        self.assertEqual(words, [os.path.join(spaced, ".claude", "airuleset-claude-launch.sh"),
                                 "default"])

    def test_cwd_adds_dash_c_before_the_command(self):
        calls = []
        tmux_io.relaunch_pane("%3", run=_recorder(calls), launcher="x y", cwd="/srv/p q")
        self.assertEqual(calls[0], ["tmux", "respawn-pane", "-k", "-t", "%3",
                                    "-c", "/srv/p q", "x y"])

    def test_no_cwd_no_dash_c(self):
        calls = []
        tmux_io.relaunch_pane("%3", run=_recorder(calls), launcher="x")
        self.assertNotIn("-c", calls[0])

    def test_a_hash_in_the_cwd_is_literal(self):
        # tmux expands formats in `-c` (`#W`, `#(cmd)` runs a command): `##` is a `#`
        calls = []
        tmux_io.relaunch_pane("%3", run=_recorder(calls), launcher="x", cwd="/srv/a#W#(id)")
        self.assertEqual(calls[0][5:7], ["-c", "/srv/a##W##(id)"])

    def test_the_owner_stop_latch_still_refuses(self):
        calls = []
        with mock.patch("watchdog.owner_stop.pane_latch", return_value={"stop": 1}):
            self.assertFalse(tmux_io.relaunch_pane("%3", run=_recorder(calls), cwd="/x"))
        self.assertEqual(calls, [])


class RealTmuxRespawn(unittest.TestCase):
    """A private `tmux -L` server (never the real one): the respawn lands in the
    asked cwd, and the Job 57 shell shape reports the child as the pane command.
    Box-bound (`.github/box-bound-tests.txt`)."""

    def setUp(self):
        self.assertIsNotNone(shutil.which("tmux"), "tmux binary required (box-bound test)")
        self.sock = "r1434-%s" % uuid.uuid4().hex[:12]
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.tmp = d.name
        # the pane's `bash -l` reads this scratch HOME, never the real rc files
        self.env = {k: v for k, v in os.environ.items() if k not in ("TMUX", "TMUX_PANE")}
        self.env["HOME"] = self.tmp
        self.addCleanup(self._unlink_socket)
        self.addCleanup(self._tmux, "kill-server")
        q = mock.patch("watchdog.owner_stop.pane_latch", return_value=None)
        q.start()
        self.addCleanup(q.stop)
        r = self._tmux("new-session", "-d", "-s", "t", "-x", "80", "-y", "20", "sleep 600")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.pane = self._tmux("display-message", "-p", "-t", "t:0.0", "#{pane_id}").stdout.strip()

    def _unlink_socket(self):
        sock = Path(os.environ.get("TMUX_TMPDIR", "/tmp"), "tmux-%d" % os.getuid(), self.sock)
        if sock.is_socket():
            sock.unlink()

    def _tmux(self, *args):
        return subprocess.run(["tmux", "-L", self.sock, "-f", "/dev/null", *args],
                              capture_output=True, text=True, timeout=10, env=self.env)

    def _run(self, argv, timeout=8):
        r = self._tmux(*argv[1:])
        if r.returncode != 0:
            raise RuntimeError(r.stderr)
        return r.stdout

    def _until(self, pred):
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            if pred():
                return True
            time.sleep(0.1)
        return False

    def _fmt(self, fmt):
        return self._tmux("display-message", "-p", "-t", self.pane, fmt).stdout.strip()

    def test_the_respawn_runs_in_the_asked_cwd(self):
        out = os.path.join(self.tmp, "pwd.txt")
        ok = tmux_io.relaunch_pane(self.pane, run=self._run,
                                   launcher="pwd > %s; sleep 600" % shlex.quote(out),
                                   cwd=self.tmp)
        self.assertTrue(ok)
        self.assertTrue(self._until(lambda: os.path.exists(out) and os.path.getsize(out)))
        with open(out) as fh:
            self.assertEqual(os.path.realpath(fh.read().strip()), os.path.realpath(self.tmp))

    def test_a_cwd_with_format_characters_is_reached(self):
        where = os.path.join(self.tmp, "p#S#W")
        os.makedirs(where)
        out = os.path.join(self.tmp, "pwd.txt")
        self.assertTrue(tmux_io.relaunch_pane(
            self.pane, run=self._run, launcher="pwd > %s; sleep 600" % shlex.quote(out),
            cwd=where))
        self.assertTrue(self._until(lambda: os.path.exists(out) and os.path.getsize(out)))
        with open(out) as fh:
            self.assertEqual(os.path.realpath(fh.read().strip()), os.path.realpath(where))

    def test_the_job57_shell_reports_the_child_and_ends_in_a_login_shell(self):
        from watchdog import auto_shrink
        flag = os.path.join(self.tmp, "go")
        child ="python3 -c %s" % shlex.quote(
            "import os,time\nwhile not os.path.exists(%r): time.sleep(0.1)" % flag)
        self.assertTrue(tmux_io.relaunch_pane(self.pane, run=self._run,
                                              launcher=auto_shrink.pane_shell(child),
                                              cwd=self.tmp))
        self.assertTrue(self._until(lambda: self._fmt("#{pane_current_command}")
                                    .startswith("python")),
                        self._fmt("#{pane_current_command}"))
        self.assertEqual(os.path.realpath(self._fmt("#{pane_current_path}")),
                         os.path.realpath(self.tmp))
        with open(flag, "w"):
            pass
        self.assertTrue(self._until(lambda: self._fmt("#{pane_current_command}") == "bash"),
                        self._fmt("#{pane_current_command}"))


if __name__ == "__main__":
    unittest.main()
