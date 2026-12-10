"""#1389 — remove what the #1387 ACL renderer left on subdev's homes.

#1387 gave the ``fleetbackup`` login read access through POSIX ACLs: a
traverse entry on every home and ``.claude``, ``u:fleetbackup:---`` on every
sibling, ``r-x``/``r--`` on the two backup trees, and DEFAULT ACLs on the home,
``.claude`` and every tree dir (so new children inherited them, at any depth).
#1389 reads the trees AS the account instead, so every one of those entries is
now dead weight, and the closed default on the home makes every new top-level
file private whatever the account's umask.

This module removes ONLY entries that name fleetbackup's uid; a foreign ACL is
never touched:

* access ACL: the ``user:<fb>`` entry goes. When no other named entry is left,
  the mask is folded into ``group::`` (group AND mask, never wider) and the ACL
  is written back minimal, which the kernel turns into plain mode bits.
* default ACL: removed whole when it names no other user or group (the shape
  #1387 wrote), otherwise only the ``user:<fb>`` entry goes.

Run as root (the push leg). Race-safe by construction: the walk never resolves
a path. Every inode is opened relative to its parent's fd with ``O_NOFOLLOW``
(``O_PATH`` for non-directories), checked against the ``lstat`` it was chosen
by, and its ACLs are read and written through ``/proc/self/fd/<fd>``, so a
tenant renaming or swapping a path can never redirect a write to another
inode. It never crosses a filesystem. The access ACL is fixed before a
directory's children (the home's traverse entry goes first) and the default
ACL after them (an interrupted run still finds the inheritance next time).

Scope: every entry of the root (``/home``), its children and ``.claude``'s
children, the two trees in full, and every directory whose default ACL still
names fleetbackup (inherited). An inode that refuses the change with EPERM
(immutable or append-only, e.g. david3's root-set ``work-products/cycles``) is
counted as ``left``, never a failure: fleetbackup can no longer traverse the
home to reach it. Only an unexpected write error is a failure (exit 1).

Stdlib only; installed verbatim by ``cli_resource_guards.guard_files()`` and run
as ``python3 -I -S <file> <root> <fleetbackup uid>``.
"""
import errno
import os
import stat
import struct
import sys

ACCESS = "system.posix_acl_access"
DEFAULT = "system.posix_acl_default"
USER, GROUP_OBJ, GROUP, MASK = 0x02, 0x04, 0x08, 0x10
_VERSION = 2
_ENTRY = struct.Struct("<HHI")
# the walk modes: a root entry (a home), its .claude, a backup tree (everything
# below), and any other dir (descended only while it inherits fleetbackup)
_CHILD_MODE = {
    "home": {"uploads": "tree", ".claude": "claude"},
    "claude": {"work-products": "tree"},
}
_LEFT = (errno.EPERM, errno.EROFS)
_SHOW = 20


def parse(raw):
    """The kernel's ACL xattr -> [(tag, perm, id)]; ValueError on anything else."""
    if len(raw) < 4 or (len(raw) - 4) % _ENTRY.size or struct.unpack_from("<I", raw)[0] != _VERSION:
        raise ValueError("not a version-2 POSIX ACL")
    return [_ENTRY.unpack_from(raw, off) for off in range(4, len(raw), _ENTRY.size)]


def pack(entries):
    return struct.pack("<I", _VERSION) + b"".join(_ENTRY.pack(*e) for e in entries)


def without_fb(entries, fb, default):
    """The ACL with fleetbackup's entry removed (see the module docstring):
    ``None`` when nothing names fleetbackup, ``[]`` when a default ACL is to
    be removed whole."""
    if (USER, fb) not in [(t, i) for t, _p, i in entries]:
        return None
    rest = [e for e in entries if (e[0], e[2]) != (USER, fb)]
    if any(t in (USER, GROUP) for t, _p, _i in rest):
        return rest                                   # foreign named entries: mask kept as is
    if default:
        return []
    mask = [p for t, p, _i in rest if t == MASK]
    return [(t, p & mask[0] if t == GROUP_OBJ and mask else p, i)
            for t, p, i in rest if t != MASK]


class Cleanup:
    def __init__(self, fb_uid, out=sys.stdout):
        if fb_uid <= 0:
            raise ValueError("fleetbackup's uid must be a positive number")
        self.fb = fb_uid
        self.out = out
        self.counts = {"cleaned": 0, "left": 0, "skipped": 0, "errors": 0}

    def _note(self, kind, path, why):
        self.counts[kind] += 1
        if self.counts[kind] <= _SHOW:
            self.out.write("  fleetbackup-acl-cleanup: %s %r (%s)\n" % (kind, path, why))

    def _fix(self, fd, path, name):
        proc = "/proc/self/fd/%d" % fd
        try:
            new = without_fb(parse(os.getxattr(proc, name)), self.fb, name == DEFAULT)
        except OSError as e:
            if e.errno not in (errno.ENODATA, errno.EOPNOTSUPP, errno.ENOENT):
                self._note("skipped", path, "read %s: %s" % (name, e.strerror))
            return False
        except ValueError as e:
            self._note("skipped", path, "%s: %s" % (name, e))
            return False
        if new is None:
            return False
        try:
            if new:
                os.setxattr(proc, name, pack(new))
            else:
                os.removexattr(proc, name)
        except OSError as e:
            if e.errno in _LEFT:
                self._note("left", path, "%s: %s, immutable or append-only" % (name, e.strerror))
            elif e.errno != errno.ENOENT:
                self._note("errors", path, "%s: %s" % (name, e.strerror))
            return True
        self.counts["cleaned"] += 1
        return True

    def _names_fb(self, fd):
        try:
            return (USER, self.fb) in [(t, i) for t, _p, i in
                                       parse(os.getxattr("/proc/self/fd/%d" % fd, DEFAULT))]
        except (OSError, ValueError):
            return False

    def visit(self, pfd, name, path, dev, mode):
        try:
            st = os.stat(name, dir_fd=pfd, follow_symlinks=False)
        except FileNotFoundError:
            return
        except OSError as e:          # e.g. a tenant's FUSE mount root cannot even stat
            self._note("skipped", path, e.strerror)
            return
        if stat.S_ISLNK(st.st_mode) or st.st_dev != dev:
            return
        isdir = stat.S_ISDIR(st.st_mode)
        flags = (os.O_RDONLY | os.O_DIRECTORY if isdir else os.O_PATH) | os.O_NOFOLLOW | os.O_CLOEXEC
        try:
            fd = os.open(name, flags, dir_fd=pfd)
        except FileNotFoundError:
            return
        except OSError as e:
            self._note("skipped", path, e.strerror)
            return
        try:
            now = os.fstat(fd)
            if (now.st_dev, now.st_ino) != (st.st_dev, st.st_ino):
                return                # swapped between lstat and open: not the inode we chose
            self._fix(fd, path, ACCESS)
            if not isdir:
                return
            if mode in ("home", "claude", "tree") or self._names_fb(fd):
                try:
                    names = sorted(os.listdir(fd))
                except OSError as e:
                    self._note("skipped", path, e.strerror)
                    names = []
                for child in names:
                    sub = "tree" if mode == "tree" else _CHILD_MODE.get(mode, {}).get(child, "inherit")
                    self.visit(fd, child, path + "/" + child, dev, sub)
            self._fix(fd, path, DEFAULT)
        finally:
            os.close(fd)

    def run(self, root):
        rfd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
        try:
            dev = os.fstat(rfd).st_dev
            for name in sorted(os.listdir(rfd)):
                self.visit(rfd, name, root.rstrip("/") + "/" + name, dev, "home")
        finally:
            os.close(rfd)
        self.out.write("fleetbackup-acl-cleanup: cleaned=%(cleaned)d left=%(left)d "
                       "skipped=%(skipped)d errors=%(errors)d\n" % self.counts)
        return 1 if self.counts["errors"] else 0


def main(argv):
    if len(argv) != 3:
        sys.stderr.write("usage: %s <root> <fleetbackup uid>\n" % argv[0])
        return 64
    sys.setrecursionlimit(10000)
    return Cleanup(int(argv[2])).run(argv[1])


if __name__ == "__main__":
    sys.exit(main(sys.argv))
