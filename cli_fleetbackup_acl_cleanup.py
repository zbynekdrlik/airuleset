"""#1389 — remove what the #1387 ACL renderer left on subdev's homes.

#1387 gave the ``fleetbackup`` login read access through POSIX ACLs: a
traverse entry on every home and ``.claude``, ``u:fleetbackup:---`` on every
sibling, ``r-x``/``r--`` on the two backup trees, and DEFAULT ACLs on the home,
``.claude`` and every tree dir (so new children inherited them, at any depth).
#1389 reads the trees AS the account instead, so every one of those entries is
dead weight, and the closed default on the home makes every new top-level file
private whatever the account's umask.

Only entries that name fleetbackup's uid are touched; a foreign ACL never is:

* access ACL: the ``user:<fb>`` entry goes. When no other named entry is left,
  the mask is folded into ``group::`` (group AND mask, never wider) and the ACL
  is written back minimal, which the kernel turns into plain mode bits.
* default ACL on a home and its ``.claude`` (where #1387 created it): removed
  whole only in the exact shape #1387 wrote (no other named entry, ``group::``
  and ``other::`` both ``---``); that hands new files back to the umask, the
  pre-#1387 state (a tenant that chose exactly that shape since cannot be told
  apart). Anywhere else, and on any other shape, only ``user:<fb>`` goes and,
  once no named entry is left, the default mask is folded into ``group::``
  like an access mask: the base entries stay, never wider.

Run as root (the push leg). The walk never resolves a path: every inode is
opened relative to its parent's fd with ``O_NOFOLLOW`` (``O_PATH`` for
non-directories), checked against the ``lstat`` it was chosen by, and its ACLs
are read and written through ``/proc/self/fd/<fd>``, so a tenant renaming or
swapping a path can never redirect a write to another inode. It never crosses
a filesystem, never goes deeper than ``MAX_DEPTH``, and gives every unfinished
home an equal share of the time budget, so one tenant's big tree costs only
its own home's share (a syscall that blocks, e.g. on a hung FUSE daemon,
still holds the whole run until the push leg's hard timeout). The ACLs of a
home, its ``.claude`` and the trees are fixed before their children (they are
walked on every run anyway); a dir reached only through inheritance has its
default fixed after every child was visited (an incomplete subtree keeps the
inheritance that leads the next run back), so progress stays between runs.

Scope: every entry of the root (``/home``), its children and ``.claude``'s
children, the two trees in full, and every directory whose default ACL still
names fleetbackup. Best effort beyond that: an inode the old renderer reached
that has since been moved elsewhere is not hunted for (it grants nothing: the
home's traverse entry is gone). A home whose walk completed is recorded in the
state dir and never walked again. An inode that refuses the change with EPERM
(immutable or append-only, e.g. david3's root-set ``work-products/cycles``) is
counted as ``left``, never a failure. Only an unexpected write error fails
(exit 1).

Stdlib only; installed verbatim by ``cli_resource_guards.guard_files()`` and run
as ``python3 -I -S <file> <root> <fleetbackup uid> <state dir> <budget s>``.
"""
import errno
import os
import stat
import struct
import sys
import time

ACCESS = "system.posix_acl_access"
DEFAULT = "system.posix_acl_default"
USER, GROUP_OBJ, GROUP, MASK, OTHER = 0x02, 0x04, 0x08, 0x10, 0x20
MAX_DEPTH = 64                  # below the home; #1387's trees are shallow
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


class _OutOfTime(Exception):
    pass


def parse(raw):
    """The kernel's ACL xattr -> [(tag, perm, id)]; ValueError on anything else."""
    if len(raw) < 4 or (len(raw) - 4) % _ENTRY.size or struct.unpack_from("<I", raw)[0] != _VERSION:
        raise ValueError("not a version-2 POSIX ACL")
    return [_ENTRY.unpack_from(raw, off) for off in range(4, len(raw), _ENTRY.size)]


def pack(entries):
    return struct.pack("<I", _VERSION) + b"".join(_ENTRY.pack(*e) for e in entries)


def without_fb(entries, fb, default, whole=False):
    """The ACL with fleetbackup's entry removed (see the module docstring):
    ``None`` when nothing names fleetbackup, ``[]`` when a default ACL is to
    be removed whole (``whole``: a home or its .claude)."""
    if (USER, fb) not in [(t, i) for t, _p, i in entries]:
        return None
    rest = [e for e in entries if (e[0], e[2]) != (USER, fb)]
    if any(t in (USER, GROUP) for t, _p, _i in rest):
        return rest                                   # foreign named entries: mask kept as is
    if default and whole and all(p == 0 for t, p, _i in rest if t in (GROUP_OBJ, OTHER)):
        return []
    mask = [p for t, p, _i in rest if t == MASK]
    return [(t, p & mask[0] if t == GROUP_OBJ and mask else p, i)
            for t, p, i in rest if t != MASK]


class Cleanup:
    def __init__(self, fb_uid, out=sys.stdout, state=None, budget=None, clock=time.monotonic):
        if fb_uid <= 0:
            raise ValueError("fleetbackup's uid must be a positive number")
        self.fb = fb_uid
        self.out = out
        self.state = state
        self.budget = budget
        self.clock = clock
        self.deadline = None
        self.counts = {"cleaned": 0, "left": 0, "skipped": 0, "errors": 0, "pending": 0}

    def _note(self, kind, path, why):
        self.counts[kind] += 1
        if self.counts[kind] <= _SHOW:
            shown = path if len(path) <= 200 else path[:200] + "..."
            self.out.write("  fleetbackup-acl-cleanup: %s %r (%s)\n" % (kind, shown, why))

    def _fix(self, fd, path, name, whole=False):
        proc = "/proc/self/fd/%d" % fd
        try:
            new = without_fb(parse(os.getxattr(proc, name)), self.fb, name == DEFAULT, whole)
        except OSError as e:
            if e.errno not in (errno.ENODATA, errno.EOPNOTSUPP, errno.ENOENT):
                self._note("skipped", path, "read %s: %s" % (name, e.strerror))
            return
        except ValueError as e:
            self._note("skipped", path, "%s: %s" % (name, e))
            return
        if new is None:
            return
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
            return
        self.counts["cleaned"] += 1

    def _names_fb(self, fd):
        try:
            return (USER, self.fb) in [(t, i) for t, _p, i in
                                       parse(os.getxattr("/proc/self/fd/%d" % fd, DEFAULT))]
        except (OSError, ValueError):
            return False

    def visit(self, pfd, name, path, dev, mode, depth=0):
        """-> True when this inode and everything below it was visited."""
        if self.deadline is not None and self.clock() > self.deadline:
            raise _OutOfTime()
        try:
            st = os.stat(name, dir_fd=pfd, follow_symlinks=False)
        except FileNotFoundError:
            return True
        except OSError as e:          # e.g. a tenant's FUSE mount root cannot even stat
            self._note("skipped", path, e.strerror)
            return False
        if stat.S_ISLNK(st.st_mode) or st.st_dev != dev:
            return True
        isdir = stat.S_ISDIR(st.st_mode)
        flags = (os.O_RDONLY | os.O_DIRECTORY if isdir else os.O_PATH) | os.O_NOFOLLOW | os.O_CLOEXEC
        try:
            fd = os.open(name, flags, dir_fd=pfd)
        except FileNotFoundError:
            return True
        except OSError as e:
            self._note("skipped", path, e.strerror)
            return False
        try:
            now = os.fstat(fd)
            if (now.st_dev, now.st_ino) != (st.st_dev, st.st_ino):
                return False          # swapped between lstat and open: not the inode we chose
            self._fix(fd, path, ACCESS)
            walked = mode in ("home", "claude", "tree")              # on every run
            if isdir and walked:
                self._fix(fd, path, DEFAULT, whole=mode in ("home", "claude"))
            if not isdir or not (walked or self._names_fb(fd)):
                return True
            if depth >= MAX_DEPTH:
                self._note("skipped", path, "deeper than %d" % MAX_DEPTH)
                return False
            complete = True
            try:
                with os.scandir(fd) as it:
                    for entry in it:
                        sub = "tree" if mode == "tree" else _CHILD_MODE.get(mode, {}).get(entry.name, "inherit")
                        complete = self.visit(fd, entry.name, path + "/" + entry.name, dev, sub,
                                              depth + 1) and complete
            except OSError as e:
                self._note("skipped", path, e.strerror)
                complete = False
            if complete and not walked:
                self._fix(fd, path, DEFAULT)
            return complete
        finally:
            os.close(fd)

    def _done(self, name):
        return self.state is not None and os.path.exists(os.path.join(self.state, name))

    def run(self, root):
        rfd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
        try:
            dev = os.fstat(rfd).st_dev
            names = [n for n in sorted(os.listdir(rfd)) if not self._done(n)]
            start = self.clock()
            for i, name in enumerate(names):
                if self.budget is not None:   # an equal share of what is left for every home to go
                    left = self.budget - (self.clock() - start)
                    self.deadline = self.clock() + max(left, 0) / (len(names) - i)
                before = (self.counts["errors"], self.counts["skipped"])
                try:
                    complete = self.visit(rfd, name, root.rstrip("/") + "/" + name, dev, "home")
                except _OutOfTime:
                    self.counts["pending"] += 1
                    continue
                clean = before == (self.counts["errors"], self.counts["skipped"])
                if complete and clean and self.state is not None:   # never walked again
                    with open(os.path.join(self.state, name), "w"):
                        pass
        finally:
            os.close(rfd)
        self.out.write("fleetbackup-acl-cleanup: cleaned=%(cleaned)d left=%(left)d "
                       "skipped=%(skipped)d errors=%(errors)d pending=%(pending)d\n" % self.counts)
        if self.counts["pending"]:
            self.out.write("  fleetbackup-acl-cleanup: %d home(s) ran out of their share of the "
                           "time budget; the next push continues them\n" % self.counts["pending"])
        return 1 if self.counts["errors"] else 0


def main(argv):
    if len(argv) != 5:
        sys.stderr.write("usage: %s <root> <fleetbackup uid> <state dir> <budget s>\n" % argv[0])
        return 64
    return Cleanup(int(argv[2]), state=argv[3], budget=float(argv[4])).run(argv[1])


if __name__ == "__main__":
    sys.exit(main(sys.argv))
