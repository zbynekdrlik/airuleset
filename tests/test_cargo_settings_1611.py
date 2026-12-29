"""#1611: foreign libraries are built without debug information (dev1, 29.12.2026: wall-bridge with
its tests 1,903 -> 1,482 MB and 63 -> 56 s against line tables everywhere), and what was built
before that change goes once Cargo has built the same again."""
import os
import tempfile
import tomllib
import unittest
from pathlib import Path
from unittest import mock

import cli_host_memory_guard as hg
from tests.test_target_cap_1318 import H, NOW, _Home, _inc, _new_unit
from watchdog import disk_guard_target_cap as tc

HOUR = 3600


class TheSetting(unittest.TestCase):
    def test_line_tables_for_the_project_none_for_the_libraries(self):
        conf = tomllib.loads(hg.render_cargo_config(6))
        self.assertEqual(conf["build"]["jobs"], 6)
        self.assertEqual(conf["profile"]["dev"]["debug"], "line-tables-only")
        self.assertIs(conf["profile"]["dev"]["package"]["*"]["debug"], False)

    def test_the_day_of_the_change_is_the_age_of_the_file(self):
        with tempfile.TemporaryDirectory() as d:
            conf = Path(d) / "config.toml"
            self.assertIsNone(tc.settings_since(str(conf)))
            conf.write_text("[build]\njobs = 6\n")
            self.assertIsNone(tc.settings_since(str(conf)))
            conf.write_text(hg.render_cargo_config(6))
            os.utime(conf, (NOW, NOW - 50 * HOUR))
            self.assertAlmostEqual(tc.settings_since(str(conf)), NOW - 50 * HOUR, places=2)


class BuiltBeforeTheChange(_Home):
    """The change is 40 hours old."""

    def left(self, since=NOW - 40 * HOUR):
        with mock.patch.object(tc, "settings_since", return_value=since), mock.patch.object(tc, "COPIES_FROM_GB", 0):
            self.run_target(cap=10 ** 9)
        return sorted(p.name for p in (self.p / "build").glob("*/*"))

    def test_it_goes_when_the_same_was_built_again_and_nobody_read_it_for_36_hours(self):
        _new_unit(self.p, "serde", H[0], 60 * HOUR)
        _new_unit(self.p, "serde", H[1], 2 * HOUR)
        old, new = _inc(self.p, "app", "old1", 60 * HOUR), _inc(self.p, "app", "new2", 2 * HOUR)
        self.assertEqual(self.left(), [H[1]])
        self.assertEqual((old.exists(), new.exists()), (False, True))

    def test_a_project_that_has_not_built_since_keeps_everything(self):
        _new_unit(self.p, "serde", H[0], 60 * HOUR)
        _new_unit(self.p, "serde", H[1], 50 * HOUR)
        self.assertEqual(self.left(), H[:2])

    def test_what_is_still_read_stays(self):
        """Build scripts and the like did not change, Cargo goes on using them."""
        _new_unit(self.p, "syn", H[0], 60 * HOUR)
        fp = self.p / "build" / "syn" / H[0] / "fingerprint" / "lib-syn"
        os.utime(fp, (NOW - 20 * HOUR, NOW - 60 * HOUR))
        _new_unit(self.p, "syn", H[1], 2 * HOUR)
        self.assertEqual(self.left(), H[:2])

    def test_nothing_goes_in_the_first_36_hours_or_without_the_change(self):
        _new_unit(self.p, "serde", H[0], 60 * HOUR)
        _new_unit(self.p, "serde", H[1], 2 * HOUR)
        self.assertEqual(self.left(since=NOW - 30 * HOUR), H[:2])
        self.assertEqual(self.left(since=None), H[:2])

    def test_a_release_build_is_not_touched(self):
        release = self.t / "release"
        release.mkdir()
        (release / ".cargo-lock").write_text("")
        _new_unit(release, "serde", H[0], 60 * HOUR)
        _new_unit(release, "serde", H[1], 2 * HOUR)
        self.left()
        self.assertEqual(len(list((release / "build").glob("*/*"))), 2)


if __name__ == "__main__":
    unittest.main()
