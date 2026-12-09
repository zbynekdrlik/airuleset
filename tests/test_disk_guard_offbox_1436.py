"""#1436: leftovers of off-box builds in a build account's ``~/tmp`` age out under pressure.

dev2 (4.12.2026): 151 G in ``newlevel@dev2:~/tmp``, 976 ``david3-*`` entries (``-dist``,
``-ex``, ``-fl``, ``-npmcache``, ``*.tgz``, ``*.log``) left by subdev streams' off-box
builds (``# frontline-access <user> #4253`` keys); no rung covered ``~/tmp``.
"""
import fcntl
import os
import shutil
import socket
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from watchdog import disk_guard as dg
from watchdog import disk_guard_home_tmp as ob
from watchdog import disk_guard_stale_build as sb

DAY = 86400
NOW = time.time() + 30 * DAY     # real ctimes sit ~30 d before NOW, whatever the date
KEYS = ("# frontline-access david3 #4253\n"
        "ssh-ed25519 AAAAkey david3@subdev-frontline\n"
        "# frontline-access montalu2 #4253\n"
        "ssh-ed25519 AAAAkey montalu2@subdev\n"
        "ssh-ed25519 AAAAkey zbynek-windows\n")


def _age(path, days):
    t = NOW - days * DAY
    paths = [path]
    if os.path.isdir(path) and not os.path.islink(path):
        for root, dirs, files in os.walk(path):
            paths += [os.path.join(root, n) for n in dirs + files]
    for p in sorted(paths, key=len, reverse=True):     # children before their dir
        os.utime(p, (t, t), follow_symlinks=False)


def _home(keys=KEYS):
    tmp = tempfile.TemporaryDirectory()
    home = Path(tmp.name)
    (home / ".ssh").mkdir()
    if keys is not None:
        (home / ".ssh" / "authorized_keys").write_text(keys)
    (home / "tmp").mkdir()
    return tmp, home


def _build_dir(home, name, days=30):
    d = home / "tmp" / name
    nm = d / "frontline" / "node_modules" / "pkg" / "lib"
    nm.mkdir(parents=True)
    (nm / "index.js").write_bytes(b"x" * 1000)
    (d / "frontline" / "package.json").write_text("{}")
    _age(str(d), days)
    return d


def _file(home, name, days=30, size=500):
    f = home / "tmp" / name
    f.write_bytes(b"z" * size)
    _age(str(f), days)
    return f


class TestDiscovery(unittest.TestCase):
    def setUp(self):
        tmp, self.home = _home()
        self.addCleanup(tmp.cleanup)

    def rows(self, live=lambda p: False):
        return ob.discover(str(self.home), NOW, live_fn=live)

    def candidates(self):
        return sorted(r["path"] for r in self.rows() if r["reason"] is None)

    def test_tenants_come_from_the_accounts_frontline_access_markers(self):
        self.assertEqual(ob.tenants(str(self.home)), {"david3", "montalu2"})

    def test_old_tenant_leftovers_are_candidates(self):
        d = _build_dir(self.home, "david3-10030-ex")
        t = _file(self.home, "david3-10030-dist-head.tgz")
        log = _file(self.home, "montalu2-9400-export.log")
        self.assertEqual(self.candidates(), sorted([str(d), str(t), str(log)]))

    def test_other_names_are_never_rows(self):
        for name in ("head-app.tar", "red-cf0.tar", "d3-10161-export.log",
                     "david30-x", "david3", "david-1-ex", "zbynek-windows-notes"):
            _file(self.home, name)
        self.assertEqual(self.rows(), [])

    def test_no_marker_means_no_candidates(self):
        tmp, home = _home(keys="ssh-ed25519 AAAAkey zbynek-windows\n")
        self.addCleanup(tmp.cleanup)
        _build_dir(home, "david3-1-ex")
        self.assertEqual(ob.discover(str(home), NOW, live_fn=lambda p: False), [])

    def test_no_authorized_keys_and_no_tmp_mean_no_rows(self):
        tmp, home = _home(keys=None)
        self.addCleanup(tmp.cleanup)
        self.assertEqual(ob.discover(str(home), NOW, live_fn=lambda p: False), [])
        (home / "tmp").rmdir()
        (home / ".ssh" / "authorized_keys").write_text(KEYS)
        self.assertEqual(ob.discover(str(home), NOW, live_fn=lambda p: False), [])

    def test_a_young_entry_gives_no_row(self):
        _build_dir(self.home, "david3-11004-chk", days=3)
        _file(self.home, "david3-11004-export.log", days=1)
        self.assertEqual(self.rows(), [])

    def test_a_fresh_second_level_child_keeps_the_entry(self):
        d = _build_dir(self.home, "david3-fl")
        fresh = d / "frontline" / "package.json"
        os.utime(fresh, (NOW - DAY, NOW - DAY))
        self.assertEqual(self.rows(), [])

    def test_a_git_checkout_is_kept_with_a_reason(self):
        top = _build_dir(self.home, "david3-9258u6c-apk")
        (top / ".git").mkdir()
        nested = _build_dir(self.home, "david3-5-ex")
        (nested / "frontline" / ".git").mkdir()
        _age(str(top), 30)
        _age(str(nested), 30)
        rows = {r["path"]: r["reason"] for r in self.rows()}
        self.assertEqual(set(rows), {str(top), str(nested)})
        self.assertTrue(all(r and "git" in r for r in rows.values()), rows)

    def test_a_symlink_is_never_a_candidate(self):
        outside = tempfile.TemporaryDirectory()
        self.addCleanup(outside.cleanup)
        os.symlink(outside.name, self.home / "tmp" / "david3-link")
        self.assertEqual(self.candidates(), [])

    def test_an_entry_in_live_use_is_kept(self):
        d = _build_dir(self.home, "david3-10030-ex")
        rows = self.rows(live=lambda p: p == str(d))
        self.assertEqual([(r["path"], r["reason"]) for r in rows], [(str(d), "in live use")])

    def test_the_plan_runs_from_the_drain_level_only(self):
        _build_dir(self.home, "david3-10030-ex")
        with mock.patch("cli_live_snapshot.batch_checker", return_value=lambda p: False):
            self.assertEqual(ob.plan(str(self.home), NOW, None, dg._norm_action,
                                     box_class_fn=lambda: "workstation"), [])
            for level in ("drain", "critical"):
                rows = ob.plan(str(self.home), NOW, level, dg._norm_action,
                               box_class_fn=lambda: "workstation")
                self.assertEqual([(r["cls"], r["kind"]) for r in rows],
                                 [("home-tmp", "delete")])

    def test_a_discovery_error_is_a_skip_row_never_a_crash(self):
        with mock.patch.object(ob, "discover", side_effect=PermissionError("denied")):
            rows = ob.plan(str(self.home), NOW, "critical", dg._norm_action)
        self.assertEqual([r["kind"] for r in rows], ["skip"])

    def test_a_fresh_copy_of_an_old_entry_is_never_a_candidate(self):
        """cp -a / cp -al keep the old mtimes; the copy's ctime is now (review r1)."""
        real_now = time.time()
        old = self.home / "tmp" / "david3-1-ex"
        (old / "frontline").mkdir(parents=True)
        (old / "frontline" / "a.js").write_bytes(b"x" * 100)
        t = real_now - 30 * DAY
        for q in (old / "frontline" / "a.js", old / "frontline", old):
            os.utime(q, (t, t))
        shutil.copytree(old, self.home / "tmp" / "david3-2-ex", copy_function=shutil.copy2)
        linked = self.home / "tmp" / "david3-3-ex"
        shutil.copytree(old, linked, copy_function=os.link)
        for q in (linked / "frontline", linked):
            os.utime(q, (t, t))
        rows = ob.discover(str(self.home), real_now, live_fn=lambda p: False)
        self.assertEqual([r["path"] for r in rows], [])
        self.assertIsNone(ob.reclaimable_bytes(str(linked), real_now))

    def test_a_marker_for_the_account_itself_or_without_a_key_is_no_tenant(self):
        import pwd
        me = pwd.getpwuid(os.getuid()).pw_name
        (self.home / ".ssh" / "authorized_keys").write_text(
            "# frontline-access %s #1\nssh-ed25519 AAAAkey x\n"
            "# frontline-access david #4253\n"
            "# frontline-access david3 #4253\nssh-ed25519 AAAAkey d3\n" % me)
        self.assertEqual(ob.tenants(str(self.home)), {"david3"})

    def test_a_socket_entry_is_never_a_candidate(self):
        path = str(self.home / "tmp" / "david3-sock")
        srv = socket.socket(socket.AF_UNIX)
        self.addCleanup(srv.close)
        srv.bind(path)
        os.utime(path, (NOW - 30 * DAY,) * 2)
        self.assertEqual(self.candidates(), [])

    def test_an_interrupted_reclaim_is_picked_up_again(self):
        d = _build_dir(self.home, ".offbox-reclaim-david3-1-ex", days=0)
        self.assertEqual(self.candidates(), [str(d)])

    def test_a_siblings_unlink_never_makes_a_hard_linked_file_young(self):
        """Unlinking one link bumps the shared inode's ctime (review r2): a file with
        other links is aged by mtime; a fresh cp -al copy still shows in its dirs."""
        old = NOW - 30 * DAY
        shared = os.stat_result((0o100644, 1, 1, 2, 0, 0, 10, old, old, NOW))
        alone = os.stat_result((0o100644, 1, 1, 1, 0, 0, 10, old, old, NOW))
        folder = os.stat_result((0o040755, 1, 1, 2, 0, 0, 10, old, old, NOW))
        self.assertEqual(ob._age(shared), old)
        self.assertEqual(ob._age(alone), NOW)
        self.assertEqual(ob._age(folder), NOW)

    def test_a_commented_out_key_declares_no_tenant(self):
        (self.home / ".ssh" / "authorized_keys").write_text(
            "# frontline-access david3 #4253\n# ssh-ed25519 AAAAkey d3\n"
            "# frontline-access montalu2 #4253\n"
            'command="cd /x && run",restrict ssh-ed25519 AAAAkey m2\n')
        self.assertEqual(ob.tenants(str(self.home)), {"montalu2"})

    def test_a_top_level_file_linked_elsewhere_is_never_a_candidate(self):
        src = self.home / "kept.tgz"
        src.write_bytes(b"k" * 500)
        os.utime(src, (NOW - 30 * DAY,) * 2)
        os.link(src, self.home / "tmp" / "david3-9.tgz")
        self.assertEqual(self.candidates(), [])
        self.assertIsNone(ob.reclaimable_bytes(str(self.home / "tmp" / "david3-9.tgz"), NOW))

    def test_a_certificate_key_under_a_marker_declares_its_tenant(self):
        (self.home / ".ssh" / "authorized_keys").write_text(
            "# frontline-access david3 #4253\n"
            "ssh-ed25519-cert-v01@openssh.com AAAAcert d3\n")
        self.assertEqual(ob.tenants(str(self.home)), {"david3"})


class TestExecution(unittest.TestCase):
    def setUp(self):
        tmp, self.home = _home()
        self.addCleanup(tmp.cleanup)
        self.dir = _build_dir(self.home, "david3-10030-ex")
        self.action = {"cls": ob.CLS, "kind": "delete", "path": str(self.dir), "bytes": 0,
                       "tmp_root": os.path.realpath(self.home / "tmp")}    # #1451

    def act(self, live=False):
        with mock.patch("cli_target_purge._target_in_live_use", return_value=live):
            return dg._perform_action(self.action, now=NOW)

    def test_the_rung_passes_the_fence_and_is_re_checked_at_act_time(self):
        self.assertIn(ob.CLS, dg.RECLAIMABLE_CLASSES)
        self.assertIn(ob.CLS, sb.GUARDED_CLASSES)

    def test_the_executor_deletes_an_old_entry_and_reports_its_bytes(self):
        blocks = sum(os.lstat(os.path.join(r, n)).st_blocks * 512
                     for r, _d, fs in os.walk(self.dir) for n in fs)
        self.assertEqual(self.act(), blocks)
        self.assertFalse(self.dir.exists())

    def test_a_file_entry_is_deleted_too(self):
        f = _file(self.home, "david3-10030-dist-head.tgz", size=700)
        self.action["path"] = str(f)
        blocks = os.lstat(f).st_blocks * 512
        self.assertGreater(blocks, 0)
        self.assertEqual(self.act(), blocks)
        self.assertFalse(f.exists())

    def test_a_deep_file_written_since_the_plan_refuses(self):
        deep = self.dir / "frontline" / "node_modules" / "pkg" / "lib" / "index.js"
        os.utime(deep, (NOW - DAY, NOW - DAY))
        self.assertEqual(self.act(), -1)
        self.assertTrue(self.dir.exists())

    def test_a_deep_git_dir_refuses(self):
        (self.dir / "frontline" / "node_modules" / "pkg" / ".git").mkdir()
        _age(str(self.dir), 30)
        self.assertEqual(self.act(), -1)
        self.assertTrue(self.dir.exists())

    def test_an_unreadable_dir_refuses(self):
        locked = self.dir / "frontline" / "node_modules" / "pkg"
        with mock.patch.object(ob.os, "walk") as walk:
            walk.side_effect = lambda *a, **k: (k["onerror"](PermissionError(13, "denied", str(locked))),
                                                iter(()))[1]
            self.assertEqual(self.act(), -1)
        self.assertTrue(self.dir.exists())

    def test_a_process_inside_since_the_plan_refuses(self):
        self.assertEqual(self.act(live=True), -1)
        self.assertTrue(self.dir.exists())

    def test_an_entry_that_became_a_symlink_refuses(self):
        outside = tempfile.TemporaryDirectory()
        self.addCleanup(outside.cleanup)
        link = self.home / "tmp" / "david3-7-ex"
        os.symlink(outside.name, link)
        self.action["path"] = str(link)
        self.assertEqual(self.act(), -1)
        self.assertTrue(os.path.isdir(outside.name))

    def test_a_held_build_lock_refuses(self):
        lock = self.dir / ".lock"
        lock.write_bytes(b"")
        _age(str(self.dir), 30)
        fd = os.open(lock, os.O_RDONLY)
        self.addCleanup(os.close, fd)
        fcntl.flock(fd, fcntl.LOCK_EX)
        self.assertEqual(self.act(), -1)
        self.assertTrue(self.dir.exists())

    def test_a_free_build_lock_is_taken_and_the_entry_goes(self):
        (self.dir / ".lock").write_bytes(b"")
        _age(str(self.dir), 30)
        self.assertGreater(self.act(), 0)
        self.assertFalse(self.dir.exists())
        self.assertEqual(sorted(os.listdir(self.home / "tmp")), [])

    def test_hard_linked_bytes_count_only_when_the_last_link_goes(self):
        twin = self.home / "tmp" / "david3-10030-ex2"
        shutil.copytree(self.dir, twin, copy_function=os.link)
        _age(str(twin), 30)
        self.assertEqual(self.act(), 0)
        self.action["path"] = str(twin)
        self.assertGreater(self.act(), 0)

    def test_an_entry_past_the_walk_cap_refuses(self):
        with mock.patch.object(ob, "MAX_WALK_ENTRIES", 3):
            self.assertEqual(self.act(), -1)
        self.assertTrue(self.dir.exists())

    def test_a_dir_this_account_cannot_write_refuses(self):
        real = os.access
        locked = str(self.dir / "frontline" / "node_modules")
        with mock.patch.object(ob.os, "access",
                               side_effect=lambda p, m: p != locked and real(p, m)):
            self.assertEqual(self.act(), -1)
        self.assertTrue(self.dir.exists())

    def test_an_rm_that_fails_after_the_rename_is_finished_by_the_next_act(self):
        def broken(_p):
            raise OSError("rm failed")
        with mock.patch("cli_target_purge._target_in_live_use", return_value=False):
            root = os.path.realpath(self.home / "tmp")
            with self.assertRaises(OSError):
                ob.reclaim(str(self.dir), NOW, broken, tmp_root=root)
            left = self.home / "tmp" / (ob.RECLAIM_PREFIX + self.dir.name)
            self.assertTrue(left.is_dir())
            rows = ob.discover(str(self.home), NOW, live_fn=lambda p: False)
            self.assertEqual([r["path"] for r in rows], [str(left)])
            removed = []
            self.assertGreater(ob.reclaim(str(left), NOW, lambda p: removed.append(p),
                                          tmp_root=root), 0)
        self.assertEqual(removed, [str(left)])

    def test_the_row_says_when_the_entry_last_changed(self):
        rows = ob.discover(str(self.home), NOW, live_fn=lambda p: False)
        self.assertRegex(rows[0]["why"], r"last change \d{4}-\d{2}-\d{2}")

    def test_a_copy_into_a_deep_dir_since_the_plan_refuses(self):
        """The poll reads two levels; a fresh cp -al three levels down is the act's."""
        rows = ob.discover(str(self.home), NOW, live_fn=lambda p: False)
        self.assertEqual([r["path"] for r in rows], [str(self.dir)])
        real_now = time.time()
        deep = self.dir / "frontline" / "node_modules" / "pkg"
        os.link(deep / "lib" / "index.js", deep / "copy.js")
        with mock.patch("cli_target_purge._target_in_live_use", return_value=False):
            self.assertEqual(ob.reclaim(str(self.dir), real_now, lambda p: None,
                                        tmp_root=os.path.realpath(self.home / "tmp")), -1)


class TestLadder(unittest.TestCase):
    def setUp(self):
        """The #1436 tenant semantics, whatever this host's own box class (#786)."""
        p = mock.patch.object(dg, "_default_box_class", return_value="workstation")
        p.start()
        self.addCleanup(p.stop)

    def test_the_rung_is_in_the_pressure_ladder_before_the_journal(self):
        with tempfile.TemporaryDirectory() as td:
            pressure = [n for n, _ in dg._default_planners(td, NOW, level="critical")]
            prevention = [n for n, _ in dg._prevention_planners(td, NOW)]
        self.assertIn("home-tmp", pressure)
        self.assertLess(pressure.index("home-tmp"), pressure.index("journal"))
        self.assertIn("home-tmp", prevention)      # #1451: gated by its own level

    def test_the_ladder_row_reaches_the_executor_end_to_end(self):
        tmp, home = _home()
        self.addCleanup(tmp.cleanup)
        d = _build_dir(home, "david3-10030-ex")
        planners = [(lab, p) for lab, p in dg._default_planners(str(home), NOW, level="critical")
                    if lab == "home-tmp"]
        status = {"worst_pct": 91, "dim": "bytes", "mounts": [], "level": "critical"}
        with mock.patch("cli_live_snapshot.batch_checker", return_value=lambda p: False), \
                mock.patch("cli_target_purge._target_in_live_use", return_value=False):
            logs = dg.execute_drain(status, str(home), planners, lambda: 91,
                                    lambda a: dg._perform_action(a, now=NOW),
                                    geteuid_fn=lambda: 1000, now=NOW,
                                    log_path=str(home / "disk-guard.log"))
        self.assertFalse(d.exists())
        self.assertTrue(any("DELETE" in ln and str(d) in ln for ln in logs), logs)
        journal = list((home / ".claude" / "disk-guard").glob("deletions-*.jsonl"))
        self.assertEqual(len(journal), 1)
        self.assertIn(str(d), journal[0].read_text())


if __name__ == "__main__":
    unittest.main()
