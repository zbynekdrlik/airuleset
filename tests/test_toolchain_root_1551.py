"""#1551: the host's shared build tools are renewed by every release. Before, only the bootstrap of
an account wrote them, so the nightly Rust timer of 1.1.2 was in git and dev1 stayed at a weekly one."""
import contextlib
import io
import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import cli_toolchain_root as tr  # noqa: E402

HOSTS = [{"name": "dev1", "host": "192.0.2.1", "admin_user": "newlevel", "sudo": True, "identity": "~/.ssh/k"},
         {"name": "dev2", "host": "192.0.2.2", "admin_user": "newlevel", "sudo": True, "identity": "~/.ssh/k"},
         {"name": "subdev", "host": "192.0.2.3", "admin_user": "root", "identity": "~/.ssh/k"}]


class HostLeg(unittest.TestCase):
    def go(self, answer=lambda argv: (0, "ok")):
        calls = []

        def run(argv, **kw):
            calls.append((argv, kw["input"]))
            rc, out = answer(argv)
            return subprocess.CompletedProcess(argv, rc, out, "")
        said = io.StringIO()
        with contextlib.redirect_stdout(said), contextlib.redirect_stderr(said):
            failed = tr.provision_root(hosts=HOSTS, run=run)
        return calls, failed, said.getvalue()

    def test_only_boxes_whose_projects_build_with_the_shared_tools(self):
        calls, failed, _ = self.go()
        self.assertEqual(failed, [])
        self.assertEqual([argv[0] for argv, _ in calls], ["sudo", "ssh"])        # this box, then dev1
        self.assertIn("newlevel@192.0.2.1", calls[1][0])
        self.assertEqual(calls[1][0][-1], "sudo -n bash -s")

    def test_the_script_renews_the_timer_and_the_linker(self):
        script = self.go()[0][1][1]
        self.assertIn("OnCalendar=*-*-* 04:30:00", script)
        self.assertGreater(script.index("x86_64-w64-mingw32-ld"), script.index("OnCalendar"))   # a download may fail
        self.assertEqual(subprocess.run(["bash", "-n"], input=script, text=True, capture_output=True).stderr, "")
        self.assertTrue(script.rstrip().endswith("} < /dev/null"))      # nothing in it can eat the script itself

    def test_a_box_without_shared_rust_is_left_alone(self):
        script = tr.render_host_script(rust_root="/nowhere")
        r = subprocess.run(["bash", "-s"], input=script, text=True, capture_output=True, env={"PATH": "/usr/bin:/bin"})
        self.assertEqual((r.returncode, r.stdout.strip()), (0, "no shared Rust on this box"))

    def test_one_box_that_fails_is_said_and_does_not_stop_the_other(self):
        calls, failed, said = self.go(lambda argv: (1, "boom") if argv[0] == "sudo" else (0, "ok"))
        self.assertEqual(len(calls), 2)
        self.assertEqual([name for name, _ in failed], ["controller"])
        self.assertIn("boom", said)

    def test_no_real_box_under_a_test(self):
        with contextlib.redirect_stdout(io.StringIO()), mock.patch.dict(os.environ, {"PYTEST_CURRENT_TEST": "x"}), \
                mock.patch.object(tr.subprocess, "run", side_effect=AssertionError("a real box")):
            self.assertEqual(tr.provision_root(), [])


if __name__ == "__main__":
    unittest.main()
