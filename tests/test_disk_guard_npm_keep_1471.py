"""#1471: the npm-uv-cache rung keeps ~/.npm/_cacache and ~/.npm/_npx while npm is in use.

dev1 (10.12.2026) sat above 70 %, so both ladders deleted every account's npm caches
on every pass (tuke: _npx 18.5 MB + _cacache 64.7 MB, twice that day). The next push's
Playwright post-check (`npx -y playwright@<pin>`) then downloaded ~20 MB per account
over the line shared with a live stream. Measured: keeping _npx alone still refetches
the 8 MB playwright packument into _cacache, so both caches stay while npm is used.
"""
import os
import tempfile
import time
import unittest
from pathlib import Path

from watchdog import disk_guard as dg

HOUR = 3600
DAY = 86400


def _age(path, seconds_ago, now):
    t = now - seconds_ago
    os.utime(path, (t, t))


class TestNpmCacheKeep(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.now = time.time()
        npm = self.home / ".npm"
        self.idx = npm / "_cacache" / "index-v5" / "ab" / "cd"
        self.idx.mkdir(parents=True)
        self.idx_file = self.idx / "entry"
        self.idx_file.write_text("x" * 2048)
        (npm / "_cacache" / "content-v2").mkdir()
        (npm / "_cacache" / "content-v2" / "blob").write_text("y" * 4096)
        self.npx_entry = npm / "_npx" / "310ff7f7a123011d"
        self.npx_entry.mkdir(parents=True)
        self.npx_pkg = self.npx_entry / "package.json"
        self.npx_pkg.write_text('{"dependencies": {"playwright": "x"}}')

    def _set_use(self, seconds_ago):
        for p in self.home.joinpath(".npm").rglob("*"):
            _age(p, seconds_ago, self.now)

    def _plan(self, level=None):
        return {Path(r["path"]).name: r
                for r in dg._plan_npm_uv_cache(str(self.home), self.now, level=level)
                if r["path"] != "uv cache prune"}

    def test_recently_used_caches_are_kept_at_drain(self):
        self._set_use(HOUR)
        rows = self._plan(level="drain")
        self.assertEqual(rows["_cacache"]["kind"], "skip")
        self.assertEqual(rows["_npx"]["kind"], "skip")
        self.assertIn("1471", rows["_npx"]["reason"])

    def test_recently_used_caches_are_kept_in_prevention(self):
        self._set_use(HOUR)
        rows = self._plan(level=None)
        self.assertEqual(rows["_cacache"]["kind"], "skip")
        self.assertEqual(rows["_npx"]["kind"], "skip")

    def test_unused_caches_are_deleted(self):
        self._set_use(8 * DAY)
        rows = self._plan(level="drain")
        self.assertEqual(rows["_cacache"]["kind"], "delete")
        self.assertEqual(rows["_npx"]["kind"], "delete")

    def test_critical_level_deletes_fresh_caches(self):
        self._set_use(HOUR)
        rows = self._plan(level="critical")
        self.assertEqual(rows["_cacache"]["kind"], "delete")
        self.assertEqual(rows["_npx"]["kind"], "delete")

    def test_npx_use_alone_keeps_both(self):
        # A cache-hit npx run only touches the _npx entry's atime (relatime).
        self._set_use(8 * DAY)
        t = self.now - HOUR
        os.utime(self.npx_pkg, (t, self.now - 8 * DAY))
        rows = self._plan(level="drain")
        self.assertEqual(rows["_cacache"]["kind"], "skip")
        self.assertEqual(rows["_npx"]["kind"], "skip")

    def test_index_write_alone_keeps_both(self):
        self._set_use(8 * DAY)
        _age(self.idx_file, HOUR, self.now)
        rows = self._plan(level="drain")
        self.assertEqual(rows["_npx"]["kind"], "skip")
        self.assertEqual(rows["_cacache"]["kind"], "skip")

    def test_six_days_kept(self):
        self._set_use(6 * DAY)
        self.assertEqual(self._plan(level="drain")["_npx"]["kind"], "skip")

    def test_missing_index_falls_back_to_npx(self):
        import shutil
        shutil.rmtree(self.home / ".npm" / "_cacache" / "index-v5")
        self._set_use(8 * DAY)
        os.utime(self.npx_pkg, (self.now - HOUR, self.now - 8 * DAY))
        self.assertEqual(self._plan(level="drain")["_npx"]["kind"], "skip")

    # review round 1
    def test_npm_log_alone_keeps_both(self):
        # npm writes ~/.npm/_logs/<ts>-debug-0.log on every command, npx included;
        # the signal needs no atime (noatime mounts).
        self._set_use(8 * DAY)
        logs = self.home / ".npm" / "_logs"
        logs.mkdir()
        (logs / "2026-12-10T18_51_26_000Z-debug-0.log").write_text("x")
        self.assertEqual(self._plan(level="drain")["_cacache"]["kind"], "skip")

    def test_future_mtime_is_no_signal(self):
        self._set_use(8 * DAY)
        t = self.now + 30 * DAY
        os.utime(self.idx_file, (t, t))
        self.assertEqual(self._plan(level="drain")["_cacache"]["kind"], "delete")

    def test_prevention_ladder_keeps(self):
        self._set_use(HOUR)
        ladder = dict(dg._prevention_planners(str(self.home), self.now))
        kinds = {Path(r["path"]).name: r["kind"] for r in ladder["npm-uv-cache"]()
                 if r["path"] != "uv cache prune"}
        self.assertEqual(kinds["_npx"], "skip")

    def test_drain_ladder_keeps_at_drain(self):
        self._set_use(HOUR)
        ladder = dict(dg._default_planners(str(self.home), self.now, level="drain"))
        kinds = {Path(r["path"]).name: r["kind"] for r in ladder["npm-uv-cache"]()
                 if r["path"] != "uv cache prune"}
        self.assertEqual(kinds["_npx"], "skip")

    def test_low_yield_skip_lifted_at_critical(self):
        # Kept rows leave the rung only `uv cache prune` below critical, so it records
        # low yields; that skip must not hold the reclaim back once the box is critical.
        for _ in range(dg.LOW_YIELD_SKIP_COUNT):
            dg._record_rung_yield(str(self.home), "npm-uv-cache", freed=0, now=self.now)
        self.assertTrue(dg._low_yield_skip(str(self.home), "npm-uv-cache", self.now,
                                           {"level": "drain"}))
        self.assertFalse(dg._low_yield_skip(str(self.home), "npm-uv-cache", self.now,
                                            {"level": "critical"}))
        for _ in range(dg.LOW_YIELD_SKIP_COUNT):
            dg._record_rung_yield(str(self.home), "tmp-test", freed=0, now=self.now)
        # other rungs keep the #965 low-yield skip at every level
        self.assertTrue(dg._low_yield_skip(str(self.home), "tmp-test", self.now,
                                           {"level": "critical"}))

    def test_drain_ladder_passes_its_level(self):
        self._set_use(HOUR)
        ladder = dict(dg._default_planners(str(self.home), self.now, level="critical"))
        kinds = {Path(r["path"]).name: r["kind"] for r in ladder["npm-uv-cache"]()
                 if r["path"] != "uv cache prune"}
        self.assertEqual(kinds["_npx"], "delete")


if __name__ == "__main__":
    unittest.main()
