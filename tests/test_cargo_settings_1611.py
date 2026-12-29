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
from tests.test_cargo_copies_1506 import copy
from tests.test_target_cap_1318 import NOW, _Home
from watchdog import disk_guard_target_cap as tc

HOUR = 3600


class TheSetting(unittest.TestCase):
    def test_line_tables_for_the_project_none_for_the_libraries(self):
        conf = tomllib.loads(hg.render_cargo_config(6))
        self.assertEqual(conf["build"]["jobs"], 6)
        self.assertEqual(conf["profile"]["dev"]["debug"], "line-tables-only")
        self.assertIs(conf["profile"]["dev"]["package"]["*"]["debug"], False)

    def test_the_day_of_the_change_is_noted_once(self):
        with tempfile.TemporaryDirectory() as d:
            conf = Path(d) / "config.toml"

            def since():
                return tc.settings_since(d, str(conf))
            self.assertIsNone(since())
            conf.write_text("[build]\njobs = 6\n")
            self.assertIsNone(since())
            for jobs, age in ((6, 50), (8, 10)):          # a later edit of the file changes no build
                conf.write_text(hg.render_cargo_config(jobs))
                os.utime(conf, (NOW, NOW - age * HOUR))
                self.assertAlmostEqual(since(), NOW - 50 * HOUR, places=2)


OLD, NEW, CHECK = 11, 33, 44           # Cargo's `profile` hash


class BuiltBeforeTheChange(_Home):
    """The change is 40 hours old."""

    def lib(self, i, built, mode, read=None, pkg="serde", kind="lib-serde", profile=None, ext="rlib"):
        fp = copy(profile or self.p, i, built * HOUR, pkg=pkg, mode=mode, read_s=None if read is None else read * HOUR)
        (fp.parent / "out" / "bin").rename(fp.parent / "out" / ("libx." + ext))
        for name in ("bin-app.json", "bin-app"):
            (fp / name).rename(fp / name.replace("bin-app", kind))
        return fp.parent

    def run_it(self, since=NOW - 40 * HOUR):
        with mock.patch.object(tc, "settings_since", return_value=since), mock.patch.object(tc, "COPIES_FROM_GB", 0):
            self.run_target(cap=10 ** 9)

    def test_a_library_goes_when_it_was_built_again_and_read_a_day_later(self):
        old, new = self.lib(1, 60, OLD, read=41), self.lib(2, 39, NEW, read=2)
        self.run_it()
        self.assertEqual((old.exists(), new.exists()), (False, True))

    def test_one_build_and_then_a_rest_prove_nothing(self):
        """Review: relatime hides a read for a day, the copy may have been in use in that build."""
        old, new = self.lib(1, 60, OLD, read=41), self.lib(2, 39, NEW, read=30)
        self.run_it()
        self.assertEqual((old.exists(), new.exists()), (True, True))

    def test_settings_that_are_still_asked_for_stay(self):
        """Review: a project that had the setting before gains a feature, the old library is as good as the new."""
        old = self.lib(1, 60, NEW, read=59)
        self.lib(2, 39, NEW, read=2)
        self.run_it()
        self.assertTrue(old.exists())

    def test_the_projects_own_units_keep_the_old_settings_and_protect_nothing(self):
        """Review: the accounts built everything with line tables, the project's own units still are."""
        old = self.lib(1, 60, OLD, read=41)
        self.lib(2, 39, NEW, read=2)
        self.lib(3, 30, OLD, pkg="app", kind="lib-app")
        self.run_it()
        self.assertFalse(old.exists())

    def test_a_check_is_no_new_build_of_a_library(self):
        """Review: two days of nothing but `cargo check`, and the copies a build links were gone."""
        old = self.lib(1, 60, OLD, read=41)
        self.lib(2, 39, CHECK, read=2, ext="rmeta")
        self.run_it()
        self.assertTrue(old.exists())

    def test_a_program_is_left_to_the_rule_that_counts(self):
        """Review: a script starts it by its path, and one `cargo check` had made it old."""
        test, script = self.lib(1, 60, OLD, kind="test-lib-app"), self.lib(2, 60, OLD, pkg="b", kind="build-script-build-script-build")
        self.lib(3, 39, CHECK, read=2, kind="test-lib-app"), self.lib(4, 39, CHECK, read=2, pkg="b", kind="build-script-build-script-build")
        self.run_it()
        self.assertTrue(test.exists() and script.exists())

    def test_nothing_goes_without_a_new_build_without_the_change_or_in_a_release_profile(self):
        only = self.lib(1, 60, OLD)
        self.run_it()
        self.assertTrue(only.exists())
        self.lib(2, 39, NEW, read=2)
        self.run_it(since=None)
        self.assertTrue(only.exists())
        release = self.t / "release"
        release.mkdir()
        (release / ".cargo-lock").write_text("")
        old = self.lib(3, 60, OLD, profile=release)
        self.lib(4, 39, NEW, read=2, profile=release)
        self.run_it()
        self.assertTrue(old.exists())


if __name__ == "__main__":
    unittest.main()
