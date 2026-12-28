"""#1506 (dev1, 22.12.2026): 467 GB of Cargo targets, most of it copies of the same test programs, one per
version bump. The cap pass keeps the newest KEEP_COPIES of each program and settings. It counts, because
a window of days failed: after a weekend one ``cargo check`` made the whole last build "old" (review).
Beyond the count a copy goes when nothing read it for 36 hours, and on a full disk with no Cargo running
once it is 36 hours old: younger ones may be started without Cargo at any moment (review, 23.12.). The
compiler's incremental folders are nobody's to start, so on a full disk only their number counts. The
owner: "nemaju odmazavat pod rukami"."""
import fcntl
import json
import os
import shutil
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from tests.test_target_cap_1318 import NOW, _Home, _age, _inc, _target
from tests.test_target_cap_cargo_1318 import _cargo_env
from watchdog import disk_guard as dg
from watchdog import disk_guard_cargo_sweep as cs
from watchdog import disk_guard_stale_build as sb
from watchdog import disk_guard_target_cap as tc

HOUR, DAY, BIG = 3600, 86400, 1 << 40
_REAL_CARGO_RUNNING = tc.cargo_running
BUILD, TEST = 11, 22                            # Cargo's `profile` hash differs per mode


def copy(profile, i, built_s, pkg="app", mode=BUILD, read_s=None, old_layout=False, settings=True,
         other=()):
    """Copy number ``i`` of one program, built ``built_s`` ago and last read ``read_s`` ago."""
    h = "%016x" % (i + (mode << 32))
    unit = profile / "build" / pkg / h
    fp = profile / ".fingerprint" / ("%s-%s" % (pkg, h)) if old_layout else unit / "fingerprint"
    out = profile / "deps" / ("lib%s-%s.rlib" % (pkg, h)) if old_layout else unit / "out" / "bin"
    fp.mkdir(parents=True)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(b"x" * 1000)
    data = {"path": 7, "features": "[]", "profile": mode, "target": 1, "config": 2,
            "compile_kind": 0, "rustflags": [], "rustc": i, **dict(other)}
    (fp / "bin-app.json").write_text(json.dumps(data if settings else {"path": 7}))
    (fp / "bin-app").write_text(h)
    (fp / "invoked.timestamp").write_text("")
    _age(fp, built_s)
    if read_s is not None:
        os.utime(fp / "bin-app", (NOW - read_s, NOW - built_s))
    return fp


class _Full(_Home):
    """A target of any size on a disk over 85 %, while a Cargo of the account runs."""
    def setUp(self):
        super().setUp()
        floor = mock.patch.object(tc, "COPIES_FROM_GB", 0)
        floor.start()
        self.addCleanup(floor.stop)
        self.running = [True]                    # what each look for a running Cargo sees; the last repeats
        look = mock.patch.object(tc, "cargo_running", side_effect=lambda: self.running.pop(0)
                                 if len(self.running) > 1 else self.running[0])
        look.start()
        self.addCleanup(look.stop)
        self.look(quiet=3 * HOUR)
        full = mock.patch.object(tc, "disk_full", return_value=True)
        self.full = full.start()
        self.addCleanup(full.stop)

    def look(self, quiet, polled=60):
        """What the polls noted: no Cargo for ``quiet`` seconds, last look ``polled`` ago."""
        p = Path(tc._quiet_path(str(self.home)))
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps({"since": NOW - quiet, "polled": NOW - polled}))

    def run_target(self, cap, rec=None, dry_run=False):
        rec = {} if rec is None else rec
        return tc.enforce_target(str(self.t), cap, NOW, rec, self.note, dry_run=dry_run,
                                 quiet=tc.cargo_quiet(self.home, NOW)), rec

    def left(self, fps):
        return [i for i, fp in enumerate(fps) if fp.exists()]


class Copies(_Full):
    def test_the_four_newest_stay_in_both_layouts(self):
        for old in (False, True):
            fps = [copy(self.p, i, (10 - i) * DAY, pkg="p%d" % old, old_layout=old) for i in range(10)]
            row, _ = self.run_target(BIG)
            self.assertEqual((self.left(fps), row["state"]), ([6, 7, 8, 9], "reduced"))

    def test_a_build_among_the_work_products_is_measured_and_never_cleaned(self):
        """wall-songs, 23.12.2026: 39 GB of Cargo output there, and nobody told the session."""
        there = Path(self.home) / ".claude" / "work-products" / "event" / "wt" / "target-next"
        shutil.copytree(self.t, there)
        theirs = [copy(there / "debug", i, (10 - i) * DAY) for i in range(10)]
        ours = [copy(self.p, i, (10 - i) * DAY) for i in range(10)]
        rows, lines = tc.enforce(self.home, NOW, cap=BIG)
        self.assertEqual({r["path"]: r["state"] for r in rows}, {str(self.t): "reduced", str(there): "ok"})
        self.assertEqual((self.left(ours), self.left(theirs)), ([6, 7, 8, 9], list(range(10))))
        self.assertFalse([ln for ln in lines if "work-products" in ln[1]])
        self.assertGreater(tc.load_state(self.home)["targets"][str(there)]["bytes"], 10000)     # the note reads it
        with mock.patch.object(tc, "target_size", side_effect=tc.Cut):      # no time left: tried again, no crash
            rows, _ = tc.enforce(self.home, NOW + DAY, cap=BIG)
        self.assertEqual([r["state"] for r in rows], ["reducing", "reducing"])
        self.assertGreater(tc.load_state(self.home)["targets"][str(there)]["bytes"], 10000)

    def test_after_a_long_rest_one_command_takes_nothing(self):
        fps = [copy(self.p, i, 100 * DAY - i) for i in range(4)]
        self.run_target(BIG)
        copy(self.p, 99, 0)
        self.run_target(BIG)
        self.assertEqual(self.left(fps), [0, 1, 2, 3])

    def test_check_test_and_build_each_keep_their_own(self):
        b = [copy(self.p, i, (20 - i) * DAY) for i in range(5)]
        t = [copy(self.p, i, (10 - i) * DAY, mode=TEST) for i in range(4)]
        self.run_target(BIG)
        self.assertEqual((self.left(b), self.left(t)), ([1, 2, 3, 4], [0, 1, 2, 3]))

    def test_every_setting_cargo_keeps_apart_is_its_own_program(self):
        for n, key in enumerate(tc._SETTINGS):
            pkg = "s%d" % n
            a = [copy(self.p, i, (20 - i) * DAY, pkg=pkg) for i in range(3)]
            b = [copy(self.p, i + 50, (10 - i) * DAY, pkg=pkg, other={key: "else"}) for i in range(3)]
            self.run_target(BIG)
            self.assertEqual((len(self.left(a)), len(self.left(b))), (3, 3), key)

    def test_a_day_of_version_bumps_is_kept_till_it_settles(self):
        fps = [copy(self.p, 0, 9 * DAY)] + [copy(self.p, i, (11 - i) * HOUR) for i in range(1, 10)]
        self.run_target(BIG)
        self.assertEqual(len(self.left(fps)), 10)

    def test_a_copy_read_or_built_in_the_last_36_hours_stays(self):
        """relatime hides a read for a day at most, so 36 h without one proves 12 h of rest (dev1,
        22.12.2026: at 3 days nothing went while 35 GB of such copies filled the disk).
        review 2: seven crates tested one by one keep seven live copies of what they share, and
        a return to an old version compiles nothing, so the build time alone says "old"."""
        fps = [copy(self.p, i, (20 - i) * DAY, read_s=u) for i, u in
               enumerate((DAY, 35 * HOUR, 37 * HOUR, 9 * DAY))]
        fps += [copy(self.p, 10 + i, (34 - i) * HOUR) for i in range(6)]
        self.run_target(BIG)
        self.assertEqual(self.left(fps), [0, 1, 4, 5, 6, 7, 8, 9])

    def _read_an_hour_ago(self):
        """obs, 22.12.2026: 3091 copies back to November, all read in one minute by a search over
        the tree the evening before, so not one counted as old."""
        return [copy(self.p, i, (20 - i) * DAY, read_s=HOUR) for i in range(8)]

    def test_a_program_of_this_night_stays_on_a_full_disk_too(self):
        """review: `cargo test --no-run` prints its programs and a script starts them later, or one
        test program again and again; no Cargo runs then and the disk notes no second read."""
        fps, self.running = [copy(self.p, i, (300 - 20 * i) * 60) for i in range(15)], [False]
        self.run_target(BIG)
        self.assertEqual(len(self.left(fps)), 15)

    def test_a_copy_found_in_use_an_hour_ago_is_not_planned_again(self):
        fps = [copy(self.p, i, (20 - i) * DAY) for i in range(6)]
        key = os.path.relpath(fps[0].parent, self.t)
        self.run_target(BIG, rec={"kept": {key: NOW - HOUR}})
        self.assertEqual(self.left(fps), [0, 2, 3, 4, 5])

    def test_a_search_over_the_tree_keeps_nothing_while_no_cargo_runs(self):
        fps = self._read_an_hour_ago() + [copy(self.p, 20 + i, (30 - i) * HOUR, read_s=HOUR) for i in range(5)]
        self.running = [False]
        row, _ = self.run_target(BIG)
        # the four newest, the one younger than 36 h; all reads look alike, so any two more
        left = self.left(fps)
        self.assertEqual((left[-5:], len(left) <= 7, row["state"]), ([8, 9, 10, 11, 12], True, "reduced"))

    def test_a_read_counts_until_two_hours_without_cargo(self):
        """A script that starts the built programs itself has no Cargo process (review)."""
        fps, self.running = self._read_an_hour_ago(), [False]
        for quiet, polled in ((HOUR, 60), (3 * HOUR, HOUR)):      # too short; nobody looked for an hour
            self.look(quiet, polled)
            self.run_target(BIG)
            self.assertEqual(len(self.left(fps)), 8)

    def test_every_poll_notes_whether_cargo_runs(self):
        home, self.running = str(self.home), [False]
        os.unlink(tc._quiet_path(home))
        self.assertFalse(tc.cargo_quiet(home, NOW))
        for i in range(0, 121):
            tc.note_cargo(home, NOW + 60 * i)
        self.assertTrue(tc.cargo_quiet(home, NOW + 7200))
        self.running = [True]
        tc.note_cargo(home, NOW + 7260)
        self.running = [False]
        tc.note_cargo(home, NOW + 7320)
        self.assertFalse(tc.cargo_quiet(home, NOW + 7320))        # it starts again

    def test_the_poll_does_the_noting_on_a_full_disk_only(self):
        home, self.running = str(self.home), [False]
        tc.save_state(home, dict(tc.load_state(home), list=[str(self.t)], listed=NOW))
        for full in (False, True):
            self.look(quiet=3 * HOUR)
            self.full.return_value = full
            logs = []
            tc.run_pass(home, NOW + 30, False, logs, is_root=False, launch_fn=lambda h: (True, ""))
            self.assertEqual((tc._quiet(home)[1], logs), (NOW + 30 if full else NOW - 60, []))

    def test_the_two_last_used_stay_whatever_their_age(self):
        """A project went back to version 2 and used it an hour ago (review): "the last working
        state is never deleted"."""
        for running in ([True], [False]):
            fps = [copy(self.p, i, (20 - i) * DAY, pkg="w%d" % len(running) + str(running[0])[0],
                        read_s=HOUR if i == 2 else (18 - i) * DAY) for i in range(10)]
            self.running = running
            self.run_target(BIG)
            self.assertIn(2, self.left(fps))

    def test_a_read_still_counts_while_the_disk_has_room(self):
        """A return to an old version then compiles nothing."""
        fps, self.running, self.full.return_value = self._read_an_hour_ago(), [False], False
        self.run_target(BIG)
        self.assertEqual(len(self.left(fps)), 8)

    def test_a_cargo_that_started_since_the_plan_keeps_them(self):
        """`cargo test` frees the build lock before it runs the programs it built."""
        fps = self._read_an_hour_ago()
        self.running = [False, True]
        _row, rec = self.run_target(BIG)
        self.assertEqual((len(self.left(fps)), rec.get("kept")), (8, {}))   # tried again next pass

    def test_a_running_cargo_is_seen_by_its_name_and_account(self):
        tc.cargo_running.side_effect = None
        proc = Path(self.enterContext(tempfile.TemporaryDirectory()))
        real = _REAL_CARGO_RUNNING
        self.assertFalse(real(proc))
        (proc / "self").mkdir()
        for pid, comm in (("10", "bash"), ("11", "rustc")):
            (proc / pid).mkdir()
            (proc / pid / "comm").write_text(comm + "\n")
        self.assertFalse(real(proc))
        (proc / "12").mkdir()
        (proc / "12" / "comm").write_text("cargo-nextest\n")
        self.assertTrue(real(proc))
        with mock.patch.object(tc, "_owner", lambda st: 1000):   # the suite may run as root
            self.assertFalse(real(proc, uid=1001))               # another account's build
        with mock.patch.object(tc, "_owner", lambda st: 0):
            self.assertTrue(real(proc))                          # root builds in anyone's tree
        self.assertTrue(real(proc / "missing"))                  # unreadable: assume it runs

    def test_a_rebuilt_copy_goes_once_it_was_left_alone_for_two_weeks(self):
        fps = [copy(self.p, i, (40 - 9 * i) * DAY) for i in range(2)] + \
              [copy(self.p, 10 + i, (9 - i) * DAY) for i in range(5)]
        keys = {os.path.relpath(f.parent, self.t): NOW for f in fps[:3]}
        copies = [copy(self.p, 30, 13 * DAY)]
        keys[os.path.relpath(copies[0].parent, self.t)] = NOW
        self.run_target(BIG, rec={"protected": keys})
        self.assertEqual((self.left(fps), self.left(copies)), ([2, 3, 4, 5, 6], [0]))

    def test_an_old_unit_named_twice_is_not_counted(self):
        fps = [copy(self.p, i, (10 - i) * DAY, old_layout=True) for i in range(6)]
        for i in range(6):
            (self.p / ".fingerprint" / ("other-%016x" % (i + (BUILD << 32)))).mkdir()
        self.run_target(BIG)
        self.assertEqual(len(self.left(fps)), 6)

    def test_a_held_lock_is_reported_and_noted_once_a_day(self):
        for i in range(10):
            copy(self.p, i, (20 - i) * DAY)
        with mock.patch.object(tc, "_hold_build_locks", return_value=None):
            row, rec = self.run_target(BIG)
            self.assertEqual((row["state"], row["retry"]), ("reducing", True))
            for n in range(12):
                tc._settle(rec, dict(row), str(self.t), BIG, NOW + n * 600, self.note)
        self.assertEqual([a[0] for a in self.lines], ["CAP-SKIP"])

    def test_copies_that_bring_it_under_the_cap_are_enough(self):
        for i in range(10):
            copy(self.p, i, (20 - i) * DAY)
        size = tc.target_size(str(self.t))
        row, _ = self.run_target(size - 100)
        self.assertEqual(row["state"], "reduced")
        self.assertGreater(row["bytes"], 0.3 * size)

    def test_over_the_cap_check_and_build_keep_their_own_newest(self):
        b, t = copy(self.p, 1, 5 * DAY), copy(self.p, 2, 0, mode=TEST)
        self.run_target(1)
        self.assertEqual((b.exists(), t.exists()), (True, True))

    def test_unknown_settings_a_rebuilt_copy_and_a_running_one_stay(self):
        plain = [copy(self.p, i, (10 - i) * DAY, pkg="plain", settings=False) for i in range(6)]
        fps = [copy(self.p, i, (10 - i) * DAY) for i in range(7)]
        key = os.path.relpath(fps[0].parent, self.t)
        running = str(fps[1].parent / "out" / "bin")
        with mock.patch("watchdog.disk_guard_cargo_sweep._snapshot", return_value=(
                frozenset({running}), frozenset({str(fps[1].parent)}))):
            self.run_target(BIG, rec={"protected": {key: NOW}})
        self.assertEqual((len(self.left(plain)), self.left(fps)), (6, [0, 1, 3, 4, 5, 6]))

    def test_a_small_target_is_left_alone(self):
        fps = [copy(self.p, i, (10 - i) * DAY) for i in range(10)]
        with mock.patch.object(tc, "COPIES_FROM_GB", 1):
            row, _ = self.run_target(BIG)
        self.assertEqual((len(self.left(fps)), row["state"]), (10, "ok"))


class Incremental(_Full):
    """The compiler's own cache: a new hash starts a new folder (vswitcher, 23.12.2026: 1,241 in
    four hours, two thirds of them written once and never used again)."""

    def folders(self, crate, ages, profile=None):
        return [_inc(profile or self.p, crate, "id%02d" % i, int(a * HOUR)) for i, a in enumerate(ages)]

    def test_beyond_the_four_newest_a_folder_goes_two_hours_after_its_last_compile(self):
        a = self.folders("app", (9, 8, 3, 2.5, 1.5, 1, 0.5, 0.1))
        b = self.folders("dep", (9, 8, 7))
        row, rec = self.run_target(BIG)
        self.assertEqual((self.left(a), self.left(b), row["state"]), ([4, 5, 6, 7], [0, 1, 2], "reduced"))
        self.assertEqual(len(rec["removed"]), 4)
        self.assertEqual([ln[1] for ln in self.lines], [str(d) for d in a[:4]])     # a cut pass took the oldest
        self.full.assert_called_with(str(self.t))                                   # the disk it lies on

    def test_everything_compiled_in_the_last_two_hours_stays(self):
        a = self.folders("app", (1.9, 1.8, 1.5, 1.2, 1, 0.5, 0.3, 0.1))
        self.run_target(BIG)
        self.assertEqual(self.left(a), list(range(8)))

    def test_a_resting_project_keeps_its_last_two_hours_of_work(self):
        a = self.folders("app", (60, 51.5, 51, 50.8, 50.5, 50.2, 50.1, 50))
        self.run_target(BIG)
        self.assertEqual(self.left(a), [1, 2, 3, 4, 5, 6, 7])

    def test_two_versions_of_every_program_with_that_name_stay(self):
        """review: ``cargo build``, ``check`` and ``test`` and the same test name in each package
        share one crate name, so four folders were less than one version."""
        for n in range(3):
            fp = copy(self.p, n, HOUR, pkg="pkg%d" % n)
            (fp / "bin-app").rename(fp / "test-integration-test-all")
            (fp / "bin-app.json").rename(fp / "test-integration-test-all.json")
        a = self.folders("all", (9, 8, 7, 6, 5, 4, 3, 0.1))
        b = self.folders("ll", (9, 8, 7, 6, 5, 4, 3, 0.1))       # not the name of those programs
        rel = self.t / "release"
        rel.mkdir()
        (rel / ".cargo-lock").write_text("")
        c = self.folders("all", (9, 8, 7, 6, 5, 4, 3, 0.1), rel)  # nor are they in this profile
        self.run_target(BIG)
        self.assertEqual((self.left(a), self.left(b), self.left(c)),
                         ([2, 3, 4, 5, 6, 7], [4, 5, 6, 7], [4, 5, 6, 7]))

    def test_a_crate_nobody_compiles_now_keeps_its_own_last_two_hours(self):
        a = self.folders("base", (30, 29.5, 29, 28.9, 28.8, 28.7, 28.6))
        self.folders("app", (3, 0.1))
        self.run_target(BIG)
        self.assertEqual(self.left(a), [0, 1, 2, 3, 4, 5, 6])

    def test_each_profile_counts_for_itself(self):
        rel = self.t / "release"
        rel.mkdir()
        (rel / ".cargo-lock").write_text("")
        a = self.folders("app", (30, 29, 28.9, 28.8, 28.7, 28.6), rel)
        self.folders("app", (3, 0.1))
        self.run_target(BIG)
        self.assertEqual(self.left(a), [0, 1, 2, 3, 4, 5])

    def test_a_disk_with_room_keeps_them(self):
        self.full.return_value = False
        a = self.folders("app", (9, 8, 7, 6, 5, 4, 3, 0.1))
        self.run_target(BIG)
        self.assertEqual(len(self.left(a)), 8)

    def test_a_running_cargo_keeps_none_but_a_compiler_that_works_in_it_does(self):
        """Nobody but the compiler reads them, and it holds a lock beside its session."""
        a = self.folders("app", (9, 8, 7, 6, 1, 0.5, 0.2, 0.1))
        lock = a[1] / "s-ho6vk0ecw7-1m39yxn.lock"
        lock.write_text("")
        _age(a[1], 8 * HOUR)
        with open(lock) as f:
            fcntl.flock(f, fcntl.LOCK_EX)
            self.run_target(BIG)
        self.assertEqual(self.left(a), [1, 4, 5, 6, 7])

    def test_a_search_over_the_tree_does_not_make_them_look_used(self):
        a = self.folders("app", (9, 8, 7, 6, 1, 0.5, 0.2, 0.1))
        for d in a:
            f = d / "s-ho6vk0ecw7-1m39yxn-abc" / "query-cache.bin"
            os.utime(f, (NOW - 60, f.stat().st_mtime))
        self.run_target(BIG)
        self.assertEqual(self.left(a), [4, 5, 6, 7])

    def test_a_folder_that_came_back_stays(self):
        a = self.folders("app", (9, 8, 7, 6, 1, 0.5, 0.2, 0.1))
        key = os.path.relpath(a[2], self.t)
        self.run_target(BIG, rec={"removed": {key: NOW - DAY}})
        self.assertEqual(self.left(a), [2, 4, 5, 6, 7])

    def test_the_sessions_lose_their_locks_first(self):
        """A pass killed half way left a session the compiler crashed on (review, real rustc)."""
        ages = (9, 8, 7, 6, 1, 0.5, 0.2, 0.1)
        a = self.folders("app", ages)
        for d, hours in zip(a, ages):
            (d / "s-ho6vk0ecw7-1m39yxn.lock").write_text("")
            _age(d, int(hours * HOUR))
        with mock.patch.object(cs.shutil, "rmtree", side_effect=OSError(4, "killed")):
            self.run_target(BIG)
        self.assertEqual([len(list(d.glob("*.lock"))) for d in a], [0, 0, 0, 0, 1, 1, 1, 1])
        self.run_target(BIG)                     # what the kill left is still the oldest, not the newest
        self.assertEqual(self.left(a), [4, 5, 6, 7])

    def test_the_rungs_for_idle_and_for_old_targets_do_the_same(self):
        lock = self.folders("app", (80,))[0] / "s-ho6vk0ecw7-1m39yxn.lock"
        for cls, path in ((sb.INCREMENTAL_CLS, self.p / "incremental"), (sb.CLS, self.t)):
            lock.write_text("")
            _age(self.t, 40 * DAY)
            seen = []
            got = sb.reclaim({"cls": cls}, str(path), NOW, 5, lambda p: seen.append((p, lock.exists())))
            self.assertEqual((got, seen), (5, [(str(path), False)]), cls)

    def test_a_removed_folder_is_remembered_for_a_week(self):
        """vswitcher makes a thousand a day, and every poll reads the memory (review)."""
        rec = {"removed": {"debug/incremental/a-1": NOW - 6 * DAY, "debug/incremental/a-2": NOW - 8 * DAY,
                           "debug/build/a/00": NOW - 80 * DAY, "debug/build/a/01": NOW - 91 * DAY}}
        self.run_target(BIG, rec=rec)
        self.assertEqual(sorted(rec["removed"]), ["debug/build/a/00", "debug/incremental/a-1"])


class Reach(unittest.TestCase):
    def test_a_link_back_to_the_claude_folder_is_not_walked_again(self):
        """Two of them inside the work products and the walk had no end (review)."""
        with tempfile.TemporaryDirectory() as home:
            t = _target(home)
            wt = Path(home) / ".claude" / "work-products" / "event"
            for name in ("a", "b"):
                (wt / name).mkdir(parents=True)
                (wt / name / ".claude").symlink_to(Path(home) / ".claude")
            t.rename(wt / "target")
            self.assertEqual(sb._cargo_targets(home, any_name=True), [str(wt / "target")])

    def test_a_folder_made_before_cargo_came_is_named_too(self):
        """wall-songs, 24.12.2026: 48 GB in `target-next` without a tag in its root, a target triple with `tmp`."""
        with tempfile.TemporaryDirectory() as home:
            there = Path(home) / ".claude" / "work-products" / "event" / "target-next"
            there.parent.mkdir(parents=True)
            _target(home).rename(there)
            (there / "CACHEDIR.TAG").unlink()
            (there / ".rustc_info.json").write_text('{"rustc_fingerprint": 5}')
            triple = there / "x86_64-pc-windows-gnu"
            (triple / "release").mkdir(parents=True)
            (triple / "release" / ".cargo-lock").write_text("")
            (triple / "tmp").mkdir()
            self.assertEqual(sb._cargo_targets(home, any_name=True), [str(there)])
            self.assertEqual(sb._cargo_targets(home), [])
            (there / "keep").mkdir()
            self.assertEqual(sb._cargo_targets(home, any_name=True), [])

    def test_a_build_folder_that_holds_something_else_is_not_named(self):
        """The note asks for its deletion, and with it what somebody saved in there would go (review)."""
        with tempfile.TemporaryDirectory() as home:
            there = Path(home) / ".claude" / "work-products" / "target"
            t = _target(home)
            there.parent.mkdir(parents=True)
            t.rename(there)
            for tool in ("wasm-bindgen", "wasm-opt"):       # Trunk's, as in wall-songs' 33 GB
                (there / tool / "debug").mkdir(parents=True)
            self.assertEqual(sb._cargo_targets(home, any_name=True), [str(there)])
            (there / "notes.md").write_text("mine")
            self.assertEqual(sb._cargo_targets(home, any_name=True), [])

    def test_work_products_behind_a_link_are_not_cleaned_either(self):
        with tempfile.TemporaryDirectory() as home:
            self.enterContext(mock.patch.dict(os.environ, HOME=home))
            t = _target(home)
            for i in range(10):
                copy(t / "debug", i, (10 - i) * DAY)
            (Path(home) / ".claude").mkdir()
            (Path(home) / ".claude" / "work-products").symlink_to(t.parent)
            with mock.patch.object(tc, "disk_full", return_value=True), \
                    mock.patch.object(tc, "enforce_target") as clean:
                rows, _ = tc.enforce(home, NOW, cap=BIG)
            self.assertEqual([(r["path"], r["state"]) for r in rows], [(str(t), "ok")])
            clean.assert_not_called()

    def test_the_scratchpads_of_the_account_are_under_the_limit_too(self):
        """songplayer, 23.12.2026: three Cargo folders in one session's scratchpad, 47.5 GB."""
        with tempfile.TemporaryDirectory() as home, tempfile.TemporaryDirectory() as scratch:
            self.enterContext(mock.patch.dict(os.environ, HOME=home))
            pad = Path(scratch) / "s" / "044983251074" / "scratchpad"
            other = pad / "target-357"
            pad.mkdir(parents=True)
            _target(home).rename(other)
            with mock.patch.object(tc, "_scratch_roots", return_value=[scratch]) as roots:
                self.assertEqual(tc._targets(home, NOW, {"targets": {}}, False), [str(other)])
                roots.assert_called_once_with(None)              # the account's own ones
                self.assertEqual(tc._targets(str(pad / "none"), NOW, {}, True), [])   # another home
                (other / "notes.md").write_text("mine")          # not only Cargo's: left alone
                self.assertEqual(tc._targets(home, NOW, {}, True), [])

    def test_a_target_under_another_name_is_for_the_cap_pass_only(self):
        with tempfile.TemporaryDirectory() as home:
            t = _target(home)
            other = Path(home) / "ci-target" / "ci"
            other.parent.mkdir()
            t.rename(other)
            self.assertEqual(sb._cargo_targets(home), [])
            self.assertEqual(sb._cargo_targets(home, any_name=True), [str(other)])
            (other / "debug" / ".cargo-lock").unlink()
            self.assertEqual(sb._cargo_targets(home, any_name=True), [])

    def test_the_cap_pass_asks_for_every_name(self):
        with tempfile.TemporaryDirectory() as home:
            other = Path(home) / "ci-target"
            _target(home).rename(other)
            self.assertEqual(tc._targets(home, NOW, {}, True), [str(other)])

    def test_a_target_in_the_cache_folder_is_under_the_cap_too(self):
        """vswitcher, 28.12.2026: `~/.cache/vsw-build80` held 52 GB, no rule saw it (#1611)."""
        with tempfile.TemporaryDirectory() as home:
            other = Path(home) / ".cache" / "vsw-build80"
            self.assertEqual(tc._targets(home, NOW, {}, True), [])       # no cache folder at all
            other.parent.mkdir()
            _target(home).rename(other)
            (other.parent / "ms-playwright" / "deep").mkdir(parents=True)
            (other.parent / "link").symlink_to(other)
            self.assertEqual(tc._targets(home, NOW, {}, True), [str(other)])
            self.assertEqual(sb._cargo_targets(home), [])                # whole folders go nowhere from here
            (other / "debug" / ".cargo-lock").unlink()                   # not proven to be Cargo's
            self.assertEqual(tc._targets(home, NOW, {}, True), [])

    def test_a_cache_folder_that_links_into_the_home_counts_once(self):
        with tempfile.TemporaryDirectory() as home:
            other = Path(home) / "big" / "vsw-build80"
            other.parent.mkdir()
            _target(home).rename(other)
            (Path(home) / ".cache").symlink_to(other.parent)
            self.assertEqual(tc._targets(home, NOW, {}, True), [str(other)])

    def test_an_unreadable_cache_folder_hides_no_other_target(self):
        with tempfile.TemporaryDirectory() as home:
            mine = _target(home)
            (Path(home) / ".cache").write_text("not a folder")
            self.assertEqual(tc._targets(home, NOW, {}, True), [str(mine)])

    def test_a_disk_is_full_over_85_percent_of_what_the_account_can_use(self):
        """``df``'s own percentage, on the disk of that target."""
        for used, avail, full in ((850, 150, False), (851, 149, True), (950, 50, True), (100, 900, False)):
            fs = mock.Mock(f_blocks=1050, f_bfree=1050 - used, f_bavail=avail)
            with mock.patch.object(tc.os, "statvfs", return_value=fs) as ask:
                self.assertIs(tc.disk_full("/somewhere/target"), full, used)
            ask.assert_called_once_with("/somewhere/target")

    def test_no_rung_sweeps_single_units_by_time_any_more(self):
        names = [n for n, _f in dg._default_planners("/nonexistent", NOW)]
        self.assertIn("stale-build", names)
        self.assertNotIn("stale-target-artifacts", names)


class RealCargo(unittest.TestCase):
    """The pass against a workspace that real Cargo built through seven versions."""
    CMDS = (("build",), ("check",), ("test", "--no-run"), ("test", "--no-run", "-p", "dep"))

    def setUp(self):
        self.cargo, self.env = _cargo_env()
        if self.cargo is None:
            self.fail("cargo not found (PATH or /opt/rust): this test needs a real Cargo")
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        room = mock.patch.object(tc, "disk_full", return_value=False)
        room.start()
        self.addCleanup(room.stop)
        self.root = Path(tmp.name) / "ws"
        for d in ("dep/src", "app/src", "app/tests"):
            (self.root / d).mkdir(parents=True)
        (self.root / "Cargo.toml").write_text('[workspace]\nmembers = ["app", "dep"]\nresolver = "2"\n')
        (self.root / "dep/src/lib.rs").write_text(
            "#[cfg(feature = \"x\")] pub fn x() {}\npub fn d() -> u8 { 1 }\n#[test] fn t() { assert_eq!(d(), 1) }\n")
        (self.root / "app/src/main.rs").write_text("fn main() { dep::x(); println!(\"{}\", dep::d()) }\n")
        (self.root / "app/tests/it.rs").write_text("#[test] fn it() { assert_eq!(dep::d(), 1) }\n")
        self.env["CARGO_HOME"] = str(Path(tmp.name) / "cargo-home")
        self.rec = {}

    def version(self, n):
        (self.root / "dep/Cargo.toml").write_text(
            '[package]\nname = "dep"\nversion = "0.1.%d"\nedition = "2021"\n[features]\nx = []\n' % n)
        (self.root / "app/Cargo.toml").write_text(
            '[package]\nname = "app"\nversion = "0.1.%d"\nedition = "2021"\n'
            '[dependencies]\ndep = { path = "../dep", features = ["x"] }\n' % n)

    def later(self, hours):
        """Time passes: every file of the project and its target gets that much older."""
        back = int(hours * HOUR) * 10 ** 9
        for root, dirs, files in os.walk(self.root, topdown=False):
            for p in (os.path.join(root, n) for n in files + dirs):
                st = os.stat(p, follow_symlinks=False)
                os.utime(p, ns=(st.st_atime_ns - back, st.st_mtime_ns - back), follow_symlinks=False)

    def cap_pass(self, full=False):
        """One pass now; how many units it removed."""
        notes = []
        with mock.patch.object(tc, "COPIES_FROM_GB", 0), mock.patch.object(tc, "disk_full", return_value=full):
            tc.enforce_target(str(self.root / "target"), BIG, time.time(), self.rec,
                              lambda *a: notes.append(a))
        return len([a for a in notes if a[0] == "CAP-REMOVE"])

    def compiled(self, cmds=CMDS):
        """The packages Cargo compiles again over the usual commands."""
        out = []
        for cmd in cmds:
            r = subprocess.run([self.cargo, *cmd, "--offline"], cwd=self.root, env=self.env,
                               capture_output=True, text=True, timeout=300)
            self.assertEqual(r.returncode, 0, r.stderr)
            out += [ln.strip() for ln in r.stderr.splitlines() if "Compiling" in ln or "Checking" in ln]
        return out

    def test_old_versions_go_and_the_current_and_previous_one_stay_fresh(self):
        for n in range(7):
            self.version(n)
            self.assertTrue(self.compiled())
            self.later(1)
        self.assertEqual(self.cap_pass(), 0)                  # all of it is from today
        self.later(80)                                        # a long weekend
        self.assertEqual(self.compiled((("check",),)), [])    # one command, then the pass
        self.assertGreater(self.cap_pass(), 10)
        self.assertEqual(self.compiled(), [])
        self.version(5)
        self.assertEqual(self.compiled(), [])

    def night(self, versions=8):
        """Version bumps every half hour; the incremental folders before the pass."""
        self.env["CARGO_INCREMENTAL"] = "1"
        for n in range(versions):
            self.version(n)
            self.compiled()
            self.later(0.5)
        return {d.name for d in (self.root / "target/debug/incremental").iterdir()}

    def test_a_night_of_bumps_on_a_full_disk_costs_folders_and_no_program(self):
        before, inc = self.night(), self.root / "target/debug/incremental"
        self.assertEqual(self.cap_pass(), 0)                  # a disk with room
        self.assertGreater(self.cap_pass(full=True), 5)
        self.assertLess(len(list(inc.iterdir())), len(before))
        for n in (7, 6, 0):                                   # nothing is compiled again, not even the oldest
            self.version(n)
            self.assertEqual(self.compiled(), [])
        (self.root / "dep/src/lib.rs").write_text("pub fn x() {}\npub fn d() -> u8 { 1 }\n")
        self.assertTrue(self.compiled())                      # an edit of it compiles without its folders

    def test_a_pass_killed_inside_a_folder_leaves_nothing_the_compiler_fails_on(self):
        self.night(5)
        real = shutil.rmtree

        def killed(path, *a, **k):
            """What a kill leaves at the worst moment: the dependency graph without the rest."""
            if "/incremental/" not in str(path):
                return real(path, *a, **k)
            for f in Path(path).glob("*/*"):
                if f.name != "dep-graph.bin":
                    f.unlink()
            raise OSError(4, "killed")
        with mock.patch.object(cs.shutil, "rmtree", side_effect=killed), \
                mock.patch.object(tc, "KEEP_COPIES", 0), mock.patch.object(tc, "SETTLED_S", -HOUR), \
                mock.patch.object(tc, "KEEP_VERSIONS", 0):
            self.cap_pass(full=True)
        (self.root / "dep/src/lib.rs").write_text(
            "#[cfg(feature = \"x\")] pub fn x() {}\npub fn d() -> u8 { 1 + 0 }\npub fn e() -> u8 { 2 }\n")
        self.assertTrue(self.compiled())

    def test_no_incremental_folder_of_the_only_version_goes(self):
        self.env["CARGO_INCREMENTAL"] = "1"
        names = ["c%d" % i for i in range(5)]
        for n in names:
            (self.root / n / "src").mkdir(parents=True)
            (self.root / n / "tests").mkdir()
            (self.root / n / "Cargo.toml").write_text(
                '[package]\nname = "%s"\nversion = "0.1.0"\nedition = "2021"\n' % n)
            (self.root / n / "src/lib.rs").write_text("pub fn f() -> u8 { 1 }\n#[test] fn t() {}\n")
            (self.root / n / "tests/all.rs").write_text("#[test] fn a() {}\n")
        (self.root / "Cargo.toml").write_text(
            '[workspace]\nmembers = [%s]\nresolver = "2"\n' % ", ".join('"%s"' % n for n in names))
        self.compiled((("build",), ("check", "--all-targets"), ("test", "--no-run")))
        inc = self.root / "target/debug/incremental"
        before = {d.name for d in inc.iterdir()}
        self.assertGreaterEqual(len([d for d in before if d.startswith("all-")]), 10)
        self.later(3)
        (self.root / "c0/src/lib.rs").write_text("pub fn f() -> u8 { 2 }\n#[test] fn t() {}\n")
        self.compiled((("test", "--no-run", "-p", "c0"),))
        self.assertEqual(self.cap_pass(full=True), 0)
        self.assertEqual({d.name for d in inc.iterdir()} & before, before)

    def test_a_return_to_an_old_version_is_not_taken_from_under_the_work(self):
        for n in range(6):
            self.version(n)
            self.compiled()
            self.later(24)
        self.version(0)
        subprocess.run(["grep", "-rq", "no such text", str(self.root / "target")], check=False)
        self.assertEqual(self.compiled(), [])       # review 3: relatime hides these reads after a search
        self.cap_pass()
        self.assertEqual(self.compiled(), [])

    def test_crates_tested_one_by_one_are_never_built_twice(self):
        """Six crates ask ``base`` for a different feature each, so ``mid`` has six live copies."""
        names = ["c%d" % i for i in range(6)]
        feats = "".join("f%d = []\n" % i for i in range(6))
        for name, deps in [("base", ""), ("mid", 'base = { path = "../base" }\n')] + [
                (n, 'mid = { path = "../mid" }\nbase = { path = "../base", features = ["f%s"] }\n' % n[1])
                for n in names]:
            (self.root / name / "src").mkdir(parents=True)
            (self.root / name / "src/lib.rs").write_text("#[test] fn t() {}\n")
            (self.root / name / "Cargo.toml").write_text(
                '[package]\nname = "%s"\nversion = "0.1.0"\nedition = "2021"\n[dependencies]\n%s%s' % (
                    name, deps, "[features]\n" + feats if name == "base" else ""))
        (self.root / "Cargo.toml").write_text(
            '[workspace]\nmembers = ["base", "mid", %s]\nresolver = "2"\n' % ", ".join('"%s"' % n for n in names))
        cmds = [("test", "--no-run", "-p", n) for n in names]
        self.assertTrue(self.compiled(cmds))
        for _day in range(5):
            self.later(24)
            self.assertEqual(self.compiled(cmds), [])
            self.assertEqual(self.cap_pass(), 0)


if __name__ == "__main__":
    unittest.main()
