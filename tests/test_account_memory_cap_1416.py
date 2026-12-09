"""#1416: every project account gets a memory bound on its systemd user slice.

30.11.2026 dev1 froze: vstack's mutation tests held ~31 GB of 32 GB RAM + swap and
the global OOM killer took other accounts' processes. The bootstrap now writes
``user-<uid>.slice.d/50-airuleset-memory.conf`` for every project account, the
retired-grants sweep removes it for an account no longer declared, and
``accounts verify`` reads the bound back from the login's own slice.
"""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import cli_account_bootstrap as bootstrap  # noqa: E402
import cli_account_hardening as hardening  # noqa: E402
import cli_account_policy as policy  # noqa: E402
import cli_account_verify as verify  # noqa: E402


def _run_step(step, account, tmp, uid="1234"):
    """Run a rendered step with the slice dir in ``tmp`` and stubbed id/systemctl."""
    stubs = Path(tmp, "bin")
    stubs.mkdir(exist_ok=True)
    log = Path(tmp, "calls.log")
    Path(stubs, "id").write_text('#!/bin/sh\n[ "$1" = -u ] && echo %s\n' % uid)
    Path(stubs, "systemctl").write_text('#!/bin/sh\necho "systemctl $*" >> "%s"\n' % log)
    for f in stubs.iterdir():
        f.chmod(0o755)
    script = ("set -euo pipefail\nACCOUNT=%s\n" % account
              + step.replace(hardening.SLICE_DROPIN_ROOT, str(Path(tmp, "systemd"))))
    env = dict(os.environ, PATH="%s:%s" % (stubs, os.environ["PATH"]))
    r = subprocess.run(["bash", "-c", script], capture_output=True, text=True, env=env)
    return r, (log.read_text() if log.exists() else "")


class TestValidation(unittest.TestCase):

    def test_range(self):
        self.assertEqual(policy.validate_memory({}), [])
        self.assertEqual(policy.validate_memory({"memory_max_pct": 10}), [])
        self.assertEqual(policy.validate_memory({"memory_max_pct": 90}), [])
        for bad in (9, 91, 0, -5, "40", True, 40.0, None):
            self.assertTrue(policy.validate_memory({"memory_max_pct": bad}), repr(bad))

    def test_validate_account_uses_it(self):
        raw = dict(bootstrap.SERVICE_ACCOUNTS["vstack"], memory_max_pct=95)
        self.assertTrue([e for e in bootstrap.validate_account("vstack", raw) if "memory" in e])


class TestRender(unittest.TestCase):

    def test_default_cap_written_and_reloaded(self):
        step = hardening.render_memory_step("vstack", {})
        with tempfile.TemporaryDirectory() as tmp:
            r, calls = _run_step(step, "vstack", tmp)
            self.assertEqual(r.returncode, 0, r.stderr)
            f = Path(tmp, "systemd", "user-1234.slice.d", "50-airuleset-memory.conf")
            self.assertEqual(f.read_text(), hardening.memory_dropin("vstack", {}))
            self.assertEqual(f.stat().st_mode & 0o777, 0o644)
            self.assertIn("systemctl daemon-reload", calls)
            text = f.read_text()
            self.assertIn("MemoryMax=40%\n", text)
            self.assertIn("MemoryHigh=infinity\n", text)   # #1447: no throttle band
            self.assertIn("MemorySwapMax=2G\n", text)
            self.assertTrue(text.startswith(hardening.memory_marker("vstack") + "\n"))

    def test_declared_share(self):
        text = hardening.memory_dropin("dstack", {"memory_max_pct": 60})
        self.assertIn("MemoryMax=60%\n", text)
        self.assertIn("MemoryHigh=infinity\n", text)

    def test_rerun_reloads_again(self):
        # review: a reload that failed after the write must be retried by the next run
        step = hardening.render_memory_step("vstack", {})
        with tempfile.TemporaryDirectory() as tmp:
            _run_step(step, "vstack", tmp)
            Path(tmp, "calls.log").unlink()
            r, calls = _run_step(step, "vstack", tmp)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("daemon-reload", calls)

    def test_changed_declaration_rewrites(self):
        with tempfile.TemporaryDirectory() as tmp:
            _run_step(hardening.render_memory_step("dstack", {}), "dstack", tmp)
            r, _ = _run_step(hardening.render_memory_step("dstack", {"memory_max_pct": 60}), "dstack", tmp)
            self.assertEqual(r.returncode, 0, r.stderr)
            f = Path(tmp, "systemd", "user-1234.slice.d", "50-airuleset-memory.conf")
            self.assertIn("MemoryMax=60%\n", f.read_text())

    def test_a_string_never_reaches_the_script(self):
        with self.assertRaises(TypeError):
            hardening.render_memory_step("vstack", {"memory_max_pct": "40%; id"})

    def test_every_project_account_bootstrap_carries_the_step(self):
        for account in ("vstack", "dstack", "fohmixer"):
            self.assertIn("# 3d-mem.", bootstrap.render_root_bootstrap(account), account)


class TestRetiredSweep(unittest.TestCase):

    def _sweep(self, tmp, declared):
        sh = hardening.render_retired_grants_step(declared)
        for d in (hardening.APPARMOR_DIR, hardening.USERNS_DIR, hardening.LIMITS_DIR,
                  hardening.UDEV_RULES_DIR, hardening.NM_DISPATCHER_DIR):
            sh = sh.replace(d, str(Path(tmp, "none")))
        sh = sh.replace(hardening.SLICE_DROPIN_ROOT, str(Path(tmp, "systemd")))
        stubs = Path(tmp, "bin")
        stubs.mkdir(exist_ok=True)
        Path(stubs, "systemctl").write_text('#!/bin/sh\necho "systemctl $*" >> "%s/calls.log"\n' % tmp)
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

    def test_retired_account_dropin_removed_declared_and_foreign_kept(self):
        with tempfile.TemporaryDirectory() as tmp:
            gone = self._dropin(tmp, 2001, hardening.memory_dropin("oldproj", {}))
            kept = self._dropin(tmp, 2002, hardening.memory_dropin("vstack", {}))
            foreign = self._dropin(tmp, 2003, "[Slice]\nMemoryMax=1G\n")
            r = self._sweep(tmp, ["vstack", "dstack"])
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertFalse(gone.exists())
            self.assertTrue(kept.exists())
            self.assertTrue(foreign.exists())
            self.assertIn("removed memory cap of oldproj", r.stdout)
            self.assertIn("daemon-reload", Path(tmp, "calls.log").read_text())

    def test_edited_dropin_is_kept(self):
        for edit in (lambda t: t + "CPUQuota=50%\n",
                     lambda t: t.replace("MemoryMax=40%", "MemoryMax=95%"),
                     lambda t: t.replace("MemoryHigh=infinity", "MemoryHigh=20%")):
            with tempfile.TemporaryDirectory() as tmp:
                f = self._dropin(tmp, 2001, edit(hardening.memory_dropin("oldproj", {})))
                r = self._sweep(tmp, ["vstack"])
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertTrue(f.exists(), f.read_text())

    def test_declared_share_of_a_retired_account_is_removed(self):
        with tempfile.TemporaryDirectory() as tmp:
            f = self._dropin(tmp, 2001, hardening.memory_dropin("oldproj", {"memory_max_pct": 60}))
            r = self._sweep(tmp, ["vstack"])
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertFalse(f.exists())


class TestVerify(unittest.TestCase):

    def _s(self, mx, total_kb="32776192"):
        return {"memory": {"max": [mx], "total": [total_kb], "high": ["max"]}}

    def test_default_share_passes(self):
        ok, msg = verify._check_memory({}, self._s("13425459200"))
        self.assertTrue(ok, msg)

    def test_unbounded_slice_fails(self):
        ok, msg = verify._check_memory({}, self._s("max"))
        self.assertFalse(ok)
        self.assertIn("max", msg)

    def test_wrong_share_fails(self):
        ok, _ = verify._check_memory({"memory_max_pct": 60}, self._s("13425459200"))
        self.assertFalse(ok)
        total = 32776192 * 1024
        for pct in (39, 41):
            ok, msg = verify._check_memory({}, self._s(str(total * pct // 100)))
            self.assertFalse(ok, msg)

    def test_check_is_listed(self):
        self.assertIn("memory", verify.CHECKS)
        self.assertIn("@@memory", verify._PROBE)


if __name__ == "__main__":
    unittest.main()
