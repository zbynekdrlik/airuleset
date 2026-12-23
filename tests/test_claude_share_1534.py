"""#1534: Claude Code is downloaded once per box and linked into the accounts.

The root program runs for real against scratch homes and a scratch release folder (`file://`), with
the test user as the owner of every home; only the download server is replaced.
"""
import errno
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import claude_share_root as share   # noqa: E402
import cli_claude_share as leaf     # noqa: E402
import cli_disk_guard_root as g     # noqa: E402

NEW, OLD, OLDER = "2.1.357", "2.1.356", "2.1.9"


def content(version):
    return ("claude %s " % version).encode() * 999


class Box(unittest.TestCase):
    """Scratch homes, a scratch store and a scratch release folder."""

    def setUp(self):
        self.d = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, str(self.d), True)
        self.release = self.d / "release"
        for v in (NEW, OLD, OLDER):
            self.publish(v)
        (self.release / "latest").write_text(NEW + "\n")
        self.box = share.Box(base_url=self.release.as_uri(), store=str(self.d / "home" / ".airuleset" / "claude-versions"),
                             status=str(self.d / "status.json"), platform="linux-x64", min_free=0)
        self.accounts = []
        self.log = []
        self.box.say = self.log.append

    def publish(self, version, checksum=None, data=None, built=None):
        d = self.release / version / "linux-x64"
        d.mkdir(parents=True, exist_ok=True)
        data = data or content(version)
        subprocess.run(["zstd", "-q", "-f", "-o", str(d / "claude.zst")], input=data, check=True)
        (self.release / version / "manifest.json").write_text(json.dumps({"buildDate": built, "platforms": {"linux-x64": {
            "binary": "claude", "size": len(data), "checksum": checksum or hashlib.sha256(data).hexdigest()}}}))

    def account(self, name, *versions, idle_days=0):
        home = self.d / "home" / name
        v = home / ".local/share/claude/versions"
        v.mkdir(parents=True)
        for version in versions:
            (v / version).write_bytes(content(version))
        (home / ".claude").mkdir()
        (home / ".claude" / "history.jsonl").write_text("{}")          # grows with every prompt
        used = time.time() - idle_days * 86400
        os.utime(home / ".claude" / "history.jsonl", (used, used))
        self.accounts.append((os.getuid(), str(home)))
        return v

    def go(self):
        return self.box.run(self.accounts)

    def store(self):
        return sorted(p.name for p in Path(self.box.store).iterdir())

    def status(self):
        return json.loads(Path(self.box.status).read_text())

    def requests(self):
        """Every curl call from now on goes through a wrapper that notes it."""
        bin_dir, log = self.d / "bin", self.d / "curl.log"
        bin_dir.mkdir()
        log.touch()
        (bin_dir / "curl").write_text('#!/bin/bash\necho "$*" >> %s\nexec /usr/bin/curl "$@"\n' % log)
        os.chmod(bin_dir / "curl", 0o755)
        p = mock.patch.dict(os.environ, {"PATH": "%s:%s" % (bin_dir, os.environ["PATH"])})
        p.start()
        self.addCleanup(p.stop)
        return lambda word: [ln for ln in log.read_text().splitlines() if word in ln]

    def inode(self, path):
        return os.stat(path).st_ino


class OneDownload(Box):

    def test_a_new_version_is_downloaded_once_and_linked_into_every_account(self):
        a, b = self.account("a", OLD), self.account("b", OLD)
        self.assertEqual(self.go(), 0)
        self.assertEqual((a / NEW).read_bytes(), content(NEW))
        self.assertEqual({self.inode(a / NEW), self.inode(b / NEW)}, {self.inode(Path(self.box.store) / NEW)})
        self.assertEqual(os.stat(a / NEW).st_mode & 0o777, 0o755)
        self.assertEqual(sum("downloaded" in m for m in self.log), 1, self.log)
        self.log.clear()
        self.assertEqual(self.go(), 0)
        self.assertEqual(self.log, [])                       # nothing to do, nothing said

    def test_a_version_that_an_account_already_has_is_not_downloaded(self):
        a, b = self.account("a", NEW), self.account("b", OLD)
        shutil.rmtree(self.release / NEW / "linux-x64")       # the manifest stays, the file is gone
        self.assertEqual(self.go(), 0)
        self.assertEqual(self.inode(a / NEW), self.inode(b / NEW))

    def test_the_speed_is_limited(self):
        """The church's line has 100 Mbit/s and carries the live stream."""
        self.assertLessEqual(share.RATE_BYTES * 8, 50_000_000)
        self.account("a", OLD)
        asked = self.requests()
        self.assertEqual(self.go(), 0)
        big = asked("claude.zst")
        self.assertEqual(len(big), 1)
        self.assertIn("--limit-rate %d " % share.RATE_BYTES, big[0])
        self.assertIn("--max-time ", big[0])
        self.assertIn("--max-filesize %d " % len(content(NEW)), big[0])

    def test_an_account_that_does_not_use_claude_gets_no_new_version(self):
        """Only a running Claude cleans up old versions, so they would pile up there."""
        a, idle = self.account("a", OLD), self.account("idle", OLD, idle_days=5)
        self.assertEqual(self.go(), 0)
        self.assertTrue((a / NEW).exists())
        self.assertFalse((idle / NEW).exists())
        self.assertEqual(self.inode(a / OLD), self.inode(idle / OLD))      # equal copies are one all the same

    def test_an_account_that_never_cleans_up_gets_no_new_version_either(self):
        a = self.account("a", *["2.1.%d" % n for n in range(300, 300 + share.MAX_VERSIONS)])
        asked = self.requests()
        self.assertEqual([self.go(), self.go()], [0, 0])
        self.assertFalse((a / NEW).exists())
        self.assertEqual(len(asked("claude.zst")), 1)                     # it stays in the store for the others

    def test_the_empty_file_of_an_updater_that_was_cut_off_is_replaced(self):
        a, b = self.account("a", OLD), self.account("b", OLD)
        for v, age in ((a, share.EMPTY_S + 60), (b, 5)):                 # in b the updater is at work right now
            (v / NEW).touch()
            os.utime(v / NEW, (time.time() - age,) * 2)
        self.assertEqual(self.go(), 0)
        self.assertEqual((a / NEW).read_bytes(), content(NEW))
        self.assertEqual((b / NEW).stat().st_size, 0)

    def test_nobody_uses_claude_nothing_is_downloaded(self):
        self.account("idle", OLD, idle_days=5)
        self.assertEqual(self.go(), 0)
        self.assertEqual(self.store(), [])


class EqualCopies(Box):

    def test_equal_copies_become_one_file_and_a_single_one_stays(self):
        a, b = self.account("a", OLD, OLDER, NEW), self.account("b", OLD, NEW)
        before = self.inode(a / OLDER)
        self.assertEqual(self.go(), 0)
        self.assertEqual(self.inode(a / OLD), self.inode(b / OLD))
        self.assertEqual((a / OLD).read_bytes(), content(OLD))
        self.assertEqual(self.inode(a / OLDER), before)
        self.assertEqual(self.store(), [OLD, NEW])
        self.assertEqual(sorted(p.name for p in a.iterdir()), [OLD, NEW, OLDER])     # no temporary name left

    def test_a_running_program_goes_on(self):
        """The old file lives until its process ends."""
        a, _b = self.account("a", NEW), self.account("b", NEW)
        with open(a / NEW, "rb") as f:
            self.assertEqual(self.go(), 0)
            self.assertEqual(f.read(), content(NEW))

    def test_a_half_written_file_is_left_alone(self):
        a, b = self.account("a", OLD, NEW), self.account("b", OLD, NEW)
        (b / NEW).write_bytes(content(NEW)[:500])
        self.assertEqual(self.go(), 0)
        self.assertEqual((b / NEW).read_bytes(), content(NEW)[:500])
        self.assertEqual((a / NEW).read_bytes(), content(NEW))

    def test_what_a_cut_off_pass_left_is_cleaned_up(self):
        a, b = self.account("a", OLD, NEW), self.account("b", OLD, NEW)
        self.go()
        (a / OLD).unlink()
        (a / OLD).write_bytes(content(OLD))
        os.link(Path(self.box.store) / OLD, a / (".airuleset-" + OLD))
        for name in ("part", "part.zst"):
            (Path(self.box.store) / name).write_text("half")
        self.assertEqual(self.go(), 0)
        self.assertEqual(sorted(os.listdir(self.box.store)), [OLD, NEW])
        self.assertEqual(sorted(os.listdir(a)), [OLD, NEW])
        self.assertEqual(self.inode(a / OLD), self.inode(b / OLD))

    def test_two_passes_never_run_at_once(self):
        a = self.account("a", OLD)
        fd = os.open(self.box.status + ".lock", os.O_RDWR | os.O_CREAT, 0o600)
        share.fcntl.flock(fd, share.fcntl.LOCK_EX)
        self.assertEqual(self.go(), 0)
        self.assertFalse((a / NEW).exists())
        os.close(fd)

    def test_an_account_cannot_lock_the_job_out(self):
        """Whoever can read a folder can lock it, so the lock is a file only root can open."""
        a = self.account("a", OLD)
        os.makedirs(self.box.store)
        fd = os.open(self.box.store, os.O_RDONLY)
        self.addCleanup(os.close, fd)
        share.fcntl.flock(fd, share.fcntl.LOCK_EX)
        self.assertEqual(self.go(), 0)
        self.assertTrue((a / NEW).exists())
        self.assertEqual(os.stat(self.box.status + ".lock").st_mode & 0o777, 0o600)

    def test_the_files_have_the_age_of_their_versions(self):
        """Claude's clean-up keeps the newest by time; the store takes the newest version first."""
        for v, day in ((OLDER, "2026-10-01"), (OLD, "2026-12-22"), (NEW, "2026-12-23")):
            self.publish(v, built=day + "T08:00:00Z")
        a, _b = self.account("a", OLDER, OLD), self.account("b", OLDER, OLD)
        self.assertEqual(self.go(), 0)
        self.assertEqual(sorted((OLDER, OLD, NEW), key=lambda v: os.stat(a / v).st_mtime), [OLDER, OLD, NEW])

    def test_what_cannot_be_linked_is_not_copied_at_every_pass(self):
        self.account("a", OLD, NEW), self.account("b", OLD, NEW)
        with mock.patch.object(share.os, "link", side_effect=OSError(errno.EXDEV, "Invalid cross-device link")):
            self.go()
            self.log.clear()
            self.go()
        self.assertEqual([m for m in self.log if OLD in m], [])

    def test_a_version_nobody_has_leaves_the_store(self):
        a, b = self.account("a", OLD, NEW), self.account("b", OLD, NEW)
        self.go()
        self.assertEqual(self.store(), [OLD, NEW])
        (a / OLD).unlink()
        self.go()
        self.assertEqual(self.store(), [OLD, NEW])
        (b / OLD).unlink()
        self.go()
        self.assertEqual(self.store(), [NEW])


class NothingWrongGetsIn(Box):

    def test_a_wrong_checksum_is_neither_stored_nor_linked(self):
        self.publish(NEW, checksum="0" * 64)
        a = self.account("a", OLD)
        self.assertEqual(self.go(), 1)
        self.assertEqual(self.store(), [])
        self.assertEqual(sorted(p.name for p in a.iterdir()), [OLD])
        self.assertIn("SHA-256", self.status()["error"])
        self.assertEqual(os.stat(self.box.status).st_mode & 0o777, 0o644)

    def test_a_wrong_download_is_repeated_after_a_pause_not_at_every_pass(self):
        self.publish(NEW, checksum="0" * 64)
        a = self.account("a", OLD)
        asked = self.requests()
        for _ in range(3):
            self.assertEqual(self.go(), 1)
        self.assertEqual(len(asked("claude.zst")), 1)
        self.publish(NEW)
        with mock.patch.object(share.time, "time", return_value=time.time() + share.NEW_AGAIN_S + 1):
            self.assertEqual(self.go(), 0)
        self.assertEqual((a / NEW).read_bytes(), content(NEW))

    def test_a_pass_that_is_cut_off_remembers_what_failed(self):
        self.publish(NEW, checksum="0" * 64)
        self.account("a", OLD)
        with mock.patch.object(self.box, "_share", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            self.go()
        self.assertEqual(list(self.status()["later"]), [NEW])

    def test_a_broken_line_is_no_reason_to_download_at_every_pass(self):
        self.account("a", OLD)
        (self.release / NEW / "linux-x64" / "claude.zst").unlink()
        asked = self.requests()
        self.assertEqual([self.go(), self.go()], [1, 1])
        self.assertEqual(len(asked("claude.zst")), 1)

    def test_without_zstd_the_copies_are_still_joined(self):
        a, b = self.account("a", OLD), self.account("b", OLD)
        with mock.patch.object(share.shutil, "which", return_value=None):
            self.assertEqual(self.go(), 1)
        self.assertIn("zstd", self.status()["error"])
        self.assertEqual(self.inode(a / OLD), self.inode(b / OLD))

    def test_names_that_accounts_invent_cost_a_few_requests_and_the_new_version_comes_first(self):
        fake = ["0.%d.%d" % (n // 50, n % 50) for n in range(300)]
        a, b = self.account("a", OLD, NEW), self.account("b", OLD, NEW)
        for v in (a, b):
            for name in fake:
                (v / name).touch()
        for name in fake:                                # the server knows none of them
            (self.release / name).mkdir()
            (self.release / name / "manifest.json").write_text("{}")
        c = self.account("c", OLD)
        asked = self.requests()
        self.assertEqual(self.go(), 0)
        self.assertEqual((c / NEW).read_bytes(), content(NEW))
        self.assertEqual(self.inode(a / OLD), self.inode(c / OLD))        # three accounts have it: before the invented ones
        self.assertLessEqual(len(asked("manifest.json")), 1 + share.MAX_OLD)
        first = set(self.status()["later"])
        self.assertTrue(first)
        self.go()
        self.assertFalse(first - set(self.status()["later"]))              # not asked again within a day

    def test_a_link_or_a_pipe_in_place_of_a_file_is_never_opened(self):
        a, b = self.account("a", OLD), self.account("b", OLD)
        real = self.d / "secret"
        real.write_bytes(content(NEW))
        (a / NEW).symlink_to(real)
        os.mkfifo(b / NEW)
        folders = [share.Folder.of(os.getuid(), home) for _uid, home in self.accounts]
        self.assertEqual([f.open(NEW, len(content(NEW))) for f in folders], [None, None])      # and comes back at once
        self.assertEqual([f.versions() for f in folders], [[OLD], [OLD]])
        shutil.rmtree(self.release / NEW / "linux-x64")
        self.assertEqual(self.go(), 1)
        self.assertNotIn(NEW, self.store())
        self.publish(NEW)
        self.box.later = {}
        Path(self.box.status).unlink()
        self.assertEqual(self.go(), 0)
        self.assertIn(NEW, self.store())
        self.assertTrue((a / NEW).is_symlink())
        self.assertTrue((b / NEW).is_fifo())

    def test_a_file_whose_owner_or_mode_changed_is_given_out_no_more(self):
        """`chown -R` or `chmod -R` over a home reaches the store's own file through the link."""
        a, b = self.account("a", OLD), self.account("b", OLD)
        self.go()
        for version, text in ((NEW, b"other size"), (OLD, content(OLD)[:-1] + b"X")):
            os.chmod(a / version, 0o775)
            (a / version).write_bytes(text)                             # b runs it as well now
            self.assertEqual((b / version).read_bytes(), text)
        self.assertEqual(self.go(), 0)
        for version in (NEW, OLD):                                      # the old one is downloaded for this
            for v in (a, b):
                self.assertEqual((v / version).read_bytes(), content(version))
                self.assertEqual(self.inode(v / version), self.inode(Path(self.box.store) / version))
            self.assertEqual(os.stat(a / version).st_mode & 0o777, 0o755)
        self.assertEqual(self.status()["bad"], {})
        with mock.patch.object(share.os, "geteuid", return_value=os.geteuid() + 1):
            self.box._tidy()
        self.assertEqual(self.store(), [])

    def test_a_shared_file_that_was_changed_is_replaced_later_when_the_server_does_not_answer(self):
        a, b = self.account("a", OLD), self.account("b", OLD)
        self.go()
        os.chmod(a / NEW, 0o775)
        (a / NEW).write_bytes(b"foreign")
        away = self.release.rename(self.d / "away")
        self.assertEqual(self.go(), 1)
        self.assertEqual((b / NEW).read_bytes(), b"foreign")
        away.rename(self.release)
        self.box = share.Box(**{k: getattr(self.box, k) for k in ("base_url", "store", "status", "platform", "min_free")})
        self.assertEqual(self.go(), 0)
        self.assertEqual({(v / NEW).read_bytes() for v in (a, b)}, {content(NEW)})

    def test_another_file_under_the_same_number_replaces_the_first(self):
        a, b = self.account("a", OLD), self.account("b", OLD)
        self.go()
        second = content(NEW)[:-1] + b"2"
        self.publish(NEW, data=second)
        self.assertEqual(self.go(), 0)
        self.assertEqual({(v / NEW).read_bytes() for v in (a, b)}, {second})

    def test_a_home_on_another_file_system_keeps_its_copies(self):
        a, b = self.account("a", OLD, NEW), self.account("b", OLD, NEW)
        with mock.patch.object(share.os, "link", side_effect=OSError(errno.EXDEV, "Invalid cross-device link")):
            self.assertEqual(self.go(), 0)
        self.assertNotEqual(self.inode(a / OLD), self.inode(b / OLD))
        self.assertEqual((a / OLD).read_bytes(), content(OLD))

    def test_a_changed_file_of_an_account_is_not_taken_over(self):
        """Same size, other bytes: the store takes the real one from the server."""
        a, b = self.account("a", NEW), self.account("b", OLD)
        (a / NEW).write_bytes(content(NEW)[:-1] + b"X")
        self.assertEqual(self.go(), 0)
        self.assertEqual((b / NEW).read_bytes(), content(NEW))
        self.assertEqual((a / NEW).read_bytes(), content(NEW))

    def test_a_folder_that_is_a_link_is_not_followed(self):
        self.account("a", OLD)
        evil = self.account("evil", OLD)
        target = self.d / "elsewhere"
        target.mkdir()
        shutil.rmtree(evil)
        evil.symlink_to(target)
        self.assertEqual(self.go(), 0)
        self.assertEqual(list(target.iterdir()), [])

    def test_a_folder_of_another_owner_is_not_touched(self):
        v = self.account("a", OLD)
        self.accounts = [(os.getuid() + 1, self.accounts[0][1])]
        self.assertEqual(self.go(), 0)
        self.assertEqual(sorted(p.name for p in v.iterdir()), [OLD])

    def test_the_owner_of_every_step_is_checked(self):
        v = self.account("a", OLD)
        real = os.fstat
        for step in (v, v.parent, v.parent.parent, v.parent.parent.parent):
            foreign = os.stat(step).st_ino

            def fstat(fd, foreign=foreign):
                st = real(fd)
                return mock.Mock(st_uid=st.st_uid + 1) if st.st_ino == foreign else st
            with mock.patch.object(share.os, "fstat", side_effect=fstat):
                self.assertIsNone(share.Folder.of(*self.accounts[0]), step)
        self.assertIsNotNone(share.Folder.of(*self.accounts[0]))

    def test_strange_names_are_ignored(self):
        a, b = self.account("a", OLD), self.account("b", OLD)
        for v in (a, b):
            (v / "2.1.356.lock").write_text("x")
            (v / "..data").write_text("x")
        (self.release / "latest").write_text("../../etc\n")
        self.assertEqual(self.go(), 1)
        self.assertEqual(self.store(), [OLD])

    def test_without_the_network_copies_are_still_joined_from_what_is_known(self):
        a, b = self.account("a", OLD), self.account("b", OLD)
        self.go()
        c = self.account("c", OLD)
        shutil.rmtree(self.release)
        self.assertEqual(self.go(), 1)
        self.assertEqual({self.inode(x / OLD) for x in (a, b, c)}, {self.inode(Path(self.box.store) / OLD)})
        for v in (a, b):
            (v / NEW).unlink()
        self.assertEqual(self.go(), 1)
        self.assertEqual(self.store(), [OLD, NEW])                # which one is the latest is not known: nothing goes

    def test_a_full_disk_stops_it_before_the_download(self):
        self.account("a", OLD)
        self.box.min_free = 10 ** 18
        self.assertEqual(self.go(), 1)
        self.assertEqual(self.store(), [])


class Installed(unittest.TestCase):

    def test_every_root_target_gets_the_job(self):
        script = g.build_apply_script(drain=False)
        self.assertIn(Path(ROOT, "claude_share_root.py").read_text(encoding="utf-8").rstrip(), script)
        self.assertIn("systemctl enable --now %s" % leaf.TIMER_UNIT, script)
        self.assertIn("systemctl is-enabled %s" % leaf.TIMER_UNIT, script.split("\nfail=0\n")[1])
        r = subprocess.run(["bash", "-n"], input=script, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_the_service_runs_the_program_alone_and_after_the_network(self):
        files = {p: (c, m) for p, c, m in leaf.guard_files()}
        service, timer = files[leaf.SERVICE_PATH][0], files[leaf.TIMER_PATH][0]
        self.assertIn("ExecStart=/usr/bin/python3 -I %s\n" % leaf.SCRIPT_PATH, service)
        self.assertIn("After=network-online.target", service)
        self.assertIn("RuntimeDirectory=airuleset\nRuntimeDirectoryPreserve=yes\n", service)     # there before the first start
        self.assertIn("OnBootSec=20s", timer)
        self.assertIn("OnUnitActiveSec=5min", timer)

    def test_an_account_the_owner_paused_is_left_alone(self):
        self.assertIn("simap1", g.PAUSED_ACCOUNTS)
        self.assertIn("ExecStart=/usr/bin/python3 -I %s %s\n" % (leaf.SCRIPT_PATH, " ".join(g.PAUSED_ACCOUNTS)),
                      g.build_apply_script())
        people = [mock.Mock(pw_uid=1000 + i, pw_dir="/home/" + n, pw_name=n) for i, n in enumerate(("miva1", "simap1"))]
        with mock.patch.object(share.pwd, "getpwall", return_value=people):
            self.assertEqual(share.accounts(paused=["simap1"]), [(1000, "/home/miva1")])

    def test_the_program_needs_nothing_but_python(self):
        r = subprocess.run([sys.executable, "-I", "-c", "import ast,sys;"
                            "print(sorted({(n.module if isinstance(n, ast.ImportFrom) else a.name).split('.')[0]"
                            " for n in ast.walk(ast.parse(open(sys.argv[1]).read())) if isinstance(n, (ast.Import, ast.ImportFrom))"
                            " for a in n.names} - set(sys.stdlib_module_names)))", str(ROOT / "claude_share_root.py")],
                           capture_output=True, text=True)
        self.assertEqual(r.stdout.strip(), "[]", r.stderr)


if __name__ == "__main__":
    unittest.main()
