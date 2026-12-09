"""#1447: the project-account slice cap must kill, not livelock.

songplayer@dev1 sat ~10 h between MemoryHigh and MemoryMax (swap full, every task
throttled in D state, no OOM kill). The drop-in now sets MemoryHigh=infinity, so at
MemoryMax the kernel's memcg OOM killer ends the largest task; the retired sweep
accepts both the new and the old (#1416) shape; `accounts verify` fails a slice
that still carries a finite memory.high."""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import cli_account_hardening as hardening  # noqa: E402
import cli_account_verify as verify  # noqa: E402


def _old_1416_dropin(account, top=40):
    return ("%s\n[Slice]\nMemoryHigh=%d%%\nMemoryMax=%d%%\nMemorySwapMax=2G\n"
            % (hardening.memory_marker(account), top - 5, top))


class TestDropin(unittest.TestCase):
    def test_no_throttle_band(self):
        t = hardening.memory_dropin("songplayer", {})
        self.assertIn("\nMemoryHigh=infinity\n", t)
        self.assertIn("\nMemoryMax=40%\n", t)
        self.assertIn("\nMemorySwapMax=2G\n", t)
        self.assertNotIn("MemoryHigh=35%", t)

    def test_declared_share_keeps_no_band(self):
        t = hardening.memory_dropin("dstack", {"memory_max_pct": 60})
        self.assertIn("\nMemoryMax=60%\n", t)
        self.assertIn("\nMemoryHigh=infinity\n", t)


class TestSweepShapes(unittest.TestCase):
    def _sweep(self, tmp, declared):
        sh = hardening.render_retired_grants_step(declared)
        for d in (hardening.APPARMOR_DIR, hardening.USERNS_DIR, hardening.LIMITS_DIR,
                  hardening.UDEV_RULES_DIR, hardening.NM_DISPATCHER_DIR):
            sh = sh.replace(d, str(Path(tmp, "none")))
        sh = sh.replace(hardening.SLICE_DROPIN_ROOT, str(Path(tmp, "systemd")))
        stubs = Path(tmp, "bin")
        stubs.mkdir(exist_ok=True)
        Path(stubs, "systemctl").write_text("#!/bin/sh\n:\n")
        Path(stubs, "systemctl").chmod(0o755)
        env = dict(os.environ, PATH="%s:%s" % (stubs, os.environ["PATH"]))
        return subprocess.run(["bash", "-c", "set -euo pipefail\n" + sh],
                              capture_output=True, text=True, env=env)

    def _dropin(self, tmp, uid, text):
        d = Path(tmp, "systemd", "user-%s.slice.d" % uid)
        d.mkdir(parents=True)
        f = d / "50-airuleset-memory.conf"
        f.write_text(text)
        return f

    def test_retired_old_and_new_shapes_are_removed(self):
        with tempfile.TemporaryDirectory() as tmp:
            old = self._dropin(tmp, 2001, _old_1416_dropin("oldproj"))
            old60 = self._dropin(tmp, 2002, _old_1416_dropin("oldproj60", 60))
            new = self._dropin(tmp, 2003, hardening.memory_dropin("newproj", {}))
            kept = self._dropin(tmp, 2004, hardening.memory_dropin("vstack", {}))
            r = self._sweep(tmp, ["vstack"])
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertFalse(old.exists())
            self.assertFalse(old60.exists())
            self.assertFalse(new.exists())
            self.assertTrue(kept.exists())

    def test_out_of_range_share_is_kept(self):
        # validate_memory allows 10..90 only, so an exact-shape 95 % file is not ours
        with tempfile.TemporaryDirectory() as tmp:
            f = self._dropin(tmp, 2001, hardening.memory_dropin("oldproj", {})
                             .replace("MemoryMax=40%", "MemoryMax=95%"))
            r = self._sweep(tmp, ["vstack"])
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertTrue(f.exists())

    def test_edited_new_shape_is_kept(self):
        with tempfile.TemporaryDirectory() as tmp:
            f = self._dropin(tmp, 2001, hardening.memory_dropin("oldproj", {})
                             .replace("MemoryHigh=infinity", "MemoryHigh=20%"))
            r = self._sweep(tmp, ["vstack"])
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertTrue(f.exists())


class TestVerify(unittest.TestCase):
    def _s(self, high):
        return {"memory": {"max": ["13425459200"], "total": ["32776192"], "high": [high]}}

    def test_unbounded_high_passes(self):
        ok, msg = verify._check_memory({}, self._s("max"))
        self.assertTrue(ok, msg)

    def test_finite_high_fails_naming_the_livelock(self):
        ok, msg = verify._check_memory({}, self._s("11744051200"))
        self.assertFalse(ok)
        self.assertIn("memory.high", msg)

    def test_unreadable_high_fails(self):
        ok, _ = verify._check_memory({}, {"memory": {"max": ["13425459200"], "total": ["32776192"]}})
        self.assertFalse(ok)

    def test_probe_reads_memory_high(self):
        self.assertIn("/memory.high", verify._PROBE)


class TestStreamGuard(unittest.TestCase):
    """Review round 1: on subdev the TEMPLATE `user-.slice.d/50-airuleset-resource-guard.conf`
    sorts after our per-uid drop-in and its runtime set-property outranks /etc, so its
    MemoryHigh=30% band would keep the livelock for every account there (streams and
    the sn-* / pz-server project accounts)."""

    def test_guard_dropin_has_no_throttle_band(self):
        import cli_resource_guards as rg
        d = rg.render_guard_dropin()
        self.assertIn("\nMemoryHigh=infinity\n", d)
        self.assertIn("\nMemoryMax=40%\n", d)

    def test_apply_sets_and_verifies_infinity(self):
        import cli_resource_guards as rg
        sh = rg.build_apply_script()
        self.assertIn("MemoryHigh=infinity MemoryMax=40%", sh)
        self.assertNotIn("exp_high", sh)
        self.assertIn('[ "$mhigh" != infinity ]', sh)


if __name__ == "__main__":
    unittest.main()
