"""#1451: every stale top-level entry of a stream account's ``~/tmp`` ages out.

david3@subdev (7.-9.12.2026): 450 entries, 14 G in ``~/tmp/<ticket>/``; 413 had no
file newer than 2 d and no ``.git``, yet no rung read them: the #1436 rung only
took ``<tenant>-*`` names declared in ``authorized_keys``. On a shared-stream box
the rung is now by LOCATION: any entry idle 2 d, at any level (review: the quota
ceiling follows usage, #1380, so "90 % of the quota" was permanently true). Elsewhere
the #1436 tenant entries keep their 7 d / 80 % rule.
"""
import os
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from watchdog import disk_guard as dg
from watchdog import disk_guard_home_tmp as ht

DAY = 86400


def SHARED():
    return "shared-stream"


def OTHER():
    return "workstation"


def _age(path, seconds_ago, now):
    t = now - seconds_ago
    paths = [path]
    if os.path.isdir(path) and not os.path.islink(path):
        for root, dirs, files in os.walk(path):
            paths += [os.path.join(root, n) for n in dirs + files]
    for p in sorted(paths, key=len, reverse=True):
        os.utime(p, (t, t), follow_symlinks=False)


class _Home(unittest.TestCase):
    """A scratch home whose ``~/tmp`` holds stream-style ``<ticket>/`` scratch.
    ``now`` sits 30 d after the files' real ctimes, so ctime never reads young."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        (self.home / "tmp").mkdir()
        (self.home / ".ssh").mkdir()
        self.now = time.time() + 30 * DAY

    def entry(self, name, days):
        d = self.home / "tmp" / name
        (d / "box" / "logs").mkdir(parents=True)
        (d / "box" / "logs" / "run.log").write_bytes(b"l" * 2000)
        (d / "BOX1_DONE").write_text("ok\n")
        _age(str(d), days * DAY, self.now)
        return d

    def rows(self, shared=True, live=lambda p: False):
        return ht.discover(str(self.home), self.now, live_fn=live, shared=shared)

    def candidates(self, **kw):
        return [r["path"] for r in self.rows(**kw) if r["reason"] is None]


class TestSharedStreamDiscovery(_Home):
    def test_any_old_entry_of_a_stream_account_is_a_candidate(self):
        a = self.entry("10030s2", 3)
        b = self.entry("bandit-11146.json", 5)
        self.assertEqual(sorted(self.candidates()), sorted([str(a), str(b)]))

    def test_the_shared_floor_is_two_days(self):
        self.assertEqual(ht.SHARED_MIN_AGE_DAYS, 2)
        self.entry("11183", 1)
        self.assertEqual(self.rows(), [])

    def test_a_tenant_box_keeps_the_seven_day_name_rule(self):
        self.entry("10030s2", 3)
        self.assertEqual(self.rows(shared=False), [])

    def test_a_fresh_file_two_levels_down_keeps_the_entry(self):
        d = self.entry("11138", 5)
        os.utime(d / "box" / "logs", (self.now - 3600,) * 2)
        self.assertEqual(self.rows(), [])

    def test_a_worktree_inside_is_kept(self):
        d = self.entry("11139", 5)
        (d / "dev-r1").mkdir()
        (d / "dev-r1" / ".git").write_text("gitdir: /x/.git/worktrees/dev-r1\n")
        _age(str(d), 5 * DAY, self.now)
        rows = self.rows()
        self.assertEqual([r["path"] for r in rows], [str(d)])
        self.assertIn("git", rows[0]["reason"])

    def test_an_entry_with_a_live_cwd_inside_is_kept(self):
        d = self.entry("11222", 5)
        proc = subprocess.Popen(["sleep", "60"], cwd=str(d / "box"))
        self.addCleanup(proc.wait)
        self.addCleanup(proc.kill)
        rows = ht.discover(str(self.home), self.now, shared=True)
        self.assertEqual([(r["path"], r["reason"]) for r in rows], [(str(d), "in live use")])

    def test_candidates_come_oldest_first(self):
        mid = self.entry("b-mid", 4)
        old = self.entry("c-old", 9)
        new = self.entry("a-new", 3)
        with mock.patch("cli_live_snapshot.batch_checker", return_value=lambda p: False):
            rows = ht.plan(str(self.home), self.now, "critical", dg._norm_action,
                           box_class_fn=SHARED)
        self.assertEqual([r["path"] for r in rows], [str(old), str(mid), str(new)])
        self.assertTrue(all(r["floor_days"] == 2 for r in rows), rows)

    def test_a_bare_or_separate_git_dir_is_kept(self):
        """``git clone --bare`` / ``--separate-git-dir`` hold no ``.git`` entry (review 1)."""
        bare = self.entry("x.git", 5)
        for name in ("objects", "refs"):
            (bare / name).mkdir()
        (bare / "HEAD").write_text("ref: refs/heads/main\n")
        nested = self.entry("11000", 5)
        for name in ("objects", "refs"):
            (nested / "repo.git" / name).mkdir(parents=True)
        (nested / "repo.git" / "HEAD").write_text("ref: refs/heads/main\n")
        _age(str(bare), 5 * DAY, self.now)
        _age(str(nested), 5 * DAY, self.now)
        rows = {r["path"]: r["reason"] for r in self.rows()}
        self.assertEqual(set(rows), {str(bare), str(nested)})
        self.assertTrue(all(r and "repository" in r for r in rows.values()), rows)
        deep = self.entry("11001", 5)
        for name in ("objects", "refs"):
            (deep / "box" / "logs" / "r.git" / name).mkdir(parents=True)
        (deep / "box" / "logs" / "r.git" / "HEAD").write_text("x\n")
        _age(str(deep), 5 * DAY, self.now)
        self.assertIsNone(ht.reclaimable_bytes(str(deep), self.now, min_age_days=2))

    def test_an_entry_holding_a_mount_point_is_kept_without_a_stat(self):
        d = self.entry("sshfs-box", 5)
        mounts = {str(d / "box")}
        with mock.patch.object(ht, "mount_points", return_value=mounts), \
                mock.patch.object(ht, "_shallow_keep", side_effect=AssertionError("stat")):
            rows = self.rows()
        self.assertEqual([(r["path"], r["reason"]) for r in rows],
                         [(str(d), "holds a mount point")])

    def test_mount_points_reads_the_kernel_table(self):
        table = self.home / "mountinfo"
        table.write_text(
            "22 1 8:1 / / rw - ext4 /dev/sda1 rw\n"
            "90 22 0:50 / %s/tmp/my\\040box rw - fuse.sshfs h:/ rw\n"
            "91 22 0:51 / %s/devel rw - nfs h:/d rw\n" % (self.home, self.home))
        self.assertEqual(ht.mount_points(str(self.home / "tmp"), mountinfo=str(table)),
                         {"%s/tmp/my box" % self.home})
        self.assertIsNone(ht.mount_points("/", mountinfo=str(self.home / "nope")))

    def test_a_symlinked_tmp_or_entry_is_never_read(self):
        uploads = self.home / "uploads"
        (uploads / "docs").mkdir(parents=True)
        (uploads / "docs" / "contract.pdf").write_bytes(b"p" * 100)
        _age(str(uploads), 30 * DAY, self.now)
        os.symlink(uploads / "docs", self.home / "tmp" / "docs")
        self.assertEqual(self.rows(), [])
        (self.home / "tmp").rename(self.home / "tmp-real")
        os.symlink(uploads, self.home / "tmp")
        self.assertEqual(self.rows(), [])
        self.assertTrue((uploads / "docs" / "contract.pdf").exists())


class TestLevelGate(_Home):
    def plan(self, level, box_class_fn):
        with mock.patch("cli_live_snapshot.batch_checker", return_value=lambda p: False):
            return ht.plan(str(self.home), self.now, level, dg._norm_action,
                           box_class_fn=box_class_fn)

    def test_a_stream_box_reclaims_at_any_level(self):
        self.entry("10030s2", 3)
        for level in (None, "ok", "notice", "drain", "critical"):
            self.assertEqual([r["cls"] for r in self.plan(level, SHARED)], ["home-tmp"], level)

    def test_a_tenant_box_keeps_the_drain_level(self):
        (self.home / ".ssh" / "authorized_keys").write_text(
            "# frontline-access david3 #4253\nssh-ed25519 AAAAkey d3\n")
        self.entry("david3-1-ex", 8)
        self.assertEqual(self.plan("notice", OTHER), [])
        for level in ("drain", "critical"):
            self.assertEqual(len(self.plan(level, OTHER)), 1, level)

    def test_the_prevention_ladder_carries_the_rung(self):
        """subdev: quota 90 %, room > 1 GiB, fs 69 % = no drain, only prevention."""
        with tempfile.TemporaryDirectory() as td:
            names = [n for n, _ in dg._prevention_planners(td, self.now)]
        self.assertIn("home-tmp", names)

    def test_an_unreadable_mount_table_is_a_skip_row(self):
        self.entry("10030s2", 3)
        with mock.patch.object(ht, "mount_points", return_value=None):
            rows = self.plan("critical", SHARED)
        self.assertEqual([r["kind"] for r in rows], ["skip"])


class TestAct(_Home):
    def setUp(self):
        super().setUp()
        self.dir = self.entry("10030s2", 3)
        self.root = os.path.realpath(self.home / "tmp")
        self.action = {"cls": ht.CLS, "kind": "delete", "path": str(self.dir),
                       "bytes": 0, "floor_days": 2, "tmp_root": self.root}

    def act(self):
        with mock.patch("cli_target_purge._target_in_live_use", return_value=False):
            return dg._perform_action(self.action, now=self.now)

    def test_the_plans_floor_reaches_the_act(self):
        self.assertGreater(self.act(), 0)
        self.assertFalse(self.dir.exists())

    def test_without_a_floor_the_act_keeps_the_seven_day_rule(self):
        del self.action["floor_days"]
        self.assertEqual(self.act(), -1)
        self.assertTrue(self.dir.exists())

    def test_a_dir_on_another_filesystem_refuses(self):
        real = os.lstat
        inner = str(self.dir / "box")

        def lstat(p, *a, **k):
            st = real(p, *a, **k)
            if str(p) == inner:
                return os.stat_result((st.st_mode, st.st_ino, st.st_dev + 1) + tuple(st)[3:])
            return st
        with mock.patch.object(ht.os, "lstat", side_effect=lstat):
            self.assertEqual(self.act(), -1)
        self.assertTrue(self.dir.exists())

    def test_the_plan_carries_its_real_tmp_root(self):
        with mock.patch("cli_live_snapshot.batch_checker", return_value=lambda p: False):
            rows = ht.plan(str(self.home), self.now, None, dg._norm_action,
                           box_class_fn=SHARED)
        self.assertEqual([r["tmp_root"] for r in rows], [self.root])

    def test_no_tmp_root_or_a_system_one_refuses(self):
        for root in (None, "", "/tmp", "/var/tmp", str(self.home / "devel")):
            self.action["tmp_root"] = root
            self.assertEqual(self.act(), -1, root)
        self.assertTrue(self.dir.exists())

    def test_the_system_tmp_is_never_a_tmp_root(self):
        """Even an action whose path really sits in it (the /tmp rungs own /tmp)."""
        for root in ("/tmp", "/var/tmp"):
            self.assertFalse(ht.in_real_tmp(root + "/cargo-mutants-x.tmp", root), root)
        self.assertTrue(ht.in_real_tmp(str(self.dir), self.root))

    def test_an_entry_reached_through_a_symlinked_parent_refuses(self):
        link = self.home / "via"
        os.symlink(self.home / "tmp", link)
        self.action["path"] = str(link / self.dir.name)
        self.assertEqual(self.act(), -1)
        self.assertTrue(self.dir.exists())

    def test_an_entry_on_another_filesystem_than_tmp_refuses(self):
        real = os.lstat
        parent = str(self.home / "tmp")

        def lstat(p, *a, **k):
            st = real(p, *a, **k)
            if str(p) == parent:
                return os.stat_result((st.st_mode, st.st_ino, st.st_dev + 1) + tuple(st)[3:])
            return st
        with mock.patch.object(ht.os, "lstat", side_effect=lstat):
            self.assertEqual(self.act(), -1)
        self.assertTrue(self.dir.exists())

    def test_an_entry_outside_the_real_tmp_refuses(self):
        other = self.home / "devel" / "keep"
        other.mkdir(parents=True)
        _age(str(other), 30 * DAY, self.now)
        self.action["path"] = str(other)
        self.assertEqual(self.act(), -1)
        self.assertTrue(other.exists())


if __name__ == "__main__":
    unittest.main()
