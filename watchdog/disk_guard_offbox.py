"""#1436: leftovers of OFF-BOX builds in a build account's ``~/tmp``, from the drain level.

dev2 (4.12.2026): ``newlevel@dev2:~/tmp`` held 151 G, 976 ``david3-*`` entries. The
subdev streams may not build on their own box, so they ship a commit over ssh to the
build account and build there: ``scripts/frontline-offbox-check.sh`` keeps one reused
``~/tmp/<user>-fl/``, and the hand recipes (odoo-erp ``frontline-offbox-verification.md``
#9469 export, #10960 mutants, the Android harness) make
``~/tmp/<user>-<ticket>…-{ex,dist,fl,npmcache}``, ``*.tgz`` and ``*.log`` per ticket and
never remove them. No other rung covers ``~/tmp``.

Who builds here is the account's own declaration: a ``# frontline-access <user> #N``
line followed by that user's key in ``~/.ssh/authorized_keys`` (odoo-erp #4253); the
account itself is never a tenant. A candidate is a direct child of ``~/tmp`` named
``<tenant>-…``, a regular file or a real dir. Age is ``max(mtime, ctime)``: ``cp -a``,
``cp -al``, ``tar -x`` and ``mv`` keep old mtimes, but any of them sets ctime to now. A
file with more links is aged by mtime alone: its ctime is shared by every link and moves
whenever a sibling link goes (the recipes ``cp -al`` one install into many dirs), and a
fresh ``cp -al`` copy still shows in its own new dirs.
The poll reads only the entry and its first two levels (a full walk of the 14.5 M files
took 7 min): nothing younger than MIN_AGE_DAYS, no ``.git``, no process inside. The act
holds the entry's own ``.lock`` (the one ``frontline-offbox-check.sh`` takes with flock),
re-walks the WHOLE entry (any young or special file, ``.git``, an unreadable or
unwritable dir, or more than MAX_WALK_ENTRIES refuses), asks ``/proc`` again, renames it
to ``.offbox-reclaim-<name>`` (a run starting now makes a fresh dir) and removes that; an
interrupted removal is a candidate again. The journal gets the bytes that really go:
allocated blocks, a hard-linked inode only once its last link is inside the entry.
Logs are run output: evidence belongs on the ticket (odoo-erp's own "paste those lines").
Accepted race: a run already WAITING on the lock when the act renames the entry wakes on
the old inode and fails its ``cd`` loudly; a rerun builds afresh (once per 7 idle days).
Drain level only: a reused ``<user>-fl`` install costs an ``npm ci`` to rebuild, so it
goes only under pressure, like ``stale-target-artifacts`` (#1318). Stdlib only at module
level.
"""
import fcntl
import os
import pwd
import re
import stat
import time

CLS = "offbox-build"
MIN_AGE_DAYS = 7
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


def _shallow_keep(path, limit, aged=True):
    """Why the poll keeps an entry from its first two levels, or None. lstat only."""
    st = os.lstat(path)
    if not (stat.S_ISREG(st.st_mode) or stat.S_ISDIR(st.st_mode)) or _linked_file(st):
        return "special"
    if aged and _age(st) > limit:
        return "young"
    if not stat.S_ISDIR(st.st_mode):
        return None
    frontier = [path]
    for _level in range(2):
        nxt = []
        for d in frontier:
            with os.scandir(d) as it:
                for e in it:
                    if e.name == ".git":
                        return "holds a git checkout"
                    est = e.stat(follow_symlinks=False)
                    if aged and _age(est) > limit:
                        return "young"
                    if stat.S_ISDIR(est.st_mode):
                        nxt.append(e.path)
        frontier = nxt
    return None


def _owned(name, names):
    """``(is a candidate name, is an interrupted reclaim of ours)``."""
    if name.startswith(RECLAIM_PREFIX):
        rest = name[len(RECLAIM_PREFIX):]
        return any(rest.startswith(t + "-") for t in names), True
    return any(name.startswith(t + "-") for t in names), False


def discover(home, now, live_fn=None):
    """Rows ``{cls, path, bytes, reason}``; ``reason`` None means a delete candidate.
    A young entry gives no row (it is simply in use), so a poll logs only real keeps.
    ``bytes`` is 0: the act measures what it frees."""
    names = tenants(home)
    root = os.path.join(home, "tmp")
    if not names or not os.path.isdir(root) or os.path.islink(root):
        return []
    if live_fn is None:
        from cli_live_snapshot import batch_checker
        live_fn = batch_checker()          # #1216: one /proc pass for the batch
    limit = now - MIN_AGE_DAYS * DAY
    rows = []
    with os.scandir(root) as it:
        entries = sorted(it, key=lambda e: e.name)
    for e in entries:
        ours, interrupted = _owned(e.name, names)
        if not ours or e.is_symlink():
            continue
        try:
            reason = _shallow_keep(e.path, limit, aged=not interrupted)
        except OSError as err:
            reason = "unreadable: %s" % err
        if reason in ("young", "special"):
            continue
        if reason is None and live_fn(e.path):
            reason = "in live use"
        rows.append({"cls": CLS, "path": e.path, "bytes": 0, "reason": reason,
                     "why": "off-box build leftover, last change %s" % _changed(e.path)})
    return rows


def _changed(path):
    try:
        return time.strftime("%Y-%m-%d", time.gmtime(_age(os.lstat(path))))
    except OSError:
        return "unknown"


def plan(home, now, level, norm_action):
    """The rung's actions: from the drain level (80 %), as ``stale-target-artifacts``."""
    if level not in ("drain", "critical"):
        return []
    try:
        return [norm_action(CLS, r, "delete") for r in discover(home, now)]
    except Exception as e:
        return [{"cls": CLS, "path": "-", "bytes": 0, "kind": "skip",
                 "reason": "offbox-build discovery error: %r" % e}]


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


def reclaimable_bytes(path, now, aged=True):
    """The act-time check: the bytes the entry's removal frees when NOTHING in it is
    younger than the age floor, it holds no ``.git``, no socket, FIFO or device, every
    dir is readable and writable here and it has at most MAX_WALK_ENTRIES; else None.
    Never follows a symlink (a symlinked entry is None)."""
    limit = now - MIN_AGE_DAYS * DAY
    try:
        st = os.lstat(path)
    except OSError:
        return None
    if not (stat.S_ISREG(st.st_mode) or stat.S_ISDIR(st.st_mode)) or _linked_file(st):
        return None
    if aged and _age(st) > limit:
        return None
    walk = _Walk()
    if stat.S_ISREG(st.st_mode):
        walk.add(st)
        return walk.total
    unreadable, count = [], 0
    for dirpath, dirnames, filenames in os.walk(path, onerror=unreadable.append):
        if ".git" in dirnames or ".git" in filenames or not os.access(dirpath, os.W_OK | os.X_OK):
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
            if (aged and _age(est) > limit) or not (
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


def reclaim(path, now, rm):
    """Freed bytes, or -1 when the entry was used, changed, locked or entered since the
    plan. Under its lock the entry is renamed away first, so a run that starts during
    the removal builds in a fresh dir instead of the one being removed."""
    from cli_target_purge import _target_in_live_use
    name = os.path.basename(path)
    interrupted = name.startswith(RECLAIM_PREFIX)
    is_dir = os.path.isdir(path) and not os.path.islink(path)
    free, fd = _hold_lock(path) if is_dir else (True, None)
    if not free:
        return -1
    try:
        size = reclaimable_bytes(path, now, aged=not interrupted)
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
