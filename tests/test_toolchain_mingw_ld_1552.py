"""#1552: since Rust 1.101 a windows-gnu program linked by GNU ld before 2.44 ends at its start.
The toolchain step puts a pinned ld 2.44 in the place of Ubuntu's 2.41, once, and only there."""
import hashlib
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import cli_project_toolchain as tc  # noqa: E402

OLD = "#!/bin/sh\necho 'GNU ld (GNU Binutils) 2.41.90.20240122'\n"
NEW = "#!/bin/sh\necho 'GNU ld (GNU Binutils) 2.44'\n"


class MingwLinker(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="tc-1552-"))
        self.addCleanup(subprocess.run, ["rm", "-rf", str(self.tmp)])
        self.ld, self.opt = self.tmp / "usr/bin/x86_64-w64-mingw32-ld", self.tmp / "opt/mingw-ld"
        self.ld.parent.mkdir(parents=True)
        self.log = self.tmp / "log"
        self.log.write_text("")
        (self.tmp / "deb").write_text("the package")
        self.inside = NEW
        stub = self.tmp / "stub"
        stub.mkdir()
        for name, body in (("curl", 'while [ $# -gt 0 ]; do [ "$1" = -o ] && out=$2; shift; done; cp "$DEB" "$out"'),
                           ("dpkg-deb", 'd="$3/usr/bin"; mkdir -p "$d"; cp "$INSIDE" "$d/x86_64-w64-mingw32-ld"'),
                           ("dpkg-divert", ":")):
            (stub / name).write_text('#!/bin/bash\necho "%s $*" >> "$LOG"\n%s\n' % (name, body))
            (stub / name).chmod(0o755)
        self.env = {"PATH": "%s:/usr/bin:/bin" % stub, "LOG": str(self.log), "DEB": str(self.tmp / "deb"),
                    "INSIDE": str(self.tmp / "inside"), "TMPDIR": str(self.tmp)}

    def put(self, text):
        self.ld.write_text(text)
        self.ld.chmod(0o755)

    def step(self, digest=hashlib.sha256(b"the package").hexdigest()):
        (self.tmp / "inside").write_text(self.inside)
        (self.tmp / "inside").chmod(0o755)
        with mock.patch.object(tc, "MINGW_LD_SHA256", digest):
            script = tc._mingw_ld_lines(str(self.ld), str(self.opt))
        return subprocess.run(["/bin/bash", "-c", "set -euo pipefail\n" + script], text=True, capture_output=True,
                              env=self.env, timeout=60)

    def says(self, path):
        return subprocess.run([str(path)], text=True, capture_output=True).stdout.strip()

    def test_the_old_linker_is_replaced_once_and_kept_beside(self):
        self.put(OLD)
        r = self.step()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(self.says(self.ld).endswith(" 2.44"))
        self.assertTrue(self.says(str(self.ld) + ".ubuntu").endswith("2.41.90.20240122"))
        self.assertIn("dpkg-divert --local --no-rename --divert %s.ubuntu --add %s" % (self.ld, self.ld), self.log.read_text())
        self.log.write_text("")
        r = self.step()
        self.assertEqual((r.returncode, self.log.read_text()), (0, ""))

    def test_a_broken_one_is_repaired(self):
        self.put(OLD)
        self.step()
        for harm in (lambda: (self.opt / "ld").write_text(""), (self.opt / "ld").unlink):
            harm()
            r = self.step()
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertTrue(self.says(self.ld).endswith(" 2.44"))
            self.assertTrue(self.says(str(self.ld) + ".ubuntu").endswith("2.41.90.20240122"))     # still apt's own

    def test_a_newer_one_stays(self):
        self.put(NEW.replace("2.44", "2.47"))
        self.assertEqual((self.step().returncode, self.log.read_text()), (0, ""))
        self.assertFalse(self.ld.is_symlink())

    def test_a_box_without_the_windows_compiler_gets_nothing(self):
        self.assertEqual((self.step().returncode, self.log.read_text()), (0, ""))
        self.assertFalse(os.path.lexists(self.ld))

    def test_a_wrong_package_or_one_that_does_not_run_changes_nothing(self):
        self.put(OLD)
        self.assertNotEqual(self.step(digest="1" * 64).returncode, 0)
        self.inside = "#!/bin/sh\nexit 1\n"
        self.assertNotEqual(self.step().returncode, 0)
        self.assertTrue(self.says(self.ld).endswith("2.41.90.20240122"))
        self.assertNotIn("dpkg-divert", self.log.read_text())

    def test_it_is_part_of_the_toolchain_step(self):
        step = tc.render_system_step({"tools": []})
        self.assertIn("/usr/bin/x86_64-w64-mingw32-ld", step)
        self.assertIn(tc.MINGW_LD_SHA256, step)


if __name__ == "__main__":
    unittest.main()
