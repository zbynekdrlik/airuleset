"""#1500: ``remoteos-call`` (put/get a file, run a command on a fleet machine) is
installed once per box, so a session copies a file with one command and never
encodes it into the model's context."""
import inspect
import io
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import cli_account_bootstrap as bootstrap  # noqa: E402
import cli_fleet  # noqa: E402
import cli_onboard  # noqa: E402
import cli_remote  # noqa: E402
import cli_remoteos_call as rc  # noqa: E402

_VENV = r"""#!/bin/bash
# fake `python3 -m venv DIR`: a pip that installs a fake remoteos-call
[ "$1 $2" = "-m venv" ] || exit 64
echo "venv $3" >> "$CALLS"
mkdir -p "$3/bin"
cat > "$3/bin/pip" <<'PIP'
#!/bin/bash
echo "pip $*" >> "$CALLS"
[ -z "${PIP_READS:-}" ] || cat > /dev/null
[ -z "${PIP_SLOW:-}" ] || sleep 1
[ "${PIP_FAIL:-0}" = 0 ] || { echo "ERROR: no network" >&2; exit 1; }
d=$(dirname "$0")
printf '#!/bin/bash\necho "remoteos-call, version 9"\n' > "$d/remoteos-call"
[ -z "${BROKEN:-}" ] || printf '#!/bin/bash\nexit 1\n' > "$d/remoteos-call"
chmod 755 "$d/remoteos-call"
PIP
chmod 755 "$3/bin/pip"
"""


class TestScript(unittest.TestCase):

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / "usr/local/bin").mkdir(parents=True)
        (self.root / "opt").mkdir()
        self.fake = self.root / "fake"
        self.fake.mkdir()
        (self.fake / "python3").write_text(_VENV)
        (self.fake / "python3").chmod(0o755)
        self.calls = self.root / "calls"
        self.link = self.root / "usr/local/bin/remoteos-call"

    def apply(self, commit=None, **env):
        script = rc.render_script(root=str(self.root), commit=commit or rc.COMMIT)
        return subprocess.run(["bash", "-s"], input=script, text=True, capture_output=True, timeout=60,
                              env=dict({"PATH": "%s:/usr/bin:/bin" % self.fake,
                                        "CALLS": str(self.calls), "HOME": str(self.root)}, **env))

    def read_calls(self):
        return self.calls.read_text() if self.calls.exists() else ""

    def test_installs_the_pinned_commit_once(self):
        r = self.apply()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("remoteos-call, version 9", r.stdout)
        self.assertIn("remoteos-mcp@" + rc.COMMIT, self.read_calls())
        self.assertEqual(os.readlink(self.link),
                         "%s/opt/remoteos-call/%s/bin/remoteos-call" % (self.root, rc.COMMIT[:12]))
        before = self.read_calls()
        r = self.apply()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.read_calls(), before, "a second run installs nothing")

    def test_a_failed_install_keeps_the_working_version(self):
        self.assertEqual(self.apply().returncode, 0)
        old = os.readlink(self.link)
        r = self.apply(commit="b" * 40, PIP_FAIL="1")
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(os.readlink(self.link), old)
        self.assertEqual(self.apply(commit="b" * 40).returncode, 0, "the next run repairs it")
        self.assertIn("b" * 12, os.readlink(self.link))

    def test_an_upgrade_keeps_the_previous_version_and_drops_older_ones(self):
        for c in "abc":
            self.assertEqual(self.apply(commit=c * 40).returncode, 0)
        self.assertEqual(sorted(p.name for p in (self.root / "opt/remoteos-call").iterdir()),
                         ["b" * 12, "c" * 12])

    def test_a_foreign_command_is_never_replaced(self):
        self.link.write_text("someone else's\n")
        r = self.apply()
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(self.link.read_text(), "someone else's\n")
        self.assertIn("not managed", r.stderr)

    def test_a_foreign_link_is_never_replaced(self):
        self.link.symlink_to("/opt/other/remoteos-call")
        r = self.apply()
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(os.readlink(self.link), "/opt/other/remoteos-call")

    def test_a_step_that_reads_stdin_cannot_cut_the_script_short(self):
        # the script itself comes on stdin: a pip that reads it ended the run with rc 0
        r = self.apply(PIP_READS="1")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("remoteos-call, version 9", r.stdout)
        self.assertTrue(self.link.is_symlink())

    def test_a_new_version_that_does_not_start_is_never_linked(self):
        self.assertEqual(self.apply().returncode, 0)
        old = os.readlink(self.link)
        self.assertNotEqual(self.apply(commit="b" * 40, BROKEN="1").returncode, 0)
        self.assertEqual(os.readlink(self.link), old)

    def test_a_damaged_version_is_rebuilt_before_the_link_moves(self):
        self.assertEqual(self.apply().returncode, 0)
        good = Path(os.readlink(self.link))
        good.unlink()
        r = self.apply()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(good.exists())

    def test_a_half_made_venv_is_not_reused(self):
        d = self.root / "opt/remoteos-call" / rc.COMMIT[:12]
        d.mkdir(parents=True)
        (d / "junk").write_text("x")
        self.assertEqual(self.apply().returncode, 0)
        self.assertFalse((d / "junk").exists())

    def test_every_account_can_read_it_and_foreign_dirs_stay(self):
        other = self.root / "opt/remoteos-call/notes"
        other.mkdir(parents=True)
        old = os.umask(0o077)
        try:
            for c in "abc":
                self.assertEqual(self.apply(commit=c * 40).returncode, 0)
        finally:
            os.umask(old)
        self.assertEqual((self.root / "opt/remoteos-call" / ("c" * 12)).stat().st_mode & 0o777, 0o755)
        self.assertTrue(other.is_dir())

    def test_two_runs_at_once_install_once(self):
        script = rc.render_script(root=str(self.root))
        env = {"PATH": "%s:/usr/bin:/bin" % self.fake, "CALLS": str(self.calls),
               "HOME": str(self.root), "PIP_SLOW": "1"}
        procs = [subprocess.Popen(["bash", "-s"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE, text=True, env=env) for _ in range(2)]
        for p in procs:
            p.stdin.write(script)
            p.stdin.close()
            p.stdin = None
        for p in procs:
            out, err = p.communicate(timeout=60)
            self.assertEqual(p.returncode, 0, err)
        self.assertEqual(self.read_calls().count("pip "), 1)

    def test_the_commit_is_a_full_sha(self):
        self.assertRegex(rc.COMMIT, r"^[0-9a-f]{40}$")
        with self.assertRaises(ValueError):
            rc.render_script(commit="main")


class TestRootLeg(unittest.TestCase):

    def test_every_box_with_a_project_of_ours_is_covered(self):
        """dev2 holds no project account since varos left (#1187), but presenter and
        codex-bridge still work there in the shared account and use the command."""
        want = {bootstrap.account_spec(a)["host"] for a in bootstrap.SERVICE_ACCOUNTS}
        self.assertNotIn("dev2", want)
        want |= {e["host"] for e in cli_onboard.load_registry() if e["account"] == "newlevel"}
        want &= {h["name"] for h in cli_fleet.DISK_GUARD_ROOT_HOSTS}
        self.assertEqual(want, {"dev1", "dev2", "subdev"})
        self.assertEqual(set(rc.target_hosts()), want)

    OK = SimpleNamespace(returncode=0, stdout="remoteos-call, version 9\n", stderr="")

    def _run(self, result, only=None):
        calls = []

        def run(argv, **kw):
            calls.append((argv, kw))
            if isinstance(result, Exception):
                raise result
            return result
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            failed = rc.provision_root(hosts=cli_fleet.DISK_GUARD_ROOT_HOSTS, run=run, only=only)
        return failed, calls, out.getvalue() + err.getvalue()

    def test_the_script_goes_over_stdin_as_root(self):
        failed, calls, _ = self._run(self.OK)
        self.assertEqual(failed, [])
        self.assertEqual(len(calls), 3)
        for argv, kw in calls:
            self.assertEqual(kw["input"], rc.render_script())
            self.assertIn(argv[-1], ("bash -s", "sudo -n bash -s"))

    def test_one_host_only(self):
        _, calls, _ = self._run(self.OK, only="subdev")
        self.assertEqual(len(calls), 1)
        self.assertIn("root@100.118.174.27", calls[0][0])

    def test_an_unknown_host_fails(self):
        failed, calls, _ = self._run(SimpleNamespace(returncode=0, stdout="", stderr=""), only="mars")
        self.assertEqual(calls, [])
        self.assertEqual([n for n, _ in failed], ["mars"])

    def test_a_failure_is_loud_and_never_raises(self):
        failed, _, text = self._run(SimpleNamespace(returncode=1, stdout="", stderr="no space"))
        self.assertEqual([n for n, _ in failed], ["dev1", "dev2", "subdev"])
        self.assertIn("no space", text)
        failed, _, _ = self._run(OSError("ssh gone"))
        self.assertEqual(len(failed), 3)

    def test_a_silent_success_is_a_failure(self):
        failed, _, text = self._run(SimpleNamespace(returncode=0, stdout="", stderr=""))
        self.assertEqual(len(failed), 3)
        self.assertIn("no version", text)

    def test_push_runs_the_leg(self):
        src = inspect.getsource(cli_remote._apply_root_legs)
        self.assertIn('__import__("cli_remoteos_call").provision_root()', src)
        self.assertIn("REMOTEOS-CALL-ROOT step error (non-fatal)", src)


if __name__ == "__main__":
    unittest.main()
