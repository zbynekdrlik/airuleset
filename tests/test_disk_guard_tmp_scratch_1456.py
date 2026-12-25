"""#1456 — the narrow root rung for stale project scratch in /tmp (dev1/dev2).

The rendered root script runs against a scratch /tmp + a fake /proc, with a
logging `setpriv` stub on PATH (the real rm runs as the test user). Every
removal condition (shape, declared owner, idle bound, no cwd/root/exe/fd/mmap
holder) is driven both ways, the holder scan fails CLOSED (review round 1), plus the wiring into the #841 root apply: only hosts
flagged `tmp_scratch` get the unit, the #895 drain stays off on the
workstations, and the owners are the host's declared project accounts.
"""
import os
import pwd
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import cli_disk_guard_root as g            # noqa: E402
import cli_disk_guard_tmp_scratch as ts    # noqa: E402
import cli_fleet                           # noqa: E402

ME = pwd.getpwuid(os.getuid()).pw_name
DAY = 24 * 3600

# The rm drops to the owner's uid/gid with setpriv (no PAM, works in the
# sandboxed unit); the stub checks that shape, then runs the rm as the test user.
SETPRIV = ('echo "setpriv $*" >> "$LOG"\n'
           'case "$1:$2:$3:$4" in --reuid=*:--regid=*:--init-groups:--) ;; *) exit 9 ;; esac\n'
           '[ -n "${NODELETE:-}" ] && { echo "rm: cannot remove: Permission denied" >&2; exit 0; }\n'
           'shift 4; exec "$@"\n')
# PATH wrappers that fail ONE call shape and pass every other call through.
WRAP = {
    "find_idle": ('case "$*" in *FINDERR*-mmin*) exit 1 ;; esac\nexec /usr/bin/find "$@"\n', "find"),
    "find_scan": ('case "$*" in *"-printf L"*) exit 2 ;; esac\nexec /usr/bin/find "$@"\n', "find"),
    "cat_maps": ('exit 2\n', "cat"),
    "stat_mount": ('case "$1 $2 $3" in "-c %d "*MOUNTED*) echo 99999; exit 0 ;; esac\n'
                   'exec /usr/bin/stat "$@"\n', "stat"),
}


def _age(path, seconds):
    """Set mtime of path and everything under it `seconds` in the past."""
    t = time.time() - seconds
    for dirpath, dirnames, filenames in os.walk(path, topdown=False):
        for n in filenames:
            os.utime(os.path.join(dirpath, n), (t, t), follow_symlinks=False)
        os.utime(dirpath, (t, t))


class _Rung(unittest.TestCase):

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.tmp = self.base / "tmp"
        self.proc = self.base / "proc"
        self.run_dir = self.base / "run"
        self.log = self.run_dir / "drain.log"
        self.calls = self.base / "calls.log"
        for d in (self.tmp, self.proc):
            d.mkdir()
        self.bin = self.base / "bin"
        self.bin.mkdir()
        self.stub("setpriv", SETPRIV)
        self.add_pid(1)

    def stub(self, name, body):
        stub = self.bin / name
        stub.write_text("#!/bin/bash\n" + body)
        stub.chmod(0o755)

    def wrap(self, key):
        body, name = WRAP[key]
        self.stub(name, body)

    def add_pid(self, pid, cwd="/", fds=(), maps="55-56 r-xp 0 08:02 1 /usr/bin/bash\n",
                exe="/usr/bin/bash"):
        p = self.proc / str(pid)
        (p / "fd").mkdir(parents=True)
        os.symlink(str(cwd), p / "cwd")
        os.symlink("/", p / "root")
        os.symlink(str(exe), p / "exe")
        for i, target in enumerate(fds):
            os.symlink(str(target), p / "fd" / str(i))
        (p / "maps").write_text(maps)

    def cand(self, name, idle=DAY):
        d = self.tmp / name
        (d / "target" / "debug").mkdir(parents=True)
        (d / "target" / "debug" / "lib.so").write_bytes(b"x" * 4096)
        (d / "Cargo.toml").write_text("[package]\n")
        _age(d, idle)
        return d

    def script(self, accounts=None):
        s = ts.render_script([ME] if accounts is None else accounts,
                             str(self.log), str(self.run_dir))
        for old, new in (("tmp_root=/tmp\n", "tmp_root=%s\n" % self.tmp),
                         ("proc=/proc\n", "proc=%s\n" % self.proc)):
            self.assertEqual(s.count(old), 1, old)
            s = s.replace(old, new)
        return s

    def run_rung(self, accounts=None, **env):
        self.calls.write_text("")
        e = dict(os.environ, PATH="%s:/usr/bin:/bin" % self.bin,
                 LOG=str(self.calls), **env)
        r = subprocess.run(["bash", "-c", self.script(accounts)], env=e,
                           capture_output=True, text=True, timeout=60)
        journal = self.log.read_text() if self.log.exists() else ""
        return r, journal, self.calls.read_text()


class _Keeps(_Rung):

    def assertKept(self, d, tag, accounts=None):
        r, journal, calls = self.run_rung(accounts)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertTrue(d.exists(), journal)
        self.assertIn("%s %s" % (tag, d), journal)
        self.assertNotIn("setpriv", calls)
        self.assertNotIn("DELETED", journal)


class TestRemoves(_Rung):

    def test_stale_unheld_declared_scratch_is_removed_as_its_owner(self):
        d = self.cand("cargo-mutants-devbridge-DKs1xz.tmp")
        r, journal, calls = self.run_rung()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertFalse(d.exists(), journal)
        self.assertIn("DELETED %s (cargo-mutants owner=%s" % (d, ME), journal)
        self.assertRegex(journal, r"bytes=\d{4,}")
        st = d.parent.stat()   # the dir is gone; its parent has the same test owner
        self.assertIn("setpriv --reuid=%d --regid=%d --init-groups -- rm -rf "
                      "--one-file-system -- %s" % (os.getuid(), st.st_gid, d), calls)
        self.assertIn("DELETED", r.stdout)   # also reaches the systemd journal

    def test_dry_mode_only_journals(self):
        d = self.cand("cargo-mutants-a.tmp")
        _r, journal, calls = self.run_rung(AIRULESET_DGTMP_DRY="1")
        self.assertTrue(d.exists())
        self.assertIn("WOULD-DELETE %s" % d, journal)
        self.assertNotIn("setpriv", calls)


class TestKeeps(_Keeps):

    def test_a_process_cwd_inside_keeps_it(self):
        d = self.cand("cargo-mutants-cwd.tmp")
        self.add_pid(4242, cwd=d / "target")
        self.assertKept(d, "SKIP-BUSY")

    def test_a_process_cwd_at_the_dir_itself_keeps_it(self):
        d = self.cand("cargo-mutants-bare.tmp")
        self.add_pid(4242, cwd=d)
        self.assertKept(d, "SKIP-BUSY")

    def test_an_open_fd_inside_keeps_it(self):
        d = self.cand("cargo-mutants-fd.tmp")
        self.add_pid(4243, fds=["pipe:[1]", d / "target" / "debug" / "lib.so"])
        self.assertKept(d, "SKIP-BUSY")

    def test_an_mmap_inside_keeps_it(self):
        d = self.cand("cargo-mutants-map.tmp")
        self.add_pid(4244, maps="7f00-7f10 r-xp 00000000 08:02 12345    %s\n"
                     % (d / "target" / "debug" / "lib.so"))
        self.assertKept(d, "SKIP-BUSY")

    def test_a_recent_write_deep_inside_keeps_it(self):
        d = self.cand("cargo-mutants-live.tmp")
        os.utime(d / "target" / "debug" / "lib.so", None)   # now
        self.assertKept(d, "SKIP-RECENT")

    def test_just_under_the_idle_bound_keeps_it(self):
        d = self.cand("cargo-mutants-young.tmp", idle=ts.IDLE_HOURS * 3600 - 600)
        self.assertKept(d, "SKIP-RECENT")

    def test_an_undeclared_owner_keeps_it(self):
        d = self.cand("cargo-mutants-foreign.tmp")
        self.assertKept(d, "SKIP-OWNER", accounts=["someone-else"])

    def test_no_declared_account_keeps_everything(self):
        d = self.cand("cargo-mutants-none.tmp")
        self.assertKept(d, "SKIP-OWNER", accounts=[])

    def test_an_unreadable_proc_keeps_everything(self):
        d = self.cand("cargo-mutants-blind.tmp")
        for p in self.proc.iterdir():
            for f in sorted(p.rglob("*"), reverse=True):
                f.unlink() if (f.is_symlink() or f.is_file()) else f.rmdir()
            p.rmdir()
        r, journal, calls = self.run_rung()
        self.assertEqual(r.returncode, 0)
        self.assertTrue(d.exists())
        self.assertIn("SKIP-ALL", journal)
        self.assertNotIn("setpriv", calls)


class TestShapes(_Rung):

    def test_only_a_declared_directory_shape_is_touched(self):
        outside = self.base / "home-uploads"
        outside.mkdir()
        (outside / "keep.txt").write_text("owner data")
        _age(outside, DAY)
        os.symlink(str(outside), self.tmp / "cargo-mutants-link.tmp")
        (self.tmp / "cargo-mutants-file.tmp").write_text("x")
        other = self.cand("other-build.tmp")
        tgz = self.tmp / "cargo-mutants-x.tgz"
        tgz.write_bytes(b"x")
        for p in (self.tmp / "cargo-mutants-file.tmp", tgz):
            _age(p, DAY)
        r, journal, calls = self.run_rung()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue((outside / "keep.txt").exists())
        self.assertTrue((self.tmp / "cargo-mutants-link.tmp").is_symlink())
        self.assertTrue((self.tmp / "cargo-mutants-file.tmp").exists())
        self.assertTrue(other.exists())
        self.assertTrue(tgz.exists())
        self.assertNotIn("setpriv", calls)
        self.assertIn("no candidate", r.stdout)

    def test_the_shape_table_is_the_narrow_one(self):
        self.assertEqual(ts.SCRATCH_SHAPES, (("cargo-mutants", "cargo-mutants-*.tmp"),))
        s = ts.render_script(["devbridge"], "/run/airuleset/x.log", "/run/airuleset")
        s = "\n".join(ln for ln in s.splitlines() if not ln.startswith("#"))
        self.assertNotIn("/home", s)
        self.assertNotIn(".tgz", s)
        self.assertIn("--init-groups -- \\\n          rm -rf --one-file-system -- \"$d\"", s)


class TestReviewRound1(_Keeps):
    """Review round 1 of #1456: every check must have teeth, and the holder
    scan must fail CLOSED."""

    def test_an_exe_inside_keeps_it(self):
        d = self.cand("cargo-mutants-exe.tmp")
        self.add_pid(4245, exe=d / "target" / "debug" / "lib.so")
        self.assertKept(d, "SKIP-BUSY")

    def test_a_find_error_in_the_idle_walk_keeps_it(self):
        d = self.cand("cargo-mutants-FINDERR.tmp")
        self.wrap("find_idle")
        self.assertKept(d, "SKIP-RECENT")

    def test_another_device_keeps_it(self):
        d = self.cand("cargo-mutants-MOUNTED.tmp")
        self.wrap("stat_mount")
        self.assertKept(d, "SKIP-MOUNT")

    def test_a_control_character_name_is_never_journalled_raw(self):
        d = self.cand("cargo-mutants-a\nDELETED x.tmp")
        r, journal, calls = self.run_rung()
        self.assertTrue(d.exists())
        self.assertIn("SKIP-NAME", journal)
        self.assertEqual([ln for ln in journal.splitlines() if "DELETED" in ln
                          and "SKIP-NAME" not in ln], [])
        self.assertNotIn("setpriv", calls)

    def test_a_failed_scan_producer_skips_everything(self):
        for key in ("find_scan", "cat_maps"):
            with self.subTest(key=key):
                d = self.cand("cargo-mutants-%s.tmp" % key.replace("_", "-"))
                self.add_pid(5000 + len(key), cwd=d)
                self.wrap(key)
                r, journal, calls = self.run_rung()
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertTrue(d.exists(), journal)
                self.assertIn("SKIP-ALL holder scan incomplete", journal)
                self.assertNotIn("setpriv", calls)
                (self.bin / WRAP[key][1]).unlink()

    def test_a_holder_among_many_processes_is_still_seen(self):
        # 20 000 pids overflowed one find argv (E2BIG) and the holder was lost
        d = self.cand("cargo-mutants-crowd.tmp")
        for pid in range(10000, 30000):
            p = self.proc / str(pid)
            (p / "fd").mkdir(parents=True)
            os.symlink("/", p / "cwd")
            (p / "maps").write_text("")
        self.add_pid(30001, cwd=d / "target")
        self.assertKept(d, "SKIP-BUSY")

    def test_a_holder_with_thousands_of_names_is_never_lost(self):
        # #1562: the list went through a pipe into grep -q; the hit was lost in 7 of 10 runs
        d = self.cand("cargo-mutants-a.tmp")
        self.add_pid(4711, fds=[d / "target"] + [self.tmp / ("cargo-mutants-b%d.tmp" % i) / "x" for i in range(2500)])
        for _ in range(6):
            r, journal, _calls = self.run_rung(AIRULESET_DGTMP_DRY="1")
            self.assertIn("SKIP-BUSY %s" % d, journal, r.stderr)
            self.assertNotIn("WOULD-DELETE", journal)


class TestRemoveFails(_Rung):

    def test_a_dir_still_present_after_rm_is_a_fail_with_its_reason(self):
        d = self.cand("cargo-mutants-stuck.tmp")
        r, journal, calls = self.run_rung(NODELETE="1")
        self.assertTrue(d.exists())
        self.assertIn("FAIL %s" % d, journal)
        self.assertIn("Permission denied", journal)
        self.assertNotIn("DELETED", journal)

    def test_what_can_go_goes_although_something_else_cannot(self):
        # #1562: `rm ... | head -n 1` killed rm at its second message, and most of the tree stayed
        d = self.cand("cargo-mutants-part.tmp")
        for i in range(30):
            (d / ("locked%d" % i)).mkdir()
            (d / ("locked%d" % i) / "f").write_text("x")
            (d / ("locked%d" % i)).chmod(0o555)
            self.addCleanup(lambda p=d / ("locked%d" % i): p.exists() and p.chmod(0o755))
        for i in range(300):
            (d / ("free%d" % i) / "deep").mkdir(parents=True)
        _age(d, DAY)
        _r, journal, _calls = self.run_rung()
        self.assertEqual([p.name for p in d.glob("free*")] if d.exists() else [], [], journal)


class TestUnits(unittest.TestCase):

    def test_the_service_is_sandboxed_and_the_timer_hourly(self):
        svc = ts.render_service()
        for line in ("ProtectSystem=strict", "ProtectHome=read-only",
                     "ReadWritePaths=/tmp -/run/airuleset", "NoNewPrivileges=yes",
                     "ExecStart=/bin/bash %s" % ts.SCRIPT_PATH):
            self.assertIn(line + "\n", svc)
        self.assertNotIn("PrivateTmp", svc)
        self.assertIn("OnUnitActiveSec=1h\n", ts.render_timer_unit())


class TestWiring(unittest.TestCase):

    def test_workstations_get_the_rung_and_keep_the_drain_off(self):
        by = {h["name"]: h for h in cli_fleet.DISK_GUARD_ROOT_HOSTS}
        for name in ("dev1", "dev2"):
            self.assertIs(by[name].get("tmp_scratch"), True, name)
            self.assertIs(by[name].get("drain"), False, name)
        for name in ("subdev", "gatekeeper"):
            self.assertFalse(by[name].get("tmp_scratch"), name)

    def test_owners_are_the_hosts_declared_accounts(self):
        dev1 = ts.accounts_on_host("dev1")
        self.assertIn("devbridge", dev1)
        self.assertNotIn("newlevel", dev1)
        self.assertNotIn("root", dev1)
        self.assertNotIn("pz-server", dev1)          # a subdev account
        self.assertEqual(ts.accounts_on_host("x", {"a": {"host": "x"}, "b": {"host": "y"}}),
                         ["a"])

    def test_apply_installs_the_unit_only_when_asked(self):
        on = g.build_apply_script(drain=False, journal_max="2G", tmp_scratch=["devbridge"])
        off = g.build_apply_script(drain=False, journal_max="2G")
        for s in (on, off):
            self.assertNotIn(g.DRAIN_SCRIPT_PATH, s)  # #1223: drain stays off
        self.assertIn(ts.SCRIPT_PATH, on)
        self.assertIn("systemctl enable --now %s" % ts.TIMER_UNIT, on)
        self.assertIn("tmp-scratch timer not enabled", on)
        self.assertIn("owners=(devbridge)", on)
        self.assertNotIn(ts.SCRIPT_PATH, off)
        self.assertNotIn(ts.TIMER_UNIT, off)

    def test_provision_renders_the_host_accounts(self):
        seen = []

        def fake_run(argv, **_kw):
            seen.append(argv[-1])
            return subprocess.CompletedProcess(argv, 0, "", "")

        hosts = [h for h in cli_fleet.DISK_GUARD_ROOT_HOSTS if h["name"] in ("dev1", "subdev")]
        self.assertEqual(g.provision_disk_guard_root(hosts=hosts, run=fake_run), [])
        dev1, subdev = seen
        self.assertTrue(dev1.startswith("sudo -n bash -c "))
        self.assertIn(ts.SCRIPT_PATH, dev1)
        self.assertIn("devbridge", dev1)
        self.assertNotIn(ts.SCRIPT_PATH, subdev)

    def test_the_drain_reuses_the_shared_journal_line(self):
        self.assertIn(ts.JOURNAL_FN, g.render_drain_script())
        self.assertIn(ts.JOURNAL_FN, ts.render_script([], "/l", "/r"))


class TestApplyRuns(unittest.TestCase):
    """The whole root apply with the rung, under the #1223 scratch-root harness."""

    def test_apply_writes_and_enables_the_rung(self):
        import test_disk_guard_root_apply_1223 as h
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)
        root = base / "root"
        (root / "etc").mkdir(parents=True)
        (root / "etc" / "logrotate.conf").write_text("include /etc/logrotate.d\n")
        bindir = base / "bin"
        bindir.mkdir()
        for name, body in h.STUBS.items():
            p = bindir / name
            p.write_text("#!/bin/bash\n" + body)
            p.chmod(0o755)
        log = base / "calls.log"
        log.write_text("")
        script = g.build_apply_script(drain=False, journal_max="2G", tmp_scratch=["devbridge"])
        for prefix in h.PREFIXES:
            script = script.replace(prefix, str(root) + prefix)
        e = dict(os.environ, PATH="%s:/usr/bin:/bin" % bindir, LOG=str(log))
        r = subprocess.run(["bash", "-c", script], env=e, capture_output=True,
                           text=True, timeout=120)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        installed = root / ts.SCRIPT_PATH.lstrip("/")
        self.assertEqual(oct(installed.stat().st_mode & 0o777), "0o755")
        self.assertIn("owners=(devbridge)", installed.read_text())
        self.assertIn("systemctl enable --now %s" % ts.TIMER_UNIT, log.read_text())
        self.assertIn("systemctl is-enabled %s" % ts.TIMER_UNIT, script)


if __name__ == "__main__":
    unittest.main()
