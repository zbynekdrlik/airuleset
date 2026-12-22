"""#1528/#1529: a box's own files are declared in `host-files/<name>/` and applied by the root step."""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import cli_disk_guard_root as dgr  # noqa: E402
import cli_host_autorecover as har  # noqa: E402
import cli_host_files as hf  # noqa: E402

SYSTEMCTL = """#!/usr/bin/env bash
echo "systemctl $*" >> "$CALLS"
[ "$1" = is-active ] && [ -n "${INACTIVE:-}" ] && exit 3
exit 0
"""
SYSCTL = """#!/usr/bin/env bash
echo "sysctl $*" >> "$CALLS"
[ "$1" = -n ] && echo "${VALUE:-7}"
exit 0
"""


class Apply(unittest.TestCase):
    def setUp(self):
        self.dir = Path(self.enterContext(tempfile.TemporaryDirectory()))
        box = self.dir / "tree/box1/etc"
        for rel, text in (("systemd/system/a.service", "[Service]\nExecStart=/bin/true\n"),
                          ("sysctl.d/90-x.conf", "# why\nnet.x.max = 7\n"),
                          ("modprobe.d/x.conf", "options a b=1 $HOME `id`\n")):
            (box / rel).parent.mkdir(parents=True)
            (box / rel).write_text(text)
        self.enterContext(mock.patch.object(hf, "ROOT_DIR", self.dir / "tree"))
        (self.dir / "bin").mkdir()
        for name, text in (("systemctl", SYSTEMCTL), ("sysctl", SYSCTL)):
            (self.dir / "bin" / name).write_text(text)
            (self.dir / "bin" / name).chmod(0o755)

    def apply(self, **env):
        """(exit code, stderr, calls that change something) of the step and its read-back."""
        calls = self.dir / "calls"
        calls.write_text("")
        script = "\n".join(["set -uo pipefail", dgr.render_install_fn(), hf.build_step("box1", "MARK", str(self.dir / "root")),
                            "fail=0", hf.build_readback("box1"), "exit $fail"])
        p = subprocess.run(["bash", "-c", script], text=True, capture_output=True, timeout=60,
                           env={**os.environ, "PATH": "%s:%s" % (self.dir / "bin", os.environ["PATH"]), "CALLS": str(calls), **env})
        return p.returncode, p.stderr, [c for c in calls.read_text().splitlines() if " -n " not in c and "is-active" not in c]

    def test_the_files_arrive_as_they_are_and_only_once(self):
        rc, err, calls = self.apply()
        self.assertEqual((rc, err), (0, ""))
        for path, text in hf.tree("box1"):
            self.assertEqual((self.dir / "root" / path[1:]).read_text(), text)
        self.assertEqual(calls, ["sysctl -p %s/root/etc/sysctl.d/90-x.conf" % self.dir, "systemctl daemon-reload",
                                 "systemctl enable a.service", "systemctl restart a.service"])
        self.assertEqual(self.apply(), (0, "", []))

    def test_what_is_not_as_declared_fails_the_push(self):
        self.assertIn("a.service is not active", self.apply(INACTIVE="1")[1])
        rc, err, _ = self.apply(VALUE="6")
        self.assertEqual(rc, 1)
        self.assertIn("net.x.max is not 7", err)


class Declared(unittest.TestCase):
    def test_dev1_gets_its_tree_and_no_other_box(self):
        step = dgr.build_apply_script(autorecover=har.profile_for("dev1"))
        for path, _ in hf.tree("dev1"):
            self.assertIn("_install %s 0644" % path, step)
        self.assertEqual(hf.tree("dev2"), [])
        self.assertIsNone(har.profile_for("dev2"))
        p = subprocess.run(["bash", "-n"], input=step, text=True, capture_output=True, timeout=60)
        self.assertEqual((p.returncode, p.stderr), (0, ""))


if __name__ == "__main__":
    unittest.main()
