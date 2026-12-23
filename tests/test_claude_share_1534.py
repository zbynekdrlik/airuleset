"""#1534: Claude Code is downloaded once per box and linked into the accounts.

The root program runs for real against scratch homes and a scratch release folder (`file://`), with
the test user as the owner of every home; only the download server is replaced.
"""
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

    def publish(self, version, checksum=None):
        d = self.release / version / "linux-x64"
        d.mkdir(parents=True, exist_ok=True)
        data = content(version)
        subprocess.run(["zstd", "-q", "-f", "-o", str(d / "claude.zst")], input=data, check=True)
        (self.release / version / "manifest.json").write_text(json.dumps({"platforms": {"linux-x64": {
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
        bin_dir = self.d / "bin"
        bin_dir.mkdir()
        (bin_dir / "curl").write_text('#!/bin/bash\necho "$*" >> %s/curl.log\nexec /usr/bin/curl "$@"\n' % self.d)
        os.chmod(bin_dir / "curl", 0o755)
        old, os.environ["PATH"] = os.environ["PATH"], "%s:%s" % (bin_dir, os.environ["PATH"])
        self.addCleanup(os.environ.__setitem__, "PATH", old)
        self.assertEqual(self.go(), 0)
        big = [ln for ln in (self.d / "curl.log").read_text().splitlines() if "claude.zst" in ln]
        self.assertEqual(len(big), 1)
        self.assertIn("--limit-rate %d" % share.RATE_BYTES, big[0])

    def test_an_account_that_does_not_use_claude_gets_no_new_version(self):
        """Only a running Claude cleans up old versions, so they would pile up there."""
        a, idle = self.account("a", OLD), self.account("idle", OLD, idle_days=5)
        self.assertEqual(self.go(), 0)
        self.assertTrue((a / NEW).exists())
        self.assertFalse((idle / NEW).exists())
        self.assertEqual(self.inode(a / OLD), self.inode(idle / OLD))      # equal copies are one all the same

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
        self.assertIn("SHA-256", json.loads(Path(self.box.status).read_text())["error"])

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
        self.assertTrue((a / NEW).exists())                       # latest is not known, nothing is taken away
        self.assertEqual(self.store(), [OLD, NEW])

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
        self.assertIn("OnBootSec=20s", timer)
        self.assertIn("OnUnitActiveSec=5min", timer)

    def test_the_program_needs_nothing_but_python(self):
        r = subprocess.run([sys.executable, "-I", "-c", "import ast,sys;"
                            "print(sorted({(n.module if isinstance(n, ast.ImportFrom) else a.name).split('.')[0]"
                            " for n in ast.walk(ast.parse(open(sys.argv[1]).read())) if isinstance(n, (ast.Import, ast.ImportFrom))"
                            " for a in n.names} - set(sys.stdlib_module_names)))", str(ROOT / "claude_share_root.py")],
                           capture_output=True, text=True)
        self.assertEqual(r.stdout.strip(), "[]", r.stderr)


if __name__ == "__main__":
    unittest.main()
