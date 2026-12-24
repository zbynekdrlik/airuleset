"""#1558 (24.12.2026): the windows of ten project accounts ran in the slice of whoever had started them. On dev1
that was newlevel's: the kernel ended smixer's tests at newlevel's limit, and newlevel's tunnel at vswitcher's use.
On subdev it was root's, which has no limit. The memory guard moves such a window, and a new one starts right."""
import os
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import cli_account_bootstrap as boot  # noqa: E402
import cli_host_memory_guard as mg  # noqa: E402
import cli_resource_guards as shared  # noqa: E402

SMIXER, NEWLEVEL = 1038, 1000
FOREIGN = "/user.slice/user-1000.slice/session-5.scope"


def _tool(d, name, body):
    path = os.path.join(d, "bin", name)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write("#!/bin/bash\n%s\n" % body)
    os.chmod(path, 0o755)


class AWindowInAForeignSliceMoves(unittest.TestCase):
    # what systemd does with the call: a new unit in the slice it names, the process named last in it
    MOVES = ('echo "$*" >> {d}/calls; new=/user.slice/user-{uid}.slice/"$7"; mkdir -p {d}/cg"$new"; '
             'for pid; do case "$pid" in 10[0-9]) echo "0::$new" > {d}/proc/$pid/cgroup ;; esac; done')

    def _run(self, procs, systemd=MOVES, uid=SMIXER, times=1):
        """``procs``: {pid: (uid, comm, cgroup)}. Returns the output, the calls to systemd and the
        processes written into new scopes, {pid: cgroup}."""
        with tempfile.TemporaryDirectory() as d:
            for pid, (owner, comm, group) in procs.items():
                home = os.path.join(d, "proc", str(pid))
                os.makedirs(home)
                for name, text in (("comm", comm + "\n"), ("cgroup", "0::%s\n" % group),
                                   ("status", "Name:\t%s\nPPid:\t1\nUid:\t%d\t%d\t%d\t%d\n" % ((comm,) + (owner,) * 4))):
                    with open(os.path.join(home, name), "w") as f:
                        f.write(text)
                os.makedirs(d + "/cg" + group, exist_ok=True)
                with open(d + "/cg" + group + "/cgroup.procs", "a") as f:
                    f.write("%d\n" % pid)
            _tool(d, "busctl", systemd.format(d=d, uid=uid))
            _tool(d, "id", "echo smixer")
            script = "fail=0\n" + mg.build_window_step() + '\necho "fail=$fail"'
            env = {**os.environ, "PATH": d + "/bin:" + os.environ["PATH"], "MG_CGROOT": d + "/cg", "MG_PROC": d + "/proc",
                   "MG_PAUSE": "0.05"}
            for _ in range(times):
                r = subprocess.run(["bash", "-euo", "pipefail", "-c", script], capture_output=True, text=True, env=env)
                self.assertEqual(r.returncode, 0, r.stderr)
            calls = open(d + "/calls").read().splitlines() if os.path.exists(d + "/calls") else []
            moved = {}
            for root, _dirs, files in os.walk(d + "/cg"):
                if "airuleset-window-" in root and "cgroup.procs" in files:
                    for pid in open(os.path.join(root, "cgroup.procs")).read().split():
                        moved[int(pid)] = root[len(d + "/cg"):]
            return r.stdout + r.stderr, calls, moved

    def test_the_window_and_what_runs_in_it_move_nothing_else_does(self):
        out, calls, moved = self._run({
            100: (SMIXER, "tmux: server", FOREIGN), 101: (SMIXER, "claude", FOREIGN), 102: (SMIXER, "cargo", FOREIGN),
            103: (NEWLEVEL, "bash", FOREIGN),                                                # the session that started it
            104: (SMIXER, "git", "/user.slice/user-1000.slice/session-9.scope"),             # a deploy as the account
            105: (NEWLEVEL, "tmux: server", "/user.slice/user-1000.slice/session-2.scope")})  # at home already
        self.assertEqual(len(calls), 1, calls)
        self.assertIn(" StartTransientUnit ssa(sv)a(sa(sv)) airuleset-window-1038-100.scope fail ", calls[0])
        self.assertIn(" Slice s user-1038.slice ", calls[0])
        self.assertIn(" OOMPolicy s continue ", calls[0])       # one program at the limit does not end the window
        self.assertTrue(calls[0].endswith(" PIDs au 1 100 0"), calls[0])
        self.assertEqual({p for p in moved}, {101, 102})
        self.assertEqual(set(moved.values()), {"/user.slice/user-1038.slice/airuleset-window-1038-100.scope"})
        self.assertIn("the window of smixer", out)
        self.assertIn("fail=0", out)

    def test_a_window_of_a_root_session_moves_too(self):
        root = "/user.slice/user-0.slice/session-115.scope"
        _out, calls, moved = self._run({100: (SMIXER, "tmux: server", root), 101: (SMIXER, "claude", root), 102: (0, "bash", root)})
        self.assertEqual((len(calls), set(moved)), (1, {101}))

    def test_the_second_run_has_nothing_to_do(self):
        _out, calls, _moved = self._run({100: (SMIXER, "tmux: server", FOREIGN), 101: (SMIXER, "claude", FOREIGN)}, times=2)
        self.assertEqual(len(calls), 1)

    def test_windows_that_are_no_accounts_stay(self):
        """root's own tmux, a client, and a server that a system service keeps."""
        _out, calls, _moved = self._run({
            100: (0, "tmux: server", FOREIGN), 101: (SMIXER, "tmux: client", FOREIGN),
            102: (SMIXER, "tmux: server", "/system.slice/kiosk.service"),
            103: (SMIXER, "tmux: server", "/user.slice/user-1038.slice/session-1.scope")})
        self.assertEqual(calls, [])

    def test_a_move_that_systemd_refuses_is_said(self):
        out, _calls, moved = self._run({100: (SMIXER, "tmux: server", FOREIGN), 101: (SMIXER, "claude", FOREIGN)}, systemd="exit 1")
        self.assertIn("VERIFY FAIL: the window of smixer", out)
        self.assertIn("fail=1", out)
        self.assertEqual(moved, {})

    def test_both_kinds_of_box_run_it_after_fail_is_set(self):
        self.assertIn(mg.build_window_step(), mg.build_readback())
        before = shared.build_apply_script().split(mg.build_window_step())
        self.assertEqual(len(before), 2)
        self.assertIn("\nfail=0\n", before[0])
        self.assertNotIn("\nfail=0\n", before[1])


class ANewWindowStartsInItsOwnSlice(unittest.TestCase):
    def test_the_start_names_the_slice_of_the_account(self):
        step = boot._render_project_step({"tmux_session": "smixer", "project_dir": "devel/smixer"})
        with tempfile.TemporaryDirectory() as d:
            _tool(d, "systemd-run", 'printf "%s\\n" "$*" >> {d}/log; while [ "${{1#--}}" != "$1" ]; do shift; done; exec "$@"'.format(d=d))
            _tool(d, "runuser", 'echo "runuser $*" >> %s/log' % d)
            _tool(d, "id", "echo 1038")
            r = subprocess.run(["bash", "-euo", "pipefail", "-c", step], capture_output=True, text=True,
                               env={**os.environ, "ACCOUNT": "smixer", "PATH": d + "/bin:" + os.environ["PATH"]})
            self.assertEqual(r.returncode, 0, r.stderr)
            log = open(d + "/log").read().splitlines()
        start = [ln for ln in log if "tmux new-session" in ln and not ln.startswith("runuser")]
        self.assertEqual(len(start), 1, log)
        self.assertIn("--scope ", start[0])
        self.assertIn("--slice=user-1038.slice ", start[0])
        self.assertIn("--property=OOMPolicy=continue ", start[0])
        self.assertIn("runuser -l smixer -c tmux has-session -t =smixer", log[-1])


if __name__ == "__main__":
    unittest.main()
