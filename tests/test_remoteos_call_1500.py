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
[ "${PIP_FAIL:-0}" = 0 ] || { echo "ERROR: no network" >&2; exit 1; }
d=$(dirname "$0")
printf '#!/bin/bash\necho "remoteos-call, version 9"\n' > "$d/remoteos-call"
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

    def test_the_commit_is_a_full_sha(self):
        self.assertRegex(rc.COMMIT, r"^[0-9a-f]{40}$")
        with self.assertRaises(ValueError):
            rc.render_script(commit="main")


class TestRootLeg(unittest.TestCase):

    def test_every_box_with_a_project_account_is_covered(self):
        want = {bootstrap.account_spec(a)["host"] for a in bootstrap.SERVICE_ACCOUNTS}
        want &= {h["name"] for h in cli_fleet.DISK_GUARD_ROOT_HOSTS}
        self.assertEqual(want, {"dev1", "dev2", "subdev"})
        self.assertEqual(set(rc.target_hosts()), want)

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
        failed, calls, _ = self._run(SimpleNamespace(returncode=0, stdout="ok", stderr=""))
        self.assertEqual(failed, [])
        self.assertEqual(len(calls), 3)
        for argv, kw in calls:
            self.assertEqual(kw["input"], rc.render_script())
            self.assertIn(argv[-1], ("bash -s", "sudo -n bash -s"))

    def test_one_host_only(self):
        _, calls, _ = self._run(SimpleNamespace(returncode=0, stdout="", stderr=""), only="subdev")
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

    def test_push_runs_the_leg(self):
        src = inspect.getsource(cli_remote._apply_root_legs)
        self.assertIn('__import__("cli_remoteos_call").provision_root()', src)
        self.assertIn("REMOTEOS-CALL-ROOT step error (non-fatal)", src)


class TestFleetRule(unittest.TestCase):

    def test_the_rule_names_the_copy_command(self):
        t = (ROOT / "modules/deploy/mcp-error-handling.md").read_text()
        self.assertIn("remoteos-call", t)
        self.assertIn("put <local> <remote>", t)
        self.assertIn("base64", t)


if __name__ == "__main__":
    unittest.main()
