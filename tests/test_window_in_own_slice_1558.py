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
    """``busctl`` and ``tee`` are the fakes: the first is systemd (a new unit, the server in it), the second the
    kernel (a process id written into ``cgroup.procs`` changes that process's group)."""
    CALL = 'echo "$*" >> {d}/calls; new=/user.slice/user-1038.slice/"$8"; mkdir -p {d}/cg"$new"; '
    PUT = 'echo "0::$new" > {d}/proc/100/cgroup'
    MOVES = CALL + PUT

    def _run(self, procs, systemd=MOVES, kernel="", times=1, used="0", pause="0.05"):
        """``procs``: {pid: (uid, name, cgroup)}. Returns the output of the last run, all calls to systemd and
        {pid: cgroup} at the end. ``used``: how much of the 1000 bytes and tasks the account's slice uses."""
        with tempfile.TemporaryDirectory() as d:
            for pid, (owner, name, group) in procs.items():
                home = os.path.join(d, "proc", str(pid))
                os.makedirs(home)
                os.makedirs(d + "/cg" + group, exist_ok=True)
                for file, text in (("cgroup", "0::%s\n" % group),
                                   ("status", "Name:\t%s\nPPid:\t1\nUid:\t%d\t%d\t%d\t%d\n" % ((name,) + (owner,) * 4))):
                    with open(os.path.join(home, file), "w") as f:
                        f.write(text)
            own = d + "/cg/user.slice/user-1038.slice"
            os.makedirs(own, exist_ok=True)
            for what in ("memory", "pids"):
                for file, text in (("current", used), ("max", "1000")):
                    with open("%s/%s.%s" % (own, what, file), "w") as f:
                        f.write(text + "\n")
            _tool(d, "busctl", systemd.format(d=d))
            _tool(d, "tee", 'read -r pid; g=${{2#{d}/cg}}; [ -d "$(dirname "$2")" ] || exit 1; '
                            '[ ! -d {d}/proc/$pid ] || echo "0::${{g%/cgroup.procs}}" > {d}/proc/$pid/cgroup; '.format(d=d)
                            + kernel.format(d=d))
            _tool(d, "id", 'case "$2" in 1038) echo smixer ;; 1000) echo newlevel ;; *) exit 1 ;; esac')
            script = "fail=0\n" + mg.build_window_step() + '\necho "fail=$fail"'
            env = {**os.environ, "PATH": d + "/bin:" + os.environ["PATH"], "MG_CGROOT": d + "/cg", "MG_PROC": d + "/proc",
                   "MG_PAUSE": pause}
            for _ in range(times):
                r = subprocess.run(["bash", "-euo", "pipefail", "-c", script], capture_output=True, text=True, env=env)
                self.assertEqual(r.returncode, 0, r.stderr)
                self.outs = [*getattr(self, "outs", []), r.stdout + r.stderr]
            calls = open(d + "/calls").read().splitlines() if os.path.exists(d + "/calls") else []
            at = {int(pid): open("%s/proc/%s/cgroup" % (d, pid)).read().strip()[3:] for pid in os.listdir(d + "/proc")}
            return self.outs[-1], calls, at

    NEW = "/user.slice/user-1038.slice/airuleset-window-1038-100.scope"
    WINDOW = {100: (SMIXER, "tmux: server", FOREIGN), 101: (SMIXER, "claude", FOREIGN), 102: (SMIXER, "cargo", FOREIGN)}

    def test_the_window_and_what_the_account_runs_there_move_nothing_else_does(self):
        out, calls, at = self._run({
            **self.WINDOW, 103: (NEWLEVEL, "bash", FOREIGN),                                  # the session that started it
            104: (SMIXER, "sleep", "/user.slice/user-1000.slice/session-9.scope"),            # lost its parent long ago
            105: (NEWLEVEL, "tmux: server", "/user.slice/user-1000.slice/session-2.scope")})  # at home already
        self.assertEqual(len(calls), 1, calls)
        self.assertIn(" StartTransientUnit ssa(sv)a(sa(sv)) airuleset-window-1038-100.scope fail 5 ", calls[0])
        self.assertIn(" Slice s user-1038.slice ", calls[0])
        self.assertIn(" OOMPolicy s continue ", calls[0])       # one program at the limit does not end the window
        self.assertIn(" TasksMax t 18446744073709551615 ", calls[0])     # as in a login session: the slice has the limit
        self.assertTrue(calls[0].endswith(" PIDs au 1 100 0"), calls[0])
        self.assertEqual({p for p, g in at.items() if g == self.NEW}, {100, 101, 102, 104})
        self.assertEqual((at[103], at[105]), (FOREIGN, "/user.slice/user-1000.slice/session-2.scope"))
        self.assertIn("what smixer runs counts for its own limit now", out)
        self.assertIn("fail=0", out)

    def test_a_window_of_a_root_session_moves_too(self):
        root = "/user.slice/user-0.slice/session-115.scope"
        _out, calls, at = self._run({100: (SMIXER, "tmux: server", root), 101: (SMIXER, "claude", root), 102: (0, "bash", root)})
        self.assertEqual((len(calls), at), (1, {100: self.NEW, 101: self.NEW, 102: root}))

    def test_the_second_run_has_nothing_to_do(self):
        out, calls, _at = self._run(self.WINDOW, times=2)
        self.assertEqual((len(calls), out), (1, "fail=0\n"))

    def test_systemd_answers_before_it_has_moved_the_window(self):
        out, _calls, at = self._run(self.WINDOW, self.CALL + "(sleep 0.3; " + self.PUT + ") > /dev/null 2>&1 &", pause="0.2")
        self.assertEqual(set(at.values()), {self.NEW})
        self.assertIn("fail=0", out)

    def test_a_window_that_moved_too_late_is_finished_by_the_next_run(self):
        """The server is at home by then and Claude is not; looking at the server alone called that done."""
        late = {**self.WINDOW, 100: (SMIXER, "tmux: server", self.NEW)}
        out, calls, at = self._run(late)
        self.assertEqual((calls, set(at.values())), ([], {self.NEW}))
        self.assertIn("fail=0", out)

    def test_a_program_started_meanwhile_is_taken_too(self):
        born = ('if [ "$pid" = 102 ] && [ ! -d {d}/proc/109 ]; then cp -r {d}/proc/102 {d}/proc/109; '
                'echo "0::%s" > {d}/proc/109/cgroup; fi' % FOREIGN)
        out, _calls, at = self._run(self.WINDOW, kernel=born)
        self.assertEqual(at[109], self.NEW)
        self.assertIn("fail=0", out)

    def test_what_stays_behind_is_said(self):
        stays = 'if [ "$pid" = 101 ]; then echo "0::%s" > {d}/proc/101/cgroup; fi' % FOREIGN
        out, _calls, _at = self._run(self.WINDOW, kernel=stays)
        self.assertIn("VERIFY FAIL: smixer still has 1 processes under another limit", out)
        self.assertIn("fail=1", out)

    def test_a_move_that_systemd_refuses_is_said(self):
        out, _calls, at = self._run(self.WINDOW, systemd="exit 1")
        self.assertIn("VERIFY FAIL: smixer still has 3 processes", out)
        self.assertIn("fail=1", out)
        self.assertEqual(set(at.values()), {FOREIGN})

    def test_a_window_that_was_closed_meanwhile_is_no_failure(self):
        out, _calls, _at = self._run({100: self.WINDOW[100]}, systemd="rm -r {d}/proc/100; exit 1")
        self.assertEqual(out, "fail=0\n")

    def test_it_waits_while_the_own_limit_is_half_used(self):
        """Else the kernel would end what the account runs already, for memory that came with the window."""
        out, calls, at = self._run(self.WINDOW, used="600")
        self.assertEqual((calls, set(at.values())), ([], {FOREIGN}))
        self.assertIn("smixer stays under another limit for now", out)
        self.assertIn("fail=0", out)

    def test_windows_that_are_no_accounts_stay(self):
        """root's own, an account without a window, a server that a system service keeps, a container's user."""
        procs = {100: (0, "tmux: server", FOREIGN), 101: (SMIXER, "tmux: client", FOREIGN),
                 102: (1005, "tmux: server", "/system.slice/kiosk.service"),
                 103: (101000, "tmux: server", "/user.slice/user-1000.slice/user@1000.service/app.slice/docker-ab.scope")}
        out, calls, at = self._run(procs)
        self.assertEqual((out, calls, at), ("fail=0\n", [], {p: g for p, (_u, _n, g) in procs.items()}))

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
