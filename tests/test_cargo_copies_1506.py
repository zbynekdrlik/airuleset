"""#1506 (dev1, 22.12.2026): 467 GB of Cargo targets, most of it copies of the same test programs, one per
version bump. The cap pass keeps the newest KEEP_COPIES of each program and settings. It counts, because
time failed twice: after a weekend one ``cargo check`` made the whole last build "old" (review), and a
``grep -r`` made every copy look used (vstack, obs). The owner: "nemaju odmazavat pod rukami"."""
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
BUILD, TEST = 11, 22                            # Cargo's `profile` hash differs per mode


def copy(profile, i, built_s, pkg="app", mode=BUILD, read_s=0, old_layout=False, settings=True):
    """Copy number ``i`` of one program, built ``built_s`` ago and last read ``read_s`` ago."""
    h = "%016x" % (i + (mode << 32))
    unit = profile / "build" / pkg / h
    fp = profile / ".fingerprint" / ("%s-%s" % (pkg, h)) if old_layout else unit / "fingerprint"
    out = profile / "deps" / ("lib%s-%s.rlib" % (pkg, h)) if old_layout else unit / "out" / "bin"
    fp.mkdir(parents=True)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(b"x" * 1000)
    data = {"path": 7, "features": "[]", "profile": mode, "target": 1, "config": 2,
            "compile_kind": 0, "rustflags": [], "rustc": i}
    (fp / "bin-app.json").write_text(json.dumps(data if settings else {"path": 7}))
    (fp / "invoked.timestamp").write_text("")
    _age(fp, built_s)
    for f in fp.iterdir():
        os.utime(f, (NOW - min(read_s, built_s), NOW - built_s))
    return fp


class Copies(_Home):
    def setUp(self):
        super().setUp()
        floor = mock.patch.object(tc, "COPIES_FROM_GB", 0)
        floor.start()
        self.addCleanup(floor.stop)

    def left(self, fps):
        return [i for i, fp in enumerate(fps) if fp.exists()]

    def test_the_four_newest_stay_whatever_a_search_has_read(self):
        for old in (False, True):
            fps = [copy(self.p, i, (10 - i) * DAY, pkg="p%d" % old, old_layout=old) for i in range(10)]
            row, _ = self.run_target(BIG)
            self.assertEqual((self.left(fps), row["state"]), ([6, 7, 8, 9], "reduced"))

    def test_after_a_long_rest_one_command_takes_nothing(self):
        fps = [copy(self.p, i, 100 * DAY - i, read_s=100 * DAY) for i in range(4)]
        self.run_target(BIG)
        copy(self.p, 99, 0)
        self.run_target(BIG)
        self.assertEqual(self.left(fps), [0, 1, 2, 3])

    def test_check_test_and_build_each_keep_their_own(self):
        b = [copy(self.p, i, (20 - i) * DAY) for i in range(5)]
        t = [copy(self.p, i, (10 - i) * DAY, mode=TEST) for i in range(4)]
        self.run_target(BIG)
        self.assertEqual((self.left(b), self.left(t)), ([1, 2, 3, 4], [0, 1, 2, 3]))

    def test_a_day_of_version_bumps_is_kept_till_it_settles(self):
        fps = [copy(self.p, i, (11 - i) * HOUR) for i in range(10)]
        self.run_target(BIG)
        self.assertEqual(len(self.left(fps)), 10)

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
        self.root = Path(tmp.name) / "ws"
        for d in ("dep/src", "app/src", "app/tests"):
            (self.root / d).mkdir(parents=True)
        (self.root / "Cargo.toml").write_text('[workspace]\nmembers = ["app", "dep"]\nresolver = "2"\n')
        (self.root / "dep/src/lib.rs").write_text(
            "#[cfg(feature = \"x\")] pub fn x() {}\npub fn d() -> u8 { 1 }\n#[test] fn t() { assert_eq!(d(), 1) }\n")
        (self.root / "app/src/main.rs").write_text("fn main() { dep::x(); println!(\"{}\", dep::d()) }\n")
        (self.root / "app/tests/it.rs").write_text("#[test] fn it() { assert_eq!(dep::d(), 1) }\n")
        self.env["CARGO_HOME"] = str(Path(tmp.name) / "cargo-home")

    def version(self, n):
        (self.root / "dep/Cargo.toml").write_text(
            '[package]\nname = "dep"\nversion = "0.1.%d"\nedition = "2021"\n[features]\nx = []\n' % n)
        (self.root / "app/Cargo.toml").write_text(
            '[package]\nname = "app"\nversion = "0.1.%d"\nedition = "2021"\n'
            '[dependencies]\ndep = { path = "../dep", features = ["x"] }\n' % n)

    def compiled(self):
        """The packages Cargo compiles again over the four usual commands."""
        out = []
        for cmd in self.CMDS:
            r = subprocess.run([self.cargo, *cmd, "--offline"], cwd=self.root, env=self.env,
                               capture_output=True, text=True, timeout=300)
            self.assertEqual(r.returncode, 0, r.stderr)
            out += [ln.strip() for ln in r.stderr.splitlines() if "Compiling" in ln or "Checking" in ln]
        return out

    def test_the_current_and_the_previous_version_stay_fresh(self):
        for n in range(7):
            self.version(n)
            self.assertTrue(self.compiled())
        notes = []
        with mock.patch.object(tc, "COPIES_FROM_GB", 0):
            for hours in (13, 80):
                tc.enforce_target(str(self.root / "target"), BIG, time.time() + hours * HOUR, {},
                                  lambda *a: notes.append(a))
                self.assertEqual(self.compiled(), [])
        self.assertGreater(len([a for a in notes if a[0] == "CAP-REMOVE"]), 10)
        self.version(5)
        self.assertEqual(self.compiled(), [])


if __name__ == "__main__":
    unittest.main()
