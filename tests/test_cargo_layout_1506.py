"""#1506 (dev1, 22.12.2026): newer Cargo writes a unit to ``<profile>/build/<pkg>/<hash>/`` with its
``fingerprint/`` inside and has no ``.fingerprint/``, so the #1318 rung freed nothing while 214 of 467 GB
were old copies. The window counts from the profile's own last use: a resting project (the owner:
"nemaju odmazavat pod rukami ziveho projektu") keeps its last working set."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests.test_disk_guard_cargo_sweep_1318 import DAY, IDLE, NEW, NOW, OLD, SIGNATURE, _age, _unit
from watchdog import disk_guard_cargo_sweep as cs


def unit(profile, pkg, h, age_s, size=1000):
    """One unit as the new layout has it (read on dev1): ``fingerprint/`` and ``out/`` side by side."""
    d = profile / "build" / pkg / h
    (d / "fingerprint").mkdir(parents=True)
    (d / "fingerprint" / ("test-" + pkg)).write_text(h)
    (d / "out").mkdir()
    (d / "out" / ("%s-%s" % (pkg, h))).write_bytes(b"x" * size)
    _age(d / "fingerprint", age_s)
    _age(d / "out", age_s)
    return d


class Case(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = tmp.name
        self.target = Path(self.home) / "devel" / "app" / "target"
        self.profile = self.target / "debug"
        (self.profile / "build").mkdir(parents=True)
        (self.target / "CACHEDIR.TAG").write_text(SIGNATURE)
        (self.target / ".rustc_info.json").write_text("{}")
        for lock in (".cargo-lock", ".cargo-build-lock", ".cargo-artifact-lock"):
            (self.profile / lock).write_text("")

    def rows(self, snapshot=IDLE):
        return cs.discover_stale_units(home=self.home, now=NOW, snapshot=snapshot)

    def sweep(self, snapshot=IDLE):
        with mock.patch.object(cs, "_snapshot", return_value=snapshot):
            return cs.sweep_profile(str(self.profile), NOW)


class NewLayout(Case):
    def test_an_old_copy_goes_whole_and_the_current_one_stays(self):
        old, new = unit(self.profile, "app", OLD, 10 * DAY), unit(self.profile, "app", NEW, 3600)
        (row,) = self.rows()
        self.assertEqual((row["path"], row["reason"]), (str(self.profile), None))
        self.assertGreaterEqual(row["bytes"], 1000)
        self.assertLess(row["bytes"], 1100)
        self.assertGreaterEqual(self.sweep(), 1000)
        self.assertFalse(old.exists())
        self.assertTrue((new / "out" / ("app-" + NEW)).is_file())
        self.assertEqual(self.rows(), [])

    def test_the_same_hash_in_two_packages_is_two_units(self):
        old, fresh = unit(self.profile, "app", OLD, 10 * DAY), unit(self.profile, "serde", OLD, 3600)
        self.sweep()
        self.assertEqual((old.exists(), fresh.exists()), (False, True))

    def test_a_unit_a_process_uses_stays(self):
        old = unit(self.profile, "app", OLD, 10 * DAY)
        unit(self.profile, "app", NEW, 3600)
        running = os.path.realpath(old / "out" / ("app-" + OLD))
        above = {str(p) for p in Path(running).parents}
        self.sweep((frozenset([running]), frozenset(above)))
        self.assertTrue(old.exists())

    def test_a_delete_that_stops_halfway_leaves_no_fingerprint(self):
        """Cargo takes a unit with its fingerprint for finished, whatever is left in out/."""
        old = unit(self.profile, "app", OLD, 10 * DAY)
        unit(self.profile, "app", NEW, 3600)
        (old / "out").chmod(0o555)
        self.addCleanup((old / "out").chmod, 0o755)
        self.sweep()
        self.assertFalse((old / "fingerprint").exists())

    def test_a_dir_without_a_fingerprint_or_behind_a_symlink_is_not_a_unit(self):
        unit(self.profile, "app", NEW, 3600)
        bare = self.profile / "build" / "bare" / OLD
        bare.mkdir(parents=True)
        (bare / "x").write_text("x")
        _age(bare, 30 * DAY)
        outside = Path(self.home) / "elsewhere"
        kept = unit(outside, "far", OLD, 30 * DAY)
        (self.profile / "build" / "far").symlink_to(outside / "build" / "far")
        self.sweep()
        self.assertEqual((bare.exists(), kept.exists()), (True, True))

    def test_the_old_layout_beside_the_new_one_goes_too(self):
        _unit(self.profile, "serde", OLD, 30 * DAY)
        new = unit(self.profile, "app", NEW, 3600)
        self.sweep()
        self.assertFalse((self.profile / ".fingerprint" / ("serde-" + OLD)).exists())
        self.assertFalse((self.profile / "deps" / ("libserde-%s.rlib" % OLD)).exists())
        self.assertTrue(new.exists())


class RestingProject(Case):
    def test_it_keeps_the_set_of_its_last_build(self):
        last, before = unit(self.profile, "app", NEW, 10 * DAY), unit(self.profile, "app", OLD, 13 * DAY)
        self.sweep()
        self.assertEqual((last.exists(), before.exists()), (True, False))

    def test_the_old_layout_keeps_it_as_well(self):
        _unit(self.profile, "app", NEW, 10 * DAY)
        _unit(self.profile, "app", OLD, 13 * DAY)
        self.sweep()
        self.assertTrue((self.profile / ".fingerprint" / ("app-" + NEW)).exists())
        self.assertFalse((self.profile / ".fingerprint" / ("app-" + OLD)).exists())

    def test_a_time_in_the_future_does_not_widen_the_window(self):
        unit(self.profile, "app", NEW, -30 * DAY)
        kept = unit(self.profile, "app", OLD, DAY)
        self.sweep()
        self.assertTrue(kept.exists())


if __name__ == "__main__":
    unittest.main()
