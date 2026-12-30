"""#1318: what the size cap (``disk_guard_target_cap.py``) knows about single Cargo units.

- the old layout's unit hash is the 16-hex suffix of ``<name>-<hash>`` in
  ``<profile>/deps``, ``build/`` and ``.fingerprint/``; its last use is the newest
  ``max(atime, mtime)`` of the files in its fingerprint dir (Cargo reads them on every
  build, relatime bumps the atime daily);
- ``incremental/<crate>-<id>/`` is rustc's own cache, keyed by a stable crate id that is
  not the unit hash, so its age is read off the dir itself: files by ``max(atime,
  mtime)``, dirs by mtime (a listing bumps a dir's atime);
- liveness is per unit (a target such as dstack's always has a process in it): a unit
  with ANY entry a running process maps, holds open or sits in is in use
  (``/proc/*/maps|fd|exe|cwd``, ONE snapshot, #1216). The snapshot cannot see another
  uid's or another mount namespace's process;
- a ``noatime`` mount and a network filesystem (Cargo locks nothing there) are refused.

The rung that swept by age from 80 % disk is gone (#1506): it took the whole last build
of a project that rested for two days.
"""
import fcntl
import glob
import os
import re
import shutil
import sys


MAX_AGE_DAYS = 2                           # relatime bumps atime once a day: 1 is unsafe
_HASH_RX = re.compile(r"-([0-9a-f]{16})$")
_CRATE_RX = re.compile(r"^(.+)-([0-9a-z]+)$")
_UNIT_DIRS = ("deps", "build")
_NO_LOCK_FS = ("nfs", "cifs", "smb", "fuse")     # Cargo takes no lock on NFS


def _warn(what, path, err):
    """A delete that failed is retried next pass; the journal says why."""
    sys.stderr.write("disk-guard target-cap: %s %s: %r\n" % (what, path, err))


def used_pct(path):
    """How full the disk of ``path`` is, as ``df`` counts it."""
    v = os.statvfs(path)
    used = v.f_blocks - v.f_bfree
    return used * 100 / (used + v.f_bavail)


def _snapshot():
    """Every path a running process maps, holds open, runs or sits in: ONE /proc
    pass. None when /proc is unusable, which keeps everything."""
    from cli_live_snapshot import live_links
    return live_links(maps=True)


def _used(snapshot, path):
    """``path`` is, or contains, a path in the snapshot. Its parent is resolved but
    the entry itself is not: a symlink entry is removed, never followed."""
    real = os.path.join(os.path.realpath(os.path.dirname(path)), os.path.basename(path))
    exact, ancestors = snapshot
    return real in exact or real in ancestors


def mount_refusal(path, mounts="/proc/self/mounts"):
    """Why the age rule or Cargo's lock cannot be trusted on ``path``'s mount, or None."""
    try:
        with open(mounts, encoding="utf-8", errors="replace") as f:
            rows = [line.split() for line in f]
    except OSError:
        return "mount table unreadable"
    real = os.path.realpath(path)
    best = None
    for row in rows:
        if len(row) < 4:
            continue
        point = row[1].replace("\\040", " ")
        inside = real == point or real.startswith(point.rstrip("/") + "/")
        if inside and (best is None or len(point) > len(best[0])):
            best = (point, row[2], row[3].split(","))
    if best is None:
        return "mount not found"
    if best[1].startswith(_NO_LOCK_FS):
        return "%s mount: Cargo takes no build lock" % best[1]
    return "noatime mount: last use unknown" if "noatime" in best[2] else None


def _hash_of(name):
    """``libserde-0123456789abcdef.rlib`` -> ``0123456789abcdef``; None when no hash."""
    m = _HASH_RX.search(name.split(".", 1)[0])
    return m.group(1) if m else None


def _last_use(path):
    """Newest ``max(atime, mtime)`` of the files in a fingerprint dir. An empty dir
    gives its mtime only: listing it here bumps its own atime."""
    newest = None
    with os.scandir(path) as it:
        for e in it:
            st = e.stat(follow_symlinks=False)
            t = max(st.st_atime, st.st_mtime)
            newest = t if newest is None else max(newest, t)
    return os.lstat(path).st_mtime if newest is None else newest


def _grouped(base, hashes=None):
    """``{hash: [entry paths]}`` of one dir (names only), never through a symlink."""
    out = {}
    if not os.path.isdir(base) or os.path.islink(base):
        return out
    with os.scandir(base) as it:
        for e in it:
            h = _hash_of(e.name)
            if h is not None and (hashes is None or h in hashes):
                out.setdefault(h, []).append(e.path)
    return {h: sorted(paths) for h, paths in out.items()}


def _fingerprints(profile):
    """``{hash: [.fingerprint/<name>-<hash> dirs]}``."""
    fp = os.path.join(profile, ".fingerprint")
    return {h: [p for p in paths if os.path.isdir(p) and not os.path.islink(p)]
            for h, paths in _grouped(fp).items()}


def _crate_last_use(path):
    """Newest use of an incremental crate dir: files by ``max(atime, mtime)``,
    dirs by mtime only (a listing bumps a dir's atime)."""
    newest = os.lstat(path).st_mtime
    for dirpath, dirnames, files in os.walk(path):
        for name in dirnames:
            newest = max(newest, os.lstat(os.path.join(dirpath, name)).st_mtime)
        for name in files:
            st = os.lstat(os.path.join(dirpath, name))
            newest = max(newest, st.st_atime, st.st_mtime)
    return newest


def _session_locks_free(crate):
    """No rustc holds a session lock in ``crate`` (rustc uses flock). Under Cargo's
    lock none can; this guards a rustc run outside Cargo."""
    for lock in glob.glob(os.path.join(glob.escape(crate), "*.lock")):
        try:
            fd = os.open(lock, os.O_RDONLY)
        except OSError:
            return False
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return False
        finally:
            os.close(fd)
    return True


def drop_session_locks(crate):
    """The locks of an incremental crate dir go FIRST: rustc then ignores its sessions. With the
    lock still there, a session that a killed delete left half gone crashes every later
    compile (``failed to load disk-cached value``, 5 of 14 builds in the #1506 review). The dir
    keeps its age: what a kill leaves must not count as the crate's newest."""
    before = os.lstat(crate)
    for lock in glob.glob(os.path.join(glob.escape(crate), "*.lock")):
        os.unlink(lock)
    os.utime(crate, ns=(before.st_atime_ns, before.st_mtime_ns))


def _freeable(path):
    """Bytes a delete of ``path`` frees: one-link files only (Cargo hard-links the
    uplifted binary), never through a symlink."""
    st = os.lstat(path)
    if not os.path.isdir(path) or os.path.islink(path):
        return st.st_size if st.st_nlink == 1 and not os.path.islink(path) else 0
    total = 0
    for dirpath, _dirs, files in os.walk(path):
        for name in files:
            fst = os.lstat(os.path.join(dirpath, name))
            if fst.st_nlink == 1 and not os.path.islink(os.path.join(dirpath, name)):
                total += fst.st_size
    return total


def _remove(path):
    """One entry, never through a symlink. Returns the bytes it freed."""
    freed = _freeable(path)
    if os.path.isdir(path) and not os.path.islink(path):
        shutil.rmtree(path)
    else:
        os.unlink(path)
    return freed


