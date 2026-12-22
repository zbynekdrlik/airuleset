"""#1318: when the atime of a Cargo unit and Cargo's build lock can be trusted, and which files a
running process maps. The sweep by age these were written for is gone (#1506)."""
import tempfile
import unittest
from pathlib import Path

from watchdog import disk_guard_cargo_sweep as cs

OLD = "0123456789abcdef"


class TestMapsSnapshot(unittest.TestCase):
    def test_maps_paths_are_read_only_when_asked(self):
        import cli_live_snapshot as ls
        with tempfile.TemporaryDirectory() as proc:
            pid = Path(proc) / "42"
            (pid / "fd").mkdir(parents=True)
            (pid / "maps").write_text(
                "7f00-7f01 r--p 00000000 103:02 1 /t/debug/deps/libx-%s.so\n"
                "7f01-7f02 r-xp 00000000 103:02 2 /t/debug/deps/old.so (deleted)\n"
                "7f02-7f03 rw-p 00000000 00:00 0 \n"
                "7ffd-7ffe rw-p 00000000 00:00 0 [stack]\n" % OLD)
            exact, ancestors = ls.live_links(proc, maps=True)
            self.assertEqual(exact, {"/t/debug/deps/libx-%s.so" % OLD})
            self.assertIn("/t/debug", ancestors)
            self.assertEqual(ls.live_links(proc), (frozenset(), frozenset()))


class TestMount(unittest.TestCase):
    """review A+B: the age rule needs atime; Cargo takes no lock on NFS."""

    def refusal(self, line, path="/home/u/devel/app/target"):
        with tempfile.TemporaryDirectory() as td:
            mounts = Path(td) / "mounts"
            mounts.write_text("/dev/sda1 / ext4 rw,relatime 0 0\n" + line)
            return cs.mount_refusal(path, str(mounts))

    def test_a_relatime_mount_is_fine(self):
        self.assertIsNone(self.refusal(""))

    def test_a_noatime_home_is_refused(self):
        self.assertIn("noatime", self.refusal("/dev/sdb1 /home ext4 rw,noatime 0 0\n"))

    def test_an_nfs_home_is_refused(self):
        self.assertIn("nfs4", self.refusal("srv:/h /home nfs4 rw,relatime 0 0\n"))

    def test_the_longest_mount_point_wins(self):
        self.assertIsNone(self.refusal("/dev/sdb1 /home ext4 rw,noatime 0 0\n"
                                       "/dev/sdc1 /home/u ext4 rw,relatime 0 0\n"))
        self.assertIsNone(self.refusal("/dev/sdb1 /ho ext4 rw,noatime 0 0\n"))

    def test_an_unreadable_mount_table_is_refused(self):
        self.assertEqual(cs.mount_refusal("/x", "/nonexistent/mounts"), "mount table unreadable")


if __name__ == "__main__":
    unittest.main()
