"""#1506 (dev1, 22.12.2026): 467 GB of Cargo targets, most of it copies of the same test programs, one per
version bump. The cap pass keeps the newest KEEP_COPIES of each program and settings. It counts, because
a window of days failed: after a weekend one ``cargo check`` made the whole last build "old" (review).
Beyond the count a copy goes when nothing read it for 36 hours, and on a full disk with no Cargo running
once it is 36 hours old. The owner: "nemaju odmazavat
pod rukami"."""
import json
import os
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from tests.test_target_cap_1318 import NOW, _Home, _age, _target
from tests.test_target_cap_cargo_1318 import _cargo_env
from watchdog import disk_guard as dg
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


class Copies(_Home):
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

    def test_the_four_newest_stay_in_both_layouts(self):
        for old in (False, True):
            fps = [copy(self.p, i, (10 - i) * DAY, pkg="p%d" % old, old_layout=old) for i in range(10)]
            row, _ = self.run_target(BIG)
            self.assertEqual((self.left(fps), row["state"]), ([6, 7, 8, 9], "reduced"))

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


class Reach(unittest.TestCase):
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
        back = hours * HOUR * 10 ** 9
        for root, dirs, files in os.walk(self.root, topdown=False):
            for p in (os.path.join(root, n) for n in files + dirs):
                st = os.stat(p, follow_symlinks=False)
                os.utime(p, ns=(st.st_atime_ns - back, st.st_mtime_ns - back), follow_symlinks=False)

    def cap_pass(self):
        """One pass now; how many units it removed."""
        notes = []
        with mock.patch.object(tc, "COPIES_FROM_GB", 0):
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
