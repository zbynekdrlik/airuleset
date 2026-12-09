"""#1436/#1451: the ONE age-out rung for an account's ``~/tmp``, chosen by LOCATION.

#1451 (david3@subdev, 7.-9.12.2026): 450 entries, 14 G of ``~/tmp/<ticket>/`` box
copies, logs and bandit output, 413 of them idle > 2 d with no ``.git``; no rung read
them, because every rung selected a junk CLASS (a name, a marker, a tool's layout) and
each new producer escaped the list. So on a ``shared-stream`` box EVERY direct child of
the account's own ``~/tmp`` is eligible once idle ``SHARED_MIN_AGE_DAYS``, at ANY level, in
both ladders (the prevention ladder runs hourly there): a stream's quota ceiling follows
its usage (#1380), so "90 % of the quota" is permanently true and no honest gate. A new
producer needs no new rung.

#1436 (dev2, 4.12.2026): on any other box ``~/tmp`` may hold the account's own work, so
only the entries of declared off-box builders go: a ``# frontline-access <user> #N``
line followed by that user's key in ``~/.ssh/authorized_keys`` (odoo-erp #4253), names
``<tenant>-…``, idle ``MIN_AGE_DAYS``, from the 80 % drain level (an ``npm ci`` rebuilds
a reused install). The account itself is never a tenant.

Either way a candidate is a regular file or a real dir directly in the real ``~/tmp``,
on its filesystem, holding no mount point (``/proc/self/mountinfo``, read before any stat:
a dead network mount must never hang the poll) and no git repository (``.git``, or a bare
/ separate git dir: ``HEAD`` + ``objects`` + ``refs``; unpushed commits are no scratch).
Age is ``max(mtime, ctime)``: ``cp -a``, ``cp -al``, ``tar -x`` and ``mv`` keep old
mtimes, but any of them sets ctime to now. A file with more links is aged by mtime
alone: its ctime is shared by every link and moves whenever a sibling link goes.
The poll reads only the entry and its first two levels (a full walk of 14.5 M files took
7 min): nothing younger than the floor, no repository, no process inside. The act checks
the path again (directly in the plan's real ``tmp_root``, no symlink on the way), holds
the entry's own ``.lock`` (the one ``frontline-offbox-check.sh`` takes with flock),
re-walks the WHOLE entry (any young or special file, a repository, a mount point,
another filesystem, an unreadable or unwritable dir, or more than MAX_WALK_ENTRIES refuses), asks ``/proc``
again, renames it to ``.offbox-reclaim-<name>`` (a run starting now makes a fresh dir)
and removes that; an interrupted removal is a candidate again. The journal gets the
bytes that really go: allocated blocks, a hard-linked inode only once its last link is
inside the entry. Accepted race: a run already WAITING on the lock when the act renames
the entry wakes on the old inode and fails its ``cd`` loudly. Stdlib only at module level.
"""
import fcntl
import os
import pwd
import re
import stat
import time

CLS = "home-tmp"
MIN_AGE_DAYS = 7                   # #1436 tenant entries on any other box
SHARED_MIN_AGE_DAYS = 2            # #1451 every entry on a shared-stream box, any level
TENANT_LEVELS = ("drain", "critical")
GIT_DIR_NAMES = frozenset({"HEAD", "objects", "refs"})
DAY = 86400
MARKER = "frontline-access"
RECLAIM_PREFIX = ".offbox-reclaim-"
MAX_WALK_ENTRIES = 400_000         # ~6x the largest entry seen; past it the act refuses
_USER = re.compile(r"[a-z_][a-z0-9_-]{0,31}")
_KEY = re.compile(r"(?:^|\s)(?:ssh-[a-z0-9@.-]+|ecdsa-sha2-\S+|sk-\S+)\s+[A-Za-z0-9+/=]{4,}")


def _marker_user(line):
    words = line.strip().split()
    if len(words) >= 3 and words[0] == "#" and words[1] == MARKER:
        return words[2]
    if len(words) >= 2 and words[0] == "#" + MARKER:
        return words[1]
    return None


def tenants(home):
    """Users the account declares as off-box builders: a marker line whose NEXT line is
    a key (a marker left behind by a removed key declares nothing). The account itself is
    never a tenant. No file = none; any other read error propagates (a skip row)."""
    try:
        with open(os.path.join(home, ".ssh", "authorized_keys"),
                  encoding="utf-8", errors="replace") as f:
            lines = f.read().splitlines()
    except FileNotFoundError:
        return set()
    me = pwd.getpwuid(os.getuid()).pw_name
    out = set()
    for i, line in enumerate(lines):
        user = _marker_user(line)
        nxt = lines[i + 1].strip() if i + 1 < len(lines) else ""
        if (user and _USER.fullmatch(user) and user != me
                and not nxt.startswith("#") and _KEY.search(nxt)):
            out.add(user)
    return out


def _linked_file(st):
    """A top-level file with another link frees nothing and its age is unknowable
    (its parent is ``~/tmp`` itself): never a candidate."""
    return stat.S_ISREG(st.st_mode) and st.st_nlink > 1


def _age(st):
    if st.st_nlink > 1 and not stat.S_ISDIR(st.st_mode):
        return st.st_mtime          # a shared ctime moves with every sibling link
    return max(st.st_mtime, st.st_ctime)


def _is_repo(names):
    """A listing that holds a git repository: a ``.git`` entry, or the dir itself is a
    bare / ``--separate-git-dir`` repository (``HEAD`` + ``objects`` + ``refs``)."""
    names = set(names)
    return ".git" in names or GIT_DIR_NAMES <= names


def mount_points(under, mountinfo="/proc/self/mountinfo"):
    """Every mount point at or below ``under``, from the kernel's table (no stat).
    Unreadable table = ``None``: the caller keeps everything."""
    try:
        with open(mountinfo, encoding="utf-8", errors="replace") as f:
            rows = f.read().splitlines()
    except OSError:
        return None
    base = os.path.abspath(under).rstrip(os.sep) + os.sep
    out = set()
    for row in rows:
        fields = row.split(" ")
        if len(fields) > 4:
            mp = re.sub(r"\\([0-7]{3})", lambda m: chr(int(m.group(1), 8)), fields[4])
            if (mp.rstrip(os.sep) + os.sep).startswith(base):
                out.add(mp.rstrip(os.sep) or os.sep)
    return out


def _holds_mount(path, mounts):
    inside = path.rstrip(os.sep)
    return any(m == inside or m.startswith(inside + os.sep) for m in mounts)


def _shallow_keep(path, limit, aged=True, dev=None):
    """Why the poll keeps an entry from its first two levels, or None. lstat only."""
    st = os.lstat(path)
    if not (stat.S_ISREG(st.st_mode) or stat.S_ISDIR(st.st_mode)) or _linked_file(st):
        return "special"
    if dev is not None and st.st_dev != dev:
        return "on another filesystem"
    if aged and _age(st) > limit:
        return "young"
    if not stat.S_ISDIR(st.st_mode):
        return None
    frontier = [path]
    for _level in range(2):
        nxt = []
        for d in frontier:
            with os.scandir(d) as it:
                ents = list(it)
            if _is_repo(e.name for e in ents):
                return "holds a git checkout or repository"
            for e in ents:
                est = e.stat(follow_symlinks=False)
                if aged and _age(est) > limit:
                    return "young"
                if stat.S_ISDIR(est.st_mode):
                    nxt.append(e.path)
        frontier = nxt
    return None


def _owned(name, names):
    """``(is a candidate name, is an interrupted reclaim of ours)``; ``names`` None
    = every name (#1451)."""
    if names is None:
        return True, name.startswith(RECLAIM_PREFIX)
    if name.startswith(RECLAIM_PREFIX):
        rest = name[len(RECLAIM_PREFIX):]
        return any(rest.startswith(t + "-") for t in names), True
    return any(name.startswith(t + "-") for t in names), False


def discover(home, now, live_fn=None, shared=False):
    """Rows ``{cls, path, bytes, reason, age, floor_days}``; ``reason`` None means a
    delete candidate. ``shared``: every entry is eligible (#1451), else only the
    declared tenants' (#1436). A young entry gives no row (it is simply in use), so a
    poll logs only real keeps. ``bytes`` is 0: the act measures what it frees."""
    names = None if shared else tenants(home)
    root = os.path.join(home, "tmp")
    if names == set() or not os.path.isdir(root) or os.path.islink(root):
        return []
    mounts = mount_points(root)
    if mounts is None:
        raise OSError("mount table unreadable — ~/tmp kept")
    dev = os.lstat(root).st_dev
    if live_fn is None:
        from cli_live_snapshot import batch_checker
        live_fn = batch_checker()          # #1216: one /proc pass for the batch
    floor = SHARED_MIN_AGE_DAYS if shared else MIN_AGE_DAYS
    limit = now - floor * DAY
    rows = []
    with os.scandir(root) as it:
        entries = sorted(it, key=lambda e: e.name)
    for e in entries:
        ours, interrupted = _owned(e.name, names)
        if not ours or e.is_symlink():
            continue
        if _holds_mount(e.path, mounts):
            rows.append({"cls": CLS, "path": e.path, "bytes": 0, "age": now,
                         "reason": "holds a mount point", "floor_days": floor})
            continue
        try:
            reason = _shallow_keep(e.path, limit, aged=not interrupted, dev=dev)
            age = _age(os.lstat(e.path))
        except OSError as err:
            reason, age = "unreadable: %s" % err, now
        if reason in ("young", "special"):
            continue
        if reason is None and live_fn(e.path):
            reason = "in live use"
        rows.append({"cls": CLS, "path": e.path, "bytes": 0, "reason": reason,
                     "age": age, "floor_days": floor, "tmp_root": os.path.realpath(root),
                     "why": "%s, last change %s" % (
                         "stale ~/tmp scratch" if shared else "off-box build leftover",
                         _changed(e.path))})
    return rows


def in_real_tmp(path, tmp_root):
    """The act's location check: ``path`` sits directly in ``tmp_root``, the real
    ``<home>/tmp`` the plan read (never a system ``/tmp`` or ``/var/tmp``), and neither
    it nor its parent is a symlink (an entry is judged where it really is, never
    through a link into ``~/uploads`` or ``~/devel``). No root = refuse."""
    if (not tmp_root or os.path.basename(tmp_root) != "tmp"
            or os.path.dirname(tmp_root) in (os.sep, "/var")
            or os.path.realpath(tmp_root) != tmp_root):
        return False
    parent = os.path.dirname(os.path.abspath(path))
    return (not os.path.islink(path) and not os.path.islink(parent)
            and os.path.realpath(parent) == tmp_root)


def _changed(path):
    try:
        return time.strftime("%Y-%m-%d", time.gmtime(_age(os.lstat(path))))
    except OSError:
        return "unknown"


def plan(home, now, level, norm_action, box_class_fn=None):
    """The rung's actions, candidates oldest first: a shared-stream box at any level
    (every entry, 2 d), any other box from the 80 % drain level (tenants, 7 d)."""
    try:
        if box_class_fn is None:
            from watchdog.disk_guard import _default_box_class as box_class_fn
        shared = box_class_fn() == "shared-stream"
        if not shared and level not in TENANT_LEVELS:
            return []
        rows = discover(home, now, shared=shared)
    except Exception as e:
        return [{"cls": CLS, "path": "-", "bytes": 0, "kind": "skip",
                 "reason": "home-tmp discovery error: %r" % e}]
    rows.sort(key=lambda r: (r["reason"] is not None, r["age"]))
    return [dict(norm_action(CLS, r, "delete"), floor_days=r["floor_days"],
                 tmp_root=r["tmp_root"])
            if r["reason"] is None else norm_action(CLS, r, "delete") for r in rows]


class _Walk:
    """Bytes that go with an entry: allocated blocks, each inode once, and a
    hard-linked inode only when all its links are inside the entry."""

    def __init__(self):
        self.links, self.total = {}, 0

    def add(self, st):
        key = (st.st_dev, st.st_ino)
        seen = self.links.get(key, 0) + 1
        self.links[key] = seen
        if seen == st.st_nlink:
            self.total += st.st_blocks * 512


def reclaimable_bytes(path, now, aged=True, min_age_days=None):
    """The act-time check: the bytes the entry's removal frees when NOTHING in it is
    younger than the age floor (``min_age_days``, default MIN_AGE_DAYS), it holds no
    repository, mount point, socket, FIFO or device, nothing on another filesystem than
    its parent, every dir is readable and writable here and it has at most
    MAX_WALK_ENTRIES; else None.
    Never follows a symlink (a symlinked entry is None)."""
    limit = now - (min_age_days or MIN_AGE_DAYS) * DAY
    try:
        st = os.lstat(path)
    except OSError:
        return None
    if not (stat.S_ISREG(st.st_mode) or stat.S_ISDIR(st.st_mode)) or _linked_file(st):
        return None
    if aged and _age(st) > limit:
        return None
    mounts = mount_points(path)
    try:
        if mounts is None or mounts or os.lstat(os.path.dirname(path)).st_dev != st.st_dev:
            return None
    except OSError:
        return None
    walk = _Walk()
    if stat.S_ISREG(st.st_mode):
        walk.add(st)
        return walk.total
    unreadable, count = [], 0
    for dirpath, dirnames, filenames in os.walk(path, onerror=unreadable.append):
        if _is_repo(dirnames + filenames) or not os.access(dirpath, os.W_OK | os.X_OK):
            return None
        for name in dirnames + filenames:
            count += 1
            if count > MAX_WALK_ENTRIES:
                return None
            try:
                est = os.lstat(os.path.join(dirpath, name))
            except OSError:
                return None
            mode = est.st_mode
            if est.st_dev != st.st_dev or (aged and _age(est) > limit) or not (
                    stat.S_ISREG(mode) or stat.S_ISDIR(mode) or stat.S_ISLNK(mode)):
                return None
            if not stat.S_ISDIR(mode):
                walk.add(est)
    return None if unreadable else walk.total


def _hold_lock(path):
    """The entry's own ``.lock`` held exclusively (``frontline-offbox-check.sh`` flocks
    it for a whole run): ``(True, fd or None)``, or ``(False, None)`` when it is busy."""
    lock = os.path.join(path, ".lock")
    try:
        fd = os.open(lock, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return True, None
    except OSError:
        return False, None
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        os.close(fd)
        return False, None
    return True, fd


def reclaim(path, now, rm, min_age_days=None, tmp_root=None):
    """Freed bytes, or -1 when the entry is not directly in the plan's real ``~/tmp``,
    or was used, changed, locked or entered since the plan. Under its lock the entry is
    renamed away first, so a run that starts during the removal builds in a fresh dir
    instead of the one being removed. ``min_age_days``/``tmp_root`` ride on the plan's
    action (``floor_days``/``tmp_root``)."""
    from cli_target_purge import _target_in_live_use
    if not in_real_tmp(path, tmp_root):
        return -1
    name = os.path.basename(path)
    interrupted = name.startswith(RECLAIM_PREFIX)
    is_dir = os.path.isdir(path) and not os.path.islink(path)
    free, fd = _hold_lock(path) if is_dir else (True, None)
    if not free:
        return -1
    try:
        size = reclaimable_bytes(path, now, aged=not interrupted, min_age_days=min_age_days)
        if size is None or _target_in_live_use(path):
            return -1
        gone = path
        if is_dir and not interrupted:
            gone = os.path.join(os.path.dirname(path), RECLAIM_PREFIX + name)
            os.rename(path, gone)
        rm(gone)
        return size
    finally:
        if fd is not None:
            os.close(fd)
