"""#1506 (dev1, 22.12.2026): 467 GB of Cargo builds, most of it test programs left behind by version bumps.
The size cap let every target grow to 40 GiB. It is 10 now, and "unused" counts from the project's last
build, so a resting project keeps its last working set (the owner: "nemaju odmazavat pod rukami ziveho
projektu"). A target under another name (devbridge ``ci-target/ci``, 31 GB) is seen too."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import cli_account_bootstrap
from tests.test_disk_guard_cargo_sweep_1318 import DAY, IDLE, NEW, NOW, OLD, SIGNATURE, _unit
from tests.test_target_cap_1318 import NOW as CAP_NOW, _new_unit
from watchdog import disk_guard_cargo_sweep as cs
from watchdog import disk_guard_stale_build as sb
from watchdog import disk_guard_target_cap as tc


class Case(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = tmp.name

    def target(self, rel="devel/app/target", tag=True):
        t = Path(self.home) / rel
        (t / "debug" / "build").mkdir(parents=True)
        if tag:
            (t / "CACHEDIR.TAG").write_text(SIGNATURE)
        (t / ".rustc_info.json").write_text("{}")
        (t / "debug" / ".cargo-lock").write_text("")
        return t


class RestingProject(Case):
    def chosen(self, t):
        return sorted(u.key.split("/")[-1] for u in tc.plan(str(t), 1, CAP_NOW)[1])

    def test_the_cap_keeps_every_unit_of_the_last_build(self):
        t = self.target()
        for h, age in ((OLD, 13 * DAY), ("1" * 16, 10 * DAY + 3600), (NEW, 10 * DAY)):
            _new_unit(t / "debug", "app", h, age)
        self.assertEqual(self.chosen(t), [OLD])

    def test_a_project_in_work_loses_only_what_two_days_did_not_use(self):
        t = self.target()
        for h, age in ((OLD, 3 * DAY), ("1" * 16, DAY), (NEW, 60)):
            _new_unit(t / "debug", "app", h, age)
        self.assertEqual(self.chosen(t), [OLD])

    def test_a_time_in_the_future_does_not_widen_the_window(self):
        t = self.target()
        _new_unit(t / "debug", "app", NEW, -30 * DAY)
        _new_unit(t / "debug", "app", OLD, DAY)
        self.assertEqual(self.chosen(t), [])

    def test_the_rung_for_a_full_disk_keeps_it_as_well(self):
        t = self.target()
        _unit(t / "debug", "app", NEW, 10 * DAY)
        _unit(t / "debug", "app", OLD, 13 * DAY)
        with mock.patch.object(cs, "_snapshot", return_value=IDLE):
            cs.sweep_profile(str(t / "debug"), NOW)
        left = os.listdir(t / "debug" / ".fingerprint")
        self.assertEqual(left, ["app-" + NEW])


class Reach(Case):
    def test_the_default_cap_is_ten_and_no_account_asks_for_more(self):
        self.assertEqual(tc.cap_bytes("x", {}), 10 * tc.GIB)
        self.assertEqual([a for a, s in cli_account_bootstrap.SERVICE_ACCOUNTS.items()
                          if isinstance(s, dict) and "target_cap_gb" in s], [])

    def test_a_target_under_another_name_is_found_by_cargos_own_marks(self):
        t = self.target("ci-target/ci")
        self.assertEqual(sb._cargo_targets(self.home), [str(t)])

    def test_another_name_needs_the_tag_the_cache_and_a_profile_lock(self):
        self.target("a/no-tag", tag=False)
        (self.target("a/no-lock") / "debug" / ".cargo-lock").unlink()
        (self.target("a/no-cache") / ".rustc_info.json").unlink()
        self.assertEqual(sb._cargo_targets(self.home), [])


if __name__ == "__main__":
    unittest.main()
