"""#1611: what no Cargo of an account used for 3 days goes from its library sources, by Cargo's own
record and under Cargo's own locks (dev1, 30.12.2026: 30 versions of dstack in one account)."""
import contextlib
import fcntl
import io
import os
import shutil
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from watchdog import disk_guard_cargo_cache as cc
from watchdog import disk_guard_target_cap as tc

NOW = 1_800_000_000
DAY = 86400
TABLES = """
CREATE TABLE registry_index (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT UNIQUE NOT NULL, timestamp INTEGER NOT NULL);
CREATE TABLE registry_src (registry_id INTEGER NOT NULL, name TEXT NOT NULL, size INTEGER, timestamp INTEGER NOT NULL,
  PRIMARY KEY (registry_id, name));
CREATE TABLE git_db (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT UNIQUE NOT NULL, timestamp INTEGER NOT NULL);
CREATE TABLE git_checkout (git_id INTEGER NOT NULL, name TEXT UNIQUE NOT NULL, size INTEGER, timestamp INTEGER NOT NULL,
  PRIMARY KEY (git_id, name));
INSERT INTO registry_index VALUES (1, 'index.crates.io-1', 0);
INSERT INTO git_db VALUES (1, 'dstack-1', 0), (2, 'vstack-1', 0);
"""


class _Cargo(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.home = d.name
        self.cargo = Path(d.name) / ".cargo"
        self.cargo.mkdir()
        self.notes = []
        with sqlite3.connect(self.cargo / ".global-cache") as c:
            c.executescript(TABLES)
        c.close()

    def entry(self, table, name, days, repo=1):
        kind, parents = {"registry_src": ("registry/src", ["index.crates.io-1"]),
                         "git_checkout": ("git/checkouts", ["dstack-1", "vstack-1"])}[table]
        p = self.cargo / kind / parents[repo - 1] / name
        (p / "src").mkdir(parents=True)
        (p / "src" / "lib.rs").write_text("x" * 1000)
        with sqlite3.connect(self.cargo / ".global-cache") as c:
            c.execute("INSERT INTO %s VALUES (?, ?, 1000, ?)" % table, (repo, name, NOW - days * DAY))
        c.close()
        return p

    def clean(self, pct=87, busy=lambda: False):
        self.err = io.StringIO()
        with mock.patch.object(cc, "_level_pct", return_value=pct), contextlib.redirect_stderr(self.err):
            return cc.clean(self.home, NOW, lambda *a: self.notes.append(a), busy)

    def left(self):
        """What stands in Cargo's folder beside its record and its locks."""
        return sorted(str(p.relative_to(self.cargo)) for p in self.cargo.rglob("*")
                      if p.is_file() and p.parent != self.cargo)


class WhatGoes(_Cargo):
    def test_unused_for_three_days_goes_the_rest_stays(self):
        old = [self.entry("registry_src", "serde-1.0.1", 4), self.entry("git_checkout", "aaaaaaa", 4)]
        new = [self.entry("registry_src", "serde-1.0.2", 2), self.entry("git_checkout", "bbbbbbb", 2)]
        self.assertEqual(self.clean(), 2000)
        self.assertEqual([p.exists() for p in old + new], [False, False, True, True])
        self.assertEqual(len(self.left()), 2)                     # nothing is left lying aside
        self.assertEqual([len(list((self.cargo / k).iterdir())) for k in ("registry", "git")], [1, 1])
        (action, path, nbytes, why), = self.notes
        self.assertEqual((action, path, nbytes), ("CARGO-CACHE", str(self.cargo), 2000))
        self.assertIn("2 not used for 3 days", why)

    def test_the_checkout_used_last_of_each_repository_stays_however_old(self):
        """mediabox's Python tests open it by its path, without a Cargo."""
        gone = [self.entry("git_checkout", "aaaaaaa", 60), self.entry("git_checkout", "ccccccc", 50, repo=2)]
        kept = [self.entry("git_checkout", "bbbbbbb", 40), self.entry("git_checkout", "ddddddd", 30, repo=2)]
        self.clean()
        self.assertEqual([p.exists() for p in gone + kept], [False, False, True, True])

    def test_what_a_deleted_copy_is_made_of_stays(self):
        self.entry("registry_src", "serde-1.0.1", 40)
        self.entry("git_checkout", "aaaaaaa", 40)
        self.entry("git_checkout", "bbbbbbb", 1)
        for rel in ("registry/cache/index.crates.io-1/serde-1.0.1.crate", "git/db/dstack-1/HEAD"):
            p = self.cargo / rel
            p.parent.mkdir(parents=True)
            p.write_text("x")
        self.clean()
        self.assertEqual(self.left(), ["git/checkouts/dstack-1/bbbbbbb/src/lib.rs", "git/db/dstack-1/HEAD",
                                       "registry/cache/index.crates.io-1/serde-1.0.1.crate"])

    def test_below_the_drain_level_everything_stays(self):
        p = self.entry("registry_src", "serde-1.0.1", 40)
        self.assertEqual(self.clean(pct=79), 0)
        self.assertTrue(p.exists())
        self.clean(pct=80)
        self.assertFalse(p.exists())

    def test_an_entry_already_gone_is_no_fault(self):
        p = self.entry("registry_src", "serde-1.0.1", 40)
        (p / "src" / "lib.rs").unlink()
        (p / "src").rmdir()
        p.rmdir()
        self.assertEqual((self.clean(), self.notes, self.err.getvalue()), (0, [], ""))

    def test_the_last_checkout_on_the_disk_counts_not_the_last_in_the_record(self):
        only, newer = self.entry("git_checkout", "aaaaaaa", 60), self.entry("git_checkout", "bbbbbbb", 40)
        shutil.rmtree(newer)
        self.clean()
        self.assertTrue(only.exists())

    def test_the_level_is_the_guards_own_with_its_inodes(self):
        with mock.patch("watchdog.disk_guard.os.statvfs", return_value=mock.Mock(
                f_blocks=100, f_bfree=90, f_bavail=90, f_files=100, f_ffree=15)):
            self.assertEqual(cc._level_pct(self.home), 85)

    def test_a_long_deletion_stops_in_time_and_the_next_run_goes_on(self):
        """The unit is killed at UNIT_MAX_S, and a killed run would not say what it deleted."""
        for n in range(3):
            self.entry("registry_src", "serde-1.0.%d" % n, 40)
        clock = iter([0, 1, cc.DELETE_S + 1])
        with mock.patch.object(cc.time, "monotonic", lambda: next(clock)):
            self.assertEqual(self.clean(), 1000)
        self.assertEqual((self.clean(), self.left()), (2000, []))
        self.assertEqual([n[2] for n in self.notes], [1000, 2000])
        self.assertLessEqual(tc.CHILD_MAX_S + cc.DELETE_S + 30, tc.UNIT_MAX_S)

    def test_what_a_killed_run_left_aside_goes_with_the_next_at_any_level(self):
        for kind in ("registry", "git"):               # where Cargo and the backup do not look
            aside = self.cargo / kind / cc.ASIDE / "7"
            aside.mkdir(parents=True)
            (aside / "lib.rs").write_text("x")
        self.assertEqual(self.clean(pct=10), 2)
        self.assertEqual((self.left(), list(self.cargo.glob("*/*"))), ([], []))

    def test_a_folder_that_cannot_go_does_not_stop_the_rest(self):
        """A root build once wrote there; reviewed 30.12.2026: the step then never got past it again."""
        first, inner = self.entry("registry_src", "aaa-1.0.0", 40), self.entry("registry_src", "bbb-1.0.0", 40)
        last = self.entry("registry_src", "ccc-1.0.0", 40)
        rename, remove = os.rename, cc.cs._remove

        def no_rename(a, b):
            if a.endswith("aaa-1.0.0"):
                raise PermissionError(13, "not yours", a)
            rename(a, b)
            if a.endswith("bbb-1.0.0"):
                self.stuck = b

        def no_remove(path):
            if path == self.stuck:
                raise PermissionError(13, "not yours", path)
            return remove(path)
        with mock.patch.object(cc.os, "rename", no_rename), mock.patch.object(cc.cs, "_remove", no_remove):
            self.assertEqual(self.clean(), 1000)
            again = self.entry("registry_src", "ddd-1.0.0", 40)
            self.assertEqual(self.clean(), 1000)
        self.assertEqual([p.exists() for p in (first, inner, last, again)], [True, False, False, False])
        self.assertIn("cannot move", self.err.getvalue())
        self.assertIn("cannot delete", self.err.getvalue())


class WhatStaysSafe(_Cargo):
    def lock(self, name, how):
        f = open(self.cargo / name, "w")
        self.addCleanup(f.close)
        fcntl.flock(f, how)

    def test_a_running_build_keeps_everything(self):
        p = self.entry("registry_src", "serde-1.0.1", 40)
        self.lock(".package-cache-mutate", fcntl.LOCK_SH)         # what `cargo build` holds
        self.assertEqual((self.clean(), p.exists(), self.notes), (0, True, []))

    def test_a_running_download_keeps_everything(self):
        p = self.entry("registry_src", "serde-1.0.1", 40)
        self.lock(".package-cache", fcntl.LOCK_EX)
        self.assertEqual((self.clean(), p.exists(), self.notes), (0, True, []))

    def test_a_cargo_between_its_two_locks_keeps_everything(self):
        """It has resolved, holds no lock for a moment and has not written down yet what it uses. Asked
        with the locks held: a Cargo that starts later waits for them."""
        p = self.entry("registry_src", "serde-1.0.1", 40)

        def busy():
            with open(self.cargo / ".package-cache", "w") as f, self.assertRaises(BlockingIOError):
                fcntl.flock(f, fcntl.LOCK_SH | fcntl.LOCK_NB)
            return True
        self.assertEqual((self.clean(busy=busy), p.exists(), self.notes), (0, True, []))

    def test_what_a_cargo_used_since_the_first_look_stays(self):
        p, idle = self.entry("registry_src", "serde-1.0.1", 40), self.entry("registry_src", "syn-1.0.0", 40)

        def busy():
            with sqlite3.connect(self.cargo / ".global-cache") as c:
                c.execute("UPDATE registry_src SET timestamp = ? WHERE name = 'serde-1.0.1'", (NOW,))
            c.close()
            return False
        self.clean(busy=busy)
        self.assertEqual((p.exists(), idle.exists()), (True, False))

    def test_nothing_goes_when_nobody_can_say_what_is_in_use(self):
        p = self.entry("registry_src", "serde-1.0.1", 40)
        with mock.patch.object(cc.cs, "_snapshot", return_value=None):
            self.assertEqual((self.clean(), p.exists()), (0, True))
        self.assertIn("/proc", self.err.getvalue())

    def test_no_lock_is_held_while_it_deletes(self):
        self.entry("registry_src", "serde-1.0.1", 40)
        seen = []
        real = shutil.rmtree

        def rmtree(path, *a, **k):
            for name in (".package-cache-mutate", ".package-cache"):
                with open(self.cargo / name, "w") as f:
                    fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)     # a build may start now
            seen.append(path)
            return real(path, *a, **k)
        with mock.patch.object(shutil, "rmtree", rmtree):
            self.clean()
        self.assertEqual(len(seen), 1)

    def test_a_copy_some_process_reads_stays(self):
        used, idle = self.entry("registry_src", "serde-1.0.1", 40), self.entry("registry_src", "syn-1.0.0", 40)
        with open(used / "src" / "lib.rs"):
            self.clean()
        self.assertEqual((used.exists(), idle.exists()), (True, False))

    def test_a_link_and_a_name_that_leads_out_are_left_alone(self):
        outside = Path(self.home) / "mine"
        outside.mkdir()
        (outside / "f").write_text("x")
        src = self.cargo / "registry/src/index.crates.io-1"
        src.mkdir(parents=True)
        (src / "linked-1.0.0").symlink_to(outside)
        with sqlite3.connect(self.cargo / ".global-cache") as c:
            for name in ("linked-1.0.0", "../../../../mine", "", "."):
                c.execute("INSERT INTO registry_src VALUES (1, ?, 1, 0)", (name,))
        c.close()
        self.clean()
        self.assertTrue((outside / "f").exists())
        self.assertTrue((src / "linked-1.0.0").is_symlink())
        self.assertEqual(self.err.getvalue(), "")                 # not even tried
        self.assertTrue(src.is_dir())

    def test_a_folder_behind_a_link_stays_another_account_may_build_from_it(self):
        for depth in ("registry", "registry/src", "registry/src/index.crates.io-1"):
            with self.subTest(depth):
                self.setUp()
                p = self.entry("registry_src", "serde-1.0.1", 40)
                gone = self.entry("git_checkout", "aaaaaaa", 40)
                self.entry("git_checkout", "bbbbbbb", 30)
                shared = Path(self.home) / "shared"
                (self.cargo / depth).rename(shared)
                (self.cargo / depth).symlink_to(shared)
                self.clean()
                self.assertEqual((p.exists(), gone.exists()), (True, False))

    def test_a_cargo_folder_that_is_a_link_itself_is_the_accounts_own(self):
        p = self.entry("registry_src", "serde-1.0.1", 40)
        self.cargo.rename(Path(self.home) / "volume")
        self.cargo.symlink_to(Path(self.home) / "volume")
        self.clean()
        self.assertFalse(p.exists())

    def test_a_record_of_another_shape_changes_nothing_and_is_said(self):
        p = self.entry("registry_src", "serde-1.0.1", 40)
        with sqlite3.connect(self.cargo / ".global-cache") as c:
            c.execute("ALTER TABLE registry_src RENAME COLUMN timestamp TO last_use")
        c.close()
        self.assertEqual((self.clean(), p.exists(), self.notes), (0, True, []))
        self.assertIn("record of the last use", self.err.getvalue())

    def test_an_account_without_cargo_costs_nothing(self):
        (self.cargo / ".global-cache").unlink()
        self.assertEqual((self.clean(), self.notes, os.listdir(self.cargo)), (0, [], []))


class PartOfTheRun(unittest.TestCase):
    def test_the_detached_run_calls_it_after_the_targets_and_writes_its_line(self):
        with tempfile.TemporaryDirectory() as home:
            order = []

            def clean(h, now, note, busy):
                self.assertIs(busy, tc.cargo_running)
                order.append("sources")
                note("CARGO-CACHE", h + "/.cargo", 5, "2 not used for 3 days")
            with mock.patch.object(tc, "enforce", lambda *a, **k: (order.append("targets") or [], [])), \
                    mock.patch.object(tc.cargo_cache, "clean", clean), mock.patch.object(tc.os, "geteuid", lambda: 1000):
                out = tc.run_detached(home, NOW)
            self.assertEqual(order, ["targets", "sources"])
            self.assertEqual(len(out), 1)
            self.assertIn("CARGO-CACHE", (Path(home) / ("." + "claude") / "disk-guard" / "disk-guard.log").read_text())


if __name__ == "__main__":
    unittest.main()
