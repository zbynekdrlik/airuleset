"""#1611: two kinds of leftovers on dev1 had no rule: what a killed Chromium leaves in /tmp, and crash dumps."""
import subprocess
import tempfile
import unittest
from pathlib import Path

import cli_disk_guard_root as g


class Leftovers(unittest.TestCase):
    def test_what_a_killed_chromium_left_is_emptied_after_two_days(self):
        """47 such folders on dev1, the oldest five days."""
        self.assertIn("\ne /tmp/org.chromium.Chromium.* - - - 2d\n", g.render_tmpfiles())

    def test_systemd_reads_the_file_without_a_complaint(self):
        with tempfile.TemporaryDirectory() as root:
            conf = Path(root) / "etc/tmpfiles.d/x.conf"
            conf.parent.mkdir(parents=True)
            conf.write_text(g.render_tmpfiles())
            fresh = Path(root) / "tmp/org.chromium.Chromium.scoped_dir.a"
            fresh.mkdir(parents=True)
            (fresh / "f").write_text("in use")
            r = subprocess.run(["systemd-tmpfiles", "--clean", "--root=" + root, str(conf)[len(root):]], capture_output=True, text=True)
            self.assertNotRegex(r.stderr, r"x\\.conf")
            self.assertTrue((fresh / "f").exists())

    def test_crash_dumps_have_a_cap(self):
        """Tests that abort on purpose wrote 3.8 GB in a week, up to 494 dumps a day."""
        files = {path: (text, mode) for path, text, mode in g.guard_files()}
        text, mode = files["/etc/systemd/coredump.conf.d/50-airuleset-cap.conf"]
        self.assertEqual(mode, "0644")
        self.assertRegex(text, r"(?m)^\[Coredump\]\nMaxUse=1G$")


if __name__ == "__main__":
    unittest.main()
