"""#1472 (dev1, 11.12.2026): `/tmp/pytest-of-<user>` is pytest's basetemp ROOT, a
container of per-run dirs. The tmp-test rung aged the container by its newest file,
so one test run a day kept every older run: 9.9 G of 15 runs on newlevel@dev1, row
`too recent (0.0d < 1.00d)`. Each run dir is now its own candidate; the container
never is, and the run `pytest-current` points at stays."""
import os
import tempfile
import time
import unittest
from pathlib import Path

import watchdog.disk_guard as dg

DAY = 86400


def _run(root, name, age_days, now, size=4096):
    d = root / name
    (d / "test_x0").mkdir(parents=True)
    f = d / "test_x0" / "blob.bin"
    f.write_bytes(b"x" * size)
    t = now - age_days * DAY
    os.utime(f, (t, t))
    return d


class TestPytestRuns(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.tmp = Path(t.name)
        self.root = self.tmp / "pytest-of-someone"
        self.root.mkdir()
        self.now = time.time()

    def rows(self):
        return dg.discover_stale_tmp_test_dirs(tmp_dir=str(self.tmp), now=self.now,
                                               min_age_days=1, uid=os.getuid())

    def candidates(self):
        return sorted(r["path"] for r in self.rows() if r.get("reason") is None)

    def test_old_run_is_a_candidate_while_a_fresh_run_exists(self):
        old = _run(self.root, "pytest-10", 3, self.now)
        _run(self.root, "pytest-11", 0, self.now)
        self.assertEqual(self.candidates(), [str(old)])

    def test_the_container_is_never_a_candidate(self):
        _run(self.root, "pytest-10", 5, self.now)
        _run(self.root, "pytest-11", 5, self.now)
        self.assertNotIn(str(self.root), self.candidates())
        self.assertEqual(len(self.candidates()), 2)

    def test_old_run_has_its_bytes(self):
        old = _run(self.root, "pytest-10", 3, self.now, size=10000)
        row = [r for r in self.rows() if r["path"] == str(old)][0]
        self.assertGreaterEqual(row["bytes"], 10000)

    def test_pytest_current_target_is_kept_even_when_old(self):
        old = _run(self.root, "pytest-10", 3, self.now)
        newest = _run(self.root, "pytest-11", 3, self.now)
        os.symlink(str(newest), str(self.root / "pytest-current"))
        self.assertEqual(self.candidates(), [str(old)])

    def test_garbage_dirs_are_runs_too(self):
        g = _run(self.root, "garbage-1234", 4, self.now)
        self.assertEqual(self.candidates(), [str(g)])

    def test_symlink_child_is_never_a_candidate(self):
        outside = _run(self.tmp, "elsewhere", 3, self.now)
        os.symlink(str(outside), str(self.root / "pytest-9"))
        self.assertEqual(self.candidates(), [])

    def test_run_with_a_live_lock_pid_is_kept(self):
        # review: an older overlapping session is not the pytest-current target
        live = _run(self.root, "pytest-10", 3, self.now)
        (live / ".lock").write_text(str(os.getpid()))
        dead = _run(self.root, "pytest-11", 3, self.now)
        (dead / ".lock").write_text("999999999")
        for f in (live / ".lock", dead / ".lock"):
            os.utime(f, (self.now - 3 * DAY, self.now - 3 * DAY))
        self.assertEqual(self.candidates(), [str(dead)])

    def test_foreign_root_is_not_expanded(self):
        # review round 2: asserted on the generator, the run-level uid check hid it
        _run(self.root, "pytest-10", 3, self.now)
        self.assertEqual(list(dg._tmp_test_entries(self.tmp, os.getuid() + 1)), [self.root])

    def test_symlinked_root_is_not_expanded(self):
        real = self.tmp / "real-root"
        _run(real, "pytest-10", 3, self.now)
        link = self.tmp / "pytest-of-other"
        os.symlink(str(real), str(link))
        self.assertNotIn(str(real / "pytest-10"), self.candidates())
        self.assertIn(link, list(dg._tmp_test_entries(self.tmp, os.getuid())))

    def test_vanished_root_keeps_the_other_prefixes(self):
        from unittest import mock
        _run(self.root, "pytest-10", 3, self.now)
        jest = _run(self.tmp, "jest_old", 3, self.now)
        real = os.lstat

        def gone(p, *a, **k):
            if str(p) == str(self.root):
                raise FileNotFoundError(2, "gone")
            return real(p, *a, **k)
        with mock.patch.object(dg.os, "lstat", gone):
            self.assertEqual(self.candidates(), [str(jest)])

    def test_unreadable_root_keeps_the_other_prefixes(self):
        # review: an error in one root must not drop the whole rung
        from unittest import mock
        _run(self.root, "pytest-10", 3, self.now)
        jest = _run(self.tmp, "jest_old", 3, self.now)
        real = Path.iterdir

        def boom(p):
            if p == self.root:
                raise PermissionError(13, "denied")
            return real(p)
        with mock.patch.object(Path, "iterdir", boom):
            cands = self.candidates()
        self.assertEqual(cands, [str(jest)])

    def test_fresh_run_reads_too_recent(self):
        fresh = _run(self.root, "pytest-11", 0, self.now)
        row = [r for r in self.rows() if r["path"] == str(fresh)][0]
        self.assertIn("too recent", row["reason"])

    def test_other_prefixes_stay_whole(self):
        jest = self.tmp / "jest_abc"
        jest.mkdir()
        f = jest / "cache"
        f.write_text("x")
        t = self.now - 3 * DAY
        os.utime(f, (t, t))
        self.assertIn(str(jest), self.candidates())


class TestSparseSize(unittest.TestCase):
    """#1472 live read on dev1: pytest runs hold sparse files, and `_dir_stats` summed
    `st_size`, so three runs read 17 TB each. A delete frees allocated bytes only."""

    def test_sparse_file_counts_its_allocated_bytes(self):
        from cli_target_purge import _dir_stats
        with tempfile.TemporaryDirectory() as t:
            with open(os.path.join(t, "sparse.img"), "wb") as f:
                f.truncate(1 << 40)          # 1 TiB apparent, ~0 allocated
            with open(os.path.join(t, "small.txt"), "w") as f:
                f.write("x" * 10)
            total, _ = _dir_stats(t)
        self.assertLess(total, 1 << 20)
        self.assertGreaterEqual(total, 10)

    def test_scratch_use_stat_counts_allocated_bytes_too(self):
        # review: scratch rows were ranked against _dir_stats rows by apparent size
        from cli_scratch_use import scratch_use_stat
        with tempfile.TemporaryDirectory() as t:
            sp = os.path.join(t, "sparse.img")
            with open(sp, "wb") as f:
                f.truncate(1 << 40)
            self.assertLess(scratch_use_stat(t)[0], 1 << 20)
            self.assertLess(scratch_use_stat(sp)[0], 1 << 20)

if __name__ == "__main__":
    unittest.main()
