"""#1389 — the one-off removal of #1387's ACL entries, against REAL ACLs on
temp files (`nobody` stands in for fleetbackup: a named entry needs a
resolvable uid). Split out of test_fleetbackup_tenant_1389.py (size cap)."""
import errno
import io
import os
import pwd
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import cli_fleetbackup_acl_cleanup as acl  # noqa: E402
from test_fleetbackup_tenant_1389 import NOBODY  # noqa: E402


def _setfacl(*args):
    subprocess.run(["setfacl", *args], check=True, capture_output=True)


def _acl(path, default=False):
    try:
        return acl.parse(os.getxattr(path, acl.DEFAULT if default else acl.ACCESS,
                                     follow_symlinks=False))
    except OSError as e:
        if e.errno == errno.ENODATA:
            return None
        raise


class TestAclCleanup(unittest.TestCase):
    """What #1387's renderer wrote, rebuilt with the same setfacl calls, then
    removed; `nobody` stands in for fleetbackup."""

    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.addCleanup(self._td.cleanup)
        self.root = os.path.join(self._td.name, "home")
        self.h = os.path.join(self.root, "david3")
        for d in ("uploads/sub", ".claude/work-products/cycles", "devel/proj"):
            os.makedirs(os.path.join(self.h, d))
        fb = "u:nobody"
        self.files = {}
        for rel, mode in (("uploads/a", 0o644), ("uploads/sub/p", 0o600),
                          (".claude/work-products/cycles/c", 0o640), ("devel/proj/x", 0o644),
                          (".claude/settings.json", 0o644), ("notes.txt", 0o644)):
            p = os.path.join(self.h, rel)
            with open(p, "w") as f:
                f.write(rel)
            os.chmod(p, mode)
        for p in (self.h, os.path.join(self.h, ".claude")):          # fb_apply + fb_traverse
            _setfacl("-P", "-n", "-d", "-m", fb + ":---,g::---,o::---", p)
            _setfacl("-P", "-m", "g::r-x," + fb + ":--x", p)
        for rel in ("devel", "notes.txt", ".claude/settings.json"):     # fb_close_kids
            _setfacl("-P", "-n", "-m", fb + ":---", os.path.join(self.h, rel))
        for tree in ("uploads", ".claude/work-products"):              # fb_tree
            for d, dirs, files in os.walk(os.path.join(self.h, tree)):
                _setfacl("-P", "-m", "g::---," + fb + ":r-x,d:" + fb + ":r-x,d:g::---,d:o::---", d)
                for name in files:
                    _setfacl("-P", "-n", "-m", fb + ":r--", os.path.join(d, name))
        os.makedirs(os.path.join(self.h, "newdir", "deeper"))           # born under the closed default
        with open(os.path.join(self.h, "newdir", "deeper", "n"), "w") as f:
            f.write("n")

    def run_cleanup(self, uid=NOBODY, **kw):
        out = io.StringIO()
        rc = acl.Cleanup(uid, out=out, **kw).run(self.root)
        return rc, out.getvalue()

    def test_every_entry_naming_fleetbackup_is_gone(self):
        rc, out = self.run_cleanup()
        self.assertEqual(rc, 0, out)
        for d, dirs, files in os.walk(self.root):
            for name in [""] + dirs + files:
                p = os.path.join(d, name) if name else d
                for default in (False, True):
                    entries = _acl(p, default) or []
                    self.assertNotIn(NOBODY, [i for t, _p, i in entries if t == acl.USER], p)
        self.assertRegex(out, r"cleaned=\d+ left=0 skipped=0 errors=0 pending=0")

    def test_acls_collapse_back_to_mode_bits_never_wider(self):
        self.run_cleanup()
        for rel, mode in (("uploads/a", 0o644), ("uploads/sub/p", 0o600),
                          ("notes.txt", 0o644), (".claude/work-products/cycles/c", 0o640)):
            p = os.path.join(self.h, rel)
            self.assertIsNone(_acl(p), rel)
            self.assertEqual(stat.S_IMODE(os.stat(p).st_mode), mode, rel)
        for rel in ("", ".claude", "uploads", "newdir", "newdir/deeper"):
            self.assertIsNone(_acl(os.path.join(self.h, rel)), rel)
        for rel in ("", ".claude"):                    # #1387 created these defaults: gone
            self.assertIsNone(_acl(os.path.join(self.h, rel), default=True), rel)
        for rel in ("uploads", "newdir", "newdir/deeper"):
            # review round 1: elsewhere the base entries stay (a tenant may have
            # set them since); only ours and the mask go, nothing widens
            default = _acl(os.path.join(self.h, rel), default=True)
            self.assertEqual([t for t, _p, _i in default], [1, acl.GROUP_OBJ, 0x20], rel)
            self.assertEqual([p for t, p, _i in default if t != 1], [0, 0], rel)
        # the closed default had stripped group/other from what was born under it:
        # never re-opened (unknowable, the restrictive state stays)
        self.assertEqual(stat.S_IMODE(os.stat(os.path.join(self.h, "newdir", "deeper", "n")).st_mode)
                         & 0o077, 0)
        self.assertEqual(stat.S_IMODE(os.stat(os.path.join(self.h, "uploads")).st_mode) & 0o070, 0)

    def test_a_tree_dir_without_our_default_is_still_walked(self):
        """#1387 could not set its default on an immutable tree dir, but did
        grant the files below it: the trees are walked in full."""
        _setfacl("-k", os.path.join(self.h, "uploads", "sub"))
        self.run_cleanup()
        self.assertIsNone(_acl(os.path.join(self.h, "uploads", "sub", "p")))

    def test_a_home_default_the_tenant_changed_keeps_its_base(self):
        """Review round 2: the whole default goes only in #1387's exact shape;
        a tenant that opened it since keeps its own base entries."""
        _setfacl("-d", "-m", "o::r-x", self.h)
        self.run_cleanup()
        default = _acl(self.h, default=True)
        self.assertEqual([(t, p) for t, p, _i in default if t != 1], [(acl.GROUP_OBJ, 0), (acl.OTHER, 5)])

    def test_a_narrowed_mask_is_never_widened(self):
        p = os.path.join(self.h, "uploads", "a")
        os.chmod(p, 0o604)                       # with an ACL, chmod narrows the MASK only
        self.run_cleanup()
        self.assertEqual(stat.S_IMODE(os.stat(p).st_mode), 0o604)

    def test_a_foreign_acl_is_never_touched(self):
        q = os.path.join(self.h, "devel", "proj", "x")               # never named fleetbackup
        _setfacl("-m", "u:daemon:rw-", q)
        before = os.getxattr(q, acl.ACCESS)
        p = os.path.join(self.h, "uploads", "a")                     # a foreign entry next to ours
        _setfacl("-n", "-m", "u:daemon:rw-,m::r--", p)
        d = os.path.join(self.h, "uploads", "sub")
        _setfacl("-m", "d:u:daemon:r-x", d)
        self.run_cleanup()
        self.assertEqual(os.getxattr(q, acl.ACCESS), before)
        entries = _acl(p)
        self.assertIn((acl.USER, 6, pwd.getpwnam("daemon").pw_uid), entries)
        self.assertIn((acl.MASK, 4, 0xFFFFFFFF), entries)            # mask kept: daemon stays r--
        self.assertNotIn(NOBODY, [i for _t, _p, i in entries])
        default = _acl(d, default=True)
        self.assertIn(pwd.getpwnam("daemon").pw_uid, [i for _t, _p, i in default])
        self.assertNotIn(NOBODY, [i for _t, _p, i in default])

    def test_a_dir_outside_the_inheritance_is_not_walked(self):
        """devel was closed by #1387 but kept no default: nothing below it can
        carry an entry of ours, and a tenant's big tree is never walked."""
        x = os.path.join(self.h, "devel", "proj", "x")
        _setfacl("-m", "u:nobody:r--", x)        # not #1387's: devel/proj was never touched
        self.run_cleanup()
        self.assertIn(NOBODY, [i for _t, _p, i in _acl(x)])
        self.assertIsNone(_acl(os.path.join(self.h, "devel")))

    def test_symlinks_are_never_followed(self):
        outside = os.path.join(self._td.name, "outside")
        os.makedirs(outside)
        target = os.path.join(outside, "t")
        with open(target, "w") as f:
            f.write("t")
        _setfacl("-m", "u:nobody:r--", target, outside)
        os.symlink(outside, os.path.join(self.h, "uploads", "link"))
        os.symlink(target, os.path.join(self.h, "uploads", "flink"))
        self.run_cleanup()
        self.assertIn(NOBODY, [i for _t, _p, i in _acl(target)])
        self.assertIn(NOBODY, [i for _t, _p, i in _acl(outside)])

    def test_an_immutable_inode_is_counted_never_a_failure(self):
        cycles = os.path.join(self.h, ".claude", "work-products", "cycles")
        ino = os.stat(cycles).st_ino

        def refusing(real):
            def call(path, *a, **kw):
                if os.stat(path).st_ino == ino:       # the kernel's answer for an `i` inode
                    raise PermissionError(errno.EPERM, "Operation not permitted")
                return real(path, *a, **kw)
            return call
        with mock.patch.object(acl.os, "setxattr", refusing(os.setxattr)), \
                mock.patch.object(acl.os, "removexattr", refusing(os.removexattr)):
            rc, out = self.run_cleanup()
        self.assertEqual(rc, 0, out)
        self.assertIn("left=2 ", out)                  # its access and its default ACL
        self.assertIn("left %r" % cycles, out)
        self.assertIsNone(_acl(os.path.join(cycles, "c")))           # what is below still cleaned

    def test_an_unexpected_write_error_fails(self):
        def broken(path, *a, **kw):
            raise OSError(errno.EIO, "Input/output error")
        with mock.patch.object(acl.os, "setxattr", broken):
            rc, out = self.run_cleanup()
        self.assertEqual(rc, 1)
        self.assertRegex(out, r"errors=[1-9]")

    def test_a_second_run_changes_nothing(self):
        self.run_cleanup()
        rc, out = self.run_cleanup()
        self.assertEqual(rc, 0)
        self.assertIn("cleaned=0 left=0 skipped=0 errors=0 pending=0", out)

    def test_the_root_listing_and_other_entries(self):
        other = os.path.join(self.root, "ghalarm")                   # fb_foreign_homes' deny
        os.makedirs(other)
        _setfacl("-n", "-m", "u:nobody:---", other)
        loose = os.path.join(self.root, "file")
        with open(loose, "w") as f:
            f.write("x")
        _setfacl("-n", "-m", "u:nobody:---", loose)
        self.run_cleanup()
        self.assertIsNone(_acl(other))
        self.assertIsNone(_acl(loose))

    def test_a_swapped_inode_is_never_written(self):
        """The walk opens relative to the parent fd and checks the inode it
        chose: a path renamed between lstat and open is skipped."""
        c = acl.Cleanup(NOBODY, out=io.StringIO())
        real_open = acl.os.open
        a = os.path.join(self.h, "uploads", "a")
        side = os.path.join(self._td.name, "side")
        with open(side, "w") as f:
            f.write("s")
        _setfacl("-m", "u:nobody:r--", side)

        def swapping_open(name, flags, *args, **kw):
            if name == "a":
                os.rename(a, a + ".old")
                os.link(side, a)
            return real_open(name, flags, *args, **kw)
        with mock.patch.object(acl.os, "open", swapping_open):
            c.run(self.root)
        self.assertIn(NOBODY, [i for _t, _p, i in _acl(side)])

    def test_the_script_runs_standalone(self):
        state = os.path.join(self._td.name, "state")
        os.makedirs(state)
        r = subprocess.run([sys.executable, "-I", "-S", acl.__file__, self.root, str(NOBODY), state, "30"],
                           capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertRegex(r.stdout, r"fleetbackup-acl-cleanup: cleaned=[1-9]\d* left=0")
        self.assertIsNone(_acl(self.h))
        self.assertEqual(os.listdir(state), ["david3"])
        for bad in ([self.root, "0", state, "30"], [self.root, str(NOBODY)]):
            r = subprocess.run([sys.executable, "-I", "-S", acl.__file__, *bad],
                               capture_output=True, text=True, timeout=60)
            self.assertNotEqual(r.returncode, 0, bad)

    def test_a_finished_home_is_never_walked_again(self):
        state = os.path.join(self._td.name, "state")
        os.makedirs(state)
        self.run_cleanup(state=state, budget=30)
        self.assertEqual(os.listdir(state), ["david3"])
        _setfacl("-m", "u:nobody:r--", os.path.join(self.h, "uploads", "a"))
        rc, out = self.run_cleanup(state=state, budget=30)
        self.assertIn("cleaned=0 ", out)
        self.assertIn(NOBODY, [i for _t, _p, i in _acl(os.path.join(self.h, "uploads", "a"))])

    def test_every_home_gets_its_share_of_the_budget(self):
        """Review round 1: one tenant's huge (or growing) tree starved every home
        sorted after it, run after run."""
        other = os.path.join(self.root, "zzz")
        os.makedirs(other)
        _setfacl("-m", "u:nobody:--x", other)
        state = os.path.join(self._td.name, "state")
        os.makedirs(state)
        ticks = iter(range(0, 10 ** 6))

        def clock():                     # david3's walk costs one tick per inode visit
            return next(ticks)
        rc, out = self.run_cleanup(state=state, budget=20, clock=clock)
        self.assertEqual(rc, 0, out)
        self.assertIn("pending=1", out)
        self.assertNotIn("david3", os.listdir(state))
        self.assertIsNone(_acl(other))
        self.assertEqual(os.listdir(state), ["zzz"])
        self.assertIsNone(_acl(self.h))          # the home's own entries go first anyway
        self.assertIsNone(_acl(self.h, default=True))

    def test_a_walk_stops_at_the_depth_cap_and_keeps_the_inheritance(self):
        d = os.path.join(self.h, "newdir")
        for _ in range(acl.MAX_DEPTH + 3):
            d = os.path.join(d, "d")
            os.mkdir(d)
        state = os.path.join(self._td.name, "state")
        os.makedirs(state)
        rc, out = self.run_cleanup(state=state, budget=30)
        self.assertEqual(rc, 0, out)
        self.assertIn("deeper than %d" % acl.MAX_DEPTH, out)
        self.assertEqual(os.listdir(state), [])                       # retried next push
        self.assertIn(NOBODY, [i for _t, _p, i in _acl(os.path.join(self.h, "newdir"), default=True)])
        self.assertIsNone(_acl(os.path.join(self.h, "uploads", "a")))

    def test_another_filesystem_is_never_entered(self):
        real = os.stat
        mnt = os.path.join(self.h, "uploads", "sub")

        def other_dev(path, *a, **kw):
            st = real(path, *a, **kw)
            if path == "sub" and kw.get("dir_fd") is not None:
                return type("S", (), {"st_mode": st.st_mode, "st_dev": st.st_dev + 1,
                                      "st_ino": st.st_ino})()
            return st
        with mock.patch.object(acl.os, "stat", other_dev):
            self.run_cleanup()
        self.assertIn(NOBODY, [i for _t, _p, i in _acl(mnt)])
        self.assertIn(NOBODY, [i for _t, _p, i in _acl(os.path.join(mnt, "p"))])

    def test_a_path_swapped_for_a_symlink_is_never_followed(self):
        outside = os.path.join(self._td.name, "victim")
        with open(outside, "w") as f:
            f.write("v")
        _setfacl("-m", "u:nobody:r--", outside)
        a = os.path.join(self.h, "uploads", "a")
        real_open = acl.os.open

        def swapping_open(name, flags, *args, **kw):
            if name == "a":
                os.rename(a, a + ".old")
                os.symlink(outside, a)
            return real_open(name, flags, *args, **kw)
        with mock.patch.object(acl.os, "open", swapping_open):
            self.run_cleanup()
        self.assertIn(NOBODY, [i for _t, _p, i in _acl(outside)])

    def test_an_inode_that_vanished_is_not_an_error(self):
        def gone(path, *a, **kw):
            raise FileNotFoundError(errno.ENOENT, "No such file or directory")
        with mock.patch.object(acl.os, "setxattr", gone), mock.patch.object(acl.os, "removexattr", gone):
            rc, out = self.run_cleanup()
        self.assertEqual(rc, 0, out)
        self.assertIn("errors=0", out)

    def test_a_long_path_is_cut_in_the_log(self):
        d = os.path.join(self.h, "uploads", "x" * 250)
        os.mkdir(d)
        _setfacl("-m", "u:nobody:r-x", d)
        with mock.patch.object(acl.os, "setxattr", side_effect=PermissionError(errno.EPERM, "x")):
            rc, out = self.run_cleanup()
        self.assertTrue(all(len(ln) < 400 for ln in out.splitlines()), out)


class TestAclFormat(unittest.TestCase):
    def test_parse_refuses_anything_but_a_version_2_acl(self):
        for raw in (b"", b"\x02\x00\x00", b"\x01\x00\x00\x00" + b"\x01\x00\x06\x00\xff\xff\xff\xff",
                    b"\x02\x00\x00\x00\x01"):
            with self.assertRaises(ValueError):
                acl.parse(raw)

    def test_without_fb(self):
        base = [(1, 7, 0xFFFFFFFF), (acl.GROUP_OBJ, 5, 0xFFFFFFFF), (0x20, 5, 0xFFFFFFFF)]
        ours = base[:1] + [(acl.USER, 5, 99)] + base[1:2] + [(acl.MASK, 1, 0xFFFFFFFF)] + base[2:]
        self.assertIsNone(acl.without_fb(base, 99, False))
        self.assertEqual(acl.without_fb(ours, 99, False),
                         [(1, 7, 0xFFFFFFFF), (acl.GROUP_OBJ, 1, 0xFFFFFFFF), (0x20, 5, 0xFFFFFFFF)])
        self.assertEqual(acl.without_fb(ours, 99, True, whole=True),     # group:: r-x: not #1387's,
                         [(1, 7, 0xFFFFFFFF), (acl.GROUP_OBJ, 1, 0xFFFFFFFF), (0x20, 5, 0xFFFFFFFF)])  # folded
        closed = [(1, 7, 0xFFFFFFFF), (acl.USER, 0, 99), (acl.GROUP_OBJ, 0, 0xFFFFFFFF),
                  (acl.MASK, 0, 0xFFFFFFFF), (0x20, 0, 0xFFFFFFFF)]
        self.assertEqual(acl.without_fb(closed, 99, True, whole=True), [])
        # base entries kept; review round 3: the default mask folds into group::
        # (dropping a mask narrower than group:: widened what new files inherit)
        self.assertEqual(acl.without_fb(ours, 99, True),
                         [(1, 7, 0xFFFFFFFF), (acl.GROUP_OBJ, 1, 0xFFFFFFFF), (0x20, 5, 0xFFFFFFFF)])
        open_group = [(1, 7, 0xFFFFFFFF), (acl.USER, 0, 99), (acl.GROUP_OBJ, 5, 0xFFFFFFFF),
                      (acl.MASK, 5, 0xFFFFFFFF), (0x20, 0, 0xFFFFFFFF)]
        self.assertEqual(acl.without_fb(open_group, 99, True, whole=True),   # group open: not #1387's
                         [(1, 7, 0xFFFFFFFF), (acl.GROUP_OBJ, 5, 0xFFFFFFFF), (0x20, 0, 0xFFFFFFFF)])
        foreign = ours[:2] + [(acl.USER, 4, 7)] + ours[2:]
        self.assertEqual(acl.without_fb(foreign, 99, False), [e for e in foreign if e[2] != 99])
        self.assertEqual(acl.without_fb(foreign, 99, True, whole=True), [e for e in foreign if e[2] != 99])


if __name__ == "__main__":
    unittest.main()
