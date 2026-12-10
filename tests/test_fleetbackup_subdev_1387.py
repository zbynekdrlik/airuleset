"""#1387 — subdev's read-only fleetbackup login: the key line and the quota
hardening its reviews found (a root-only quota lock, a marker read that never
hangs). The #1389 design (read AS the account) has its own suite,
test_fleetbackup_tenant_1389.py.
"""
import os
import subprocess
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import cli_controller_fleetbackup as cfb  # noqa: E402
import cli_resource_guards as crg  # noqa: E402
import cli_resource_guards_fleetbackup as fbm  # noqa: E402
import cli_resource_guards_quota as crgq  # noqa: E402


def write_exe(path, body):
    with open(path, "w") as f:
        f.write("#!/bin/bash\n" + body + "\n")
    os.chmod(path, 0o755)

BLOB = "AAAAC3NzaC1lZDI1NTE5AAAAIMzhgslnCx56OLBPtqRStknHDCCDlpWvLoNQkXVB5B3l"


class TestKeyAndAccount(unittest.TestCase):
    def test_the_key_line_is_dev1_only_restricted_and_forced(self):
        self.assertEqual(
            fbm.authorized_key_line(),
            'from="100.104.8.125",restrict,command="/bin/sh '
            '/usr/local/lib/airuleset/fleetbackup-rrsync" '
            "ssh-ed25519 %s fleet-backup-manager@dev1" % BLOB)

    def test_one_copy_of_the_manager_key(self):
        self.assertIn(cfb.MANAGER_KEY, cfb.FLEETBACKUP["authorized_key"])
        self.assertIn(cfb.MANAGER_KEY, fbm.authorized_key_line())

    def test_account_shape(self):
        self.assertEqual(fbm.FLEETBACKUP_USER, "fleetbackup")
        self.assertEqual(fbm.FLEETBACKUP_HOME, "/var/lib/fleetbackup")
        self.assertEqual(fbm.FLEETBACKUP_SHELL, "/bin/sh")
        self.assertFalse(fbm.FLEETBACKUP_HOME.startswith(fbm.RRSYNC_ROOT + "/"),
                         "the account's own home must stay outside the rrsync root")

    def test_paused_accounts_come_from_the_fleet_config(self):
        import cli_disk_guard_root
        self.assertEqual(tuple(fbm._paused_accounts()), tuple(cli_disk_guard_root._paused_accounts()))


class TestQuotaLockIsRootOnly(unittest.TestCase):
    """#1387 review: any local user could flock a world-readable quota lock
    and stall every quota writer (and, before the release, the refresh)."""

    def _no_chmod_env(self, td):
        """A PATH whose chmod does nothing: what is left is the umask."""
        bindir = os.path.join(td, "bin")
        os.makedirs(bindir)
        write_exe(os.path.join(bindir, "chmod"), "exit 0")
        return dict(os.environ, PATH=bindir + ":" + os.environ.get("PATH", ""))

    def _run_preamble(self, td, existing_mode=None, env=None):
        lock = os.path.join(td, "quota.lock")
        aq = os.path.join(td, "aquota.user")
        open(aq, "w").close()
        if existing_mode is not None:
            open(lock, "w").close()
            os.chmod(lock, existing_mode)
        s = crgq._render_quota_script_preamble("t", "h", "w") + "exit 0\n"
        s = s.replace(crgq.QUOTA_LOCK_PATH, lock).replace("/aquota.user", aq)
        r = subprocess.run(["bash", "-c", "umask 022\n" + s], capture_output=True, text=True,
                           timeout=30, env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        return lock

    def test_the_lock_is_born_root_only_not_only_chmod_ed_later(self):
        with tempfile.TemporaryDirectory() as td:
            lock = self._run_preamble(td, env=self._no_chmod_env(td))
            self.assertEqual(os.stat(lock).st_mode & 0o777, 0o600)
        with tempfile.TemporaryDirectory() as td:
            lock = os.path.join(td, "quota.lock")
            s = ("set -euo pipefail\numask 022\nquota_fail=0\n"
                 + crgq._render_quota_apply_lock_block().replace(crgq.QUOTA_LOCK_PATH, lock) + "\n")
            r = subprocess.run(["bash", "-c", s], capture_output=True, text=True, timeout=30,
                               env=self._no_chmod_env(td))
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(os.stat(lock).st_mode & 0o777, 0o600)

    def test_the_script_preamble_creates_and_keeps_it_0600(self):
        for existing in (None, 0o644):
            with tempfile.TemporaryDirectory() as td:
                lock = self._run_preamble(td, existing)
                self.assertEqual(os.stat(lock).st_mode & 0o777, 0o600, existing)

    def test_the_push_apply_lock_block_too(self):
        with tempfile.TemporaryDirectory() as td:
            lock = os.path.join(td, "quota.lock")
            open(lock, "w").close()
            os.chmod(lock, 0o644)
            s = ("set -euo pipefail\numask 022\nquota_fail=0\n"
                 + crgq._render_quota_apply_lock_block().replace(crgq.QUOTA_LOCK_PATH, lock)
                 + '\n[ "$quota_fail" -eq 0 ]\n[ "$(umask)" = 0022 ]\n')
            r = subprocess.run(["bash", "-c", s], capture_output=True, text=True, timeout=30)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(os.stat(lock).st_mode & 0o777, 0o600)

    def test_the_quota_units_run_under_umask_0077(self):
        for svc in (crg.render_quota_refresh_service(), crg.render_quota_ceiling_service()):
            self.assertIn("UMask=0077\n", svc)


class TestMarkerRead(unittest.TestCase):
    """Root reads a marker the ACCOUNT owns: a FIFO must never hang a loop."""

    def _is_stream(self, path):
        t0 = time.monotonic()
        r = subprocess.run(["bash", "-c", crgq._render_is_stream_test('"$1"'), "_", path],
                           capture_output=True, text=True, timeout=30)
        return r.returncode == 0, time.monotonic() - t0

    def test_only_a_plain_marker_file_counts(self):
        with tempfile.TemporaryDirectory() as td:
            plain = os.path.join(td, "plain")
            with open(plain, "w") as f:
                f.write("shared-stream\n")
            fifo = os.path.join(td, "fifo")
            os.mkfifo(fifo)
            link = os.path.join(td, "link")
            os.symlink(plain, link)
            self.assertEqual(self._is_stream(plain)[0], True)
            ok, took = self._is_stream(fifo)
            self.assertFalse(ok)
            self.assertLess(took, 10)
            self.assertFalse(self._is_stream(link)[0])

    def test_every_root_loop_uses_the_safe_read(self):
        s = crg.build_apply_script()
        self.assertNotIn('grep -q "shared-stream" "$', s)
        self.assertEqual(s.count(crgq._render_is_stream_test('"$bcf"')), 1 + 2 * 3 + 1)   # #1389: sudo users


if __name__ == "__main__":
    unittest.main()
