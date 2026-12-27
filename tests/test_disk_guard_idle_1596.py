"""#1596: on 27.12.2026 38 accounts of dev1 searched their homes 1,259 times in three hours for
something to delete and freed next to nothing; together that took one of its 16 threads."""
import tempfile
import types
import unittest
import unittest.mock
from pathlib import Path

from watchdog import disk_guard as dg

MB = 1_000_000


def disk(pct):
    blocks = 100 * 1024 ** 3 // 4096
    free = blocks * (100 - pct) // 100
    return lambda _m: types.SimpleNamespace(f_blocks=blocks, f_bfree=free, f_bavail=free, f_frsize=4096,
                                            f_files=100000, f_ffree=50000)


class IdleDrain(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.now = 1_000_000.0
        self.searches = 0

    def poll(self, after_s, pct=92, frees=0, **kw):
        """One poll ``after_s`` seconds later; returns whether it searched."""
        self.now += after_s
        before = self.searches

        def look():
            self.searches += 1
            f = self.home / "junk"
            f.write_bytes(b"x")
            return [{"cls": "tmp-test", "path": str(f), "bytes": frees, "kind": "delete"}] if frees else []
        args = dict(now=self.now, home=str(self.home), dry_run=False, statvfs_fn=disk(pct), dev_fn=lambda _p: 1,
                    geteuid_fn=lambda: 1000, planners_fn=lambda _h, _n: [("tmp-test", look)],
                    top_consumers_fn=lambda *a, **k: [], scratch_discover_fn=lambda _n, _h: [],
                    sudo_probe_fn=lambda *a, **k: False, box_class_fn=lambda: "workstation")
        with unittest.mock.patch.object(dg, "_make_do_action", lambda *a, **k: lambda action: action["bytes"]):
            dg.run_disk_guard(**{**args, **kw})
        return self.searches > before

    def idle(self, pct=92):
        for _ in range(3):
            self.assertTrue(self.poll(601, pct))

    def test_after_three_searches_for_nothing_the_next_waits_an_hour(self):
        self.idle()
        self.assertFalse(self.poll(601))
        self.assertFalse(self.poll(2900))
        self.assertTrue(self.poll(120))
        self.assertFalse(self.poll(601), "still nothing found, still once an hour")

    def test_the_same_below_ninety(self):
        self.idle(pct=84)
        self.assertFalse(self.poll(601, 84))
        self.assertTrue(self.poll(3000, 84))

    def test_a_fuller_disk_is_searched_at_once(self):
        self.idle(pct=91)
        self.assertTrue(self.poll(601, 92))

    def test_a_disk_that_fell_and_fills_again_is_searched(self):
        self.idle(pct=92)
        self.assertFalse(self.poll(601, 84))
        self.assertTrue(self.poll(601, 90))

    def test_one_percent_to_and_fro_is_no_growth(self):
        self.idle(pct=92)
        self.assertFalse(self.poll(601, 91))
        self.assertFalse(self.poll(601, 92))

    def test_a_dry_run_leaves_the_note_alone(self):
        self.idle(pct=92)
        self.poll(601, 84, dry_run=True)
        self.assertFalse(self.poll(601, 90))

    def test_what_all_deletions_freed_counts_together(self):
        self.idle()
        half = {"cls": "tmp-test", "path": str(self.home / "a"), "bytes": 600_000, "kind": "delete"}
        self.poll(3601, planners_fn=lambda _h, _n: [("tmp-test", lambda: [half, half])])
        self.assertTrue(self.poll(601))

    def test_a_crumb_is_no_find(self):
        for _ in range(3):
            self.assertTrue(self.poll(601, frees=4096))
        self.assertFalse(self.poll(601))

    def test_a_find_brings_the_short_interval_back(self):
        self.idle()
        self.assertTrue(self.poll(3601, frees=5 * MB))
        self.assertTrue(self.poll(601))

    def test_two_searches_for_nothing_are_not_enough(self):
        for _ in range(2):
            self.poll(601)
        self.assertTrue(self.poll(601, frees=5 * MB))
        self.assertTrue(self.poll(601))
        self.assertTrue(self.poll(601))

    def test_a_nearly_full_disk_is_searched_on_every_poll(self):
        self.idle(pct=96)
        self.assertTrue(self.poll(60, 96))

    def test_a_drain_cut_short_goes_on_with_the_next_poll(self):
        self.idle(pct=91)
        ran = []
        rungs = [(name, lambda name=name: ran.append(name) or []) for name in ("scratch", "tmp-test")]
        self.poll(601, 92, planners_fn=lambda _h, _n: rungs, budget_s=0)
        self.assertEqual(ran, ["scratch"], "the budget was spent after one rung")
        self.poll(601, 92, planners_fn=lambda _h, _n: rungs)
        self.assertEqual(ran, ["scratch", "tmp-test"], "the rung it had no time for")
        self.assertFalse(self.poll(601, 92))

    def test_a_dry_run_counts_for_nothing(self):
        for _ in range(4):
            self.poll(601, dry_run=True)
        self.assertTrue(self.poll(601))
        self.assertTrue(self.poll(601))

    def test_a_broken_note_means_the_short_interval(self):
        self.idle()
        (self.home / ".claude" / "disk-guard" / "idle-drains.json").write_text("[]", encoding="utf-8")
        self.assertTrue(self.poll(601))
        (self.home / ".claude" / "disk-guard" / "idle-drains.json").write_text('{"idle": Infinity, "pct": 92}', encoding="utf-8")
        self.assertTrue(self.poll(601))


if __name__ == "__main__":
    unittest.main()
