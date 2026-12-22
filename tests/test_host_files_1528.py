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

# A box with state: a service runs after `restart`, a value holds after `sysctl -p`.
SYSTEMCTL = """#!/usr/bin/env bash
echo "systemctl $*" >> "$CALLS"
case "$1" in
  is-active) [ -f "$BOX/active" ] ;;
  is-enabled) [ -f "$BOX/enabled" ] ;;
  enable) touch "$BOX/enabled" ;;
  restart) [ -z "${BROKEN:-}" ] && touch "$BOX/active" ;;
esac
"""
SYSCTL = """#!/usr/bin/env bash
echo "sysctl $*" >> "$CALLS"
if [ "$1" = -n ]; then cat "$BOX/value"; elif [ -n "${BROKEN:-}" ]; then exit 1; else echo 7 > "$BOX/value"; fi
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
        for d in ("bin", "box"):
            (self.dir / d).mkdir()
        (self.dir / "box/value").write_text("6\n")
        for name, text in (("systemctl", SYSTEMCTL), ("sysctl", SYSCTL),
                           ("update-initramfs", '#!/bin/sh\necho "update-initramfs $*" >> "$CALLS"\n'
                            '[ -z "$BROKEN" ] && mkdir -p "$BOX/../root/boot" && touch "$BOX/../root/boot/initrd.img"\n')):
            (self.dir / "bin" / name).write_text(text)
            (self.dir / "bin" / name).chmod(0o755)

    def apply(self, **env):
        """(exit code, stderr, calls that change something) of the step and its read-back."""
        calls = self.dir / "calls"
        calls.write_text("")
        script = "\n".join(["set -uo pipefail", dgr.render_install_fn(), hf.build_step("box1", "MARK", str(self.dir / "root")),
                            "fail=0", hf.build_readback("box1"), "exit $fail"])
        p = subprocess.run(["bash", "-c", script], text=True, capture_output=True, timeout=60,
                           env={**os.environ, "PATH": "%s:%s" % (self.dir / "bin", os.environ["PATH"]), "CALLS": str(calls),
                                "BOX": str(self.dir / "box"), **env})
        return p.returncode, p.stderr, [c for c in calls.read_text().splitlines() if " -n " not in c and " is-" not in c]

    def test_the_files_arrive_as_they_are_and_only_once(self):
        rc, err, calls = self.apply()
        self.assertEqual((rc, err), (0, ""))
        for path, text in hf.tree("box1"):
            self.assertEqual((self.dir / "root" / path[1:]).read_text(), text)
        self.assertEqual(calls, ["sysctl -p %s/root/etc/sysctl.d/90-x.conf" % self.dir, "update-initramfs -u", "systemctl daemon-reload",
                                 "systemctl enable a.service", "systemctl restart a.service"])
        self.assertEqual(self.apply(), (0, "", []))

    def test_what_failed_once_is_applied_by_the_next_push(self):
        for _ in range(2):
            rc, err, _calls = self.apply(BROKEN="1")
            self.assertEqual(rc, 1)
            self.assertIn("a.service is not active", err)
            self.assertIn("net.x.max is not 7", err)
        self.assertEqual(self.apply()[:2], (0, ""))
        self.assertEqual(self.apply(), (0, "", []))

    def test_what_drifted_is_put_back(self):
        self.apply()
        box = self.dir / "box"
        (box / "value").write_text("6\n")
        self.assertEqual(self.apply(), (0, "", ["sysctl -p %s/root/etc/sysctl.d/90-x.conf" % self.dir]))
        for gone in ("active", "enabled"):
            (box / gone).unlink()
            rc, err, calls = self.apply()
            self.assertEqual((rc, err, calls[-1]), (0, "", "systemctl restart a.service"), gone)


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
