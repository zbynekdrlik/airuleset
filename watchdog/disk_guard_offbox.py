"""#1436: leftovers of OFF-BOX builds in a build account's ``~/tmp``, from the drain level.

dev2 (4.12.2026): ``newlevel@dev2:~/tmp`` held 151 G, 976 ``david3-*`` entries. The
subdev streams may not build on their own box, so they ship a commit over ssh to the
build account and build there: ``scripts/frontline-offbox-check.sh`` keeps one reused
``~/tmp/<user>-fl/``, and the hand recipes (odoo-erp ``frontline-offbox-verification.md``
#9469 export, the Android harness) make ``~/tmp/<user>-<ticket>…-{ex,dist,fl,npmcache}``,
``*.tgz`` and ``*.log`` per ticket and never remove them. No other rung covers ``~/tmp``.

Who builds here is the account's own declaration: a ``# frontline-access <user> #N``
line in ``~/.ssh/authorized_keys`` (odoo-erp #4253). A candidate is a direct child of
``~/tmp`` named ``<tenant>-…`` (never a symlink). The poll only reads the entry and its
first two levels (a full walk of the tree took > 3 min): nothing newer than
MIN_AGE_DAYS, no ``.git``, no process inside. The act re-checks the WHOLE entry in one
walk (any newer file or dir, any ``.git``, any unreadable dir refuses), then asks
``/proc`` again; the walk's byte count is what the journal records. Drain level only: a
reused ``<user>-fl`` install costs an ``npm ci`` to rebuild, so it goes only under
pressure, like ``stale-target-artifacts`` (#1318). Stdlib only at module level.
"""
import os
import re
import stat

CLS = "offbox-build"
MIN_AGE_DAYS = 7
DAY = 86400
MARKER = "frontline-access"
_USER = re.compile(r"[a-z_][a-z0-9_-]{0,31}")


def tenants(home):
    """Users the account declares as off-box builders. No file = none; any other
    read error propagates (the planner turns it into a skip row)."""
    try:
        with open(os.path.join(home, ".ssh", "authorized_keys"),
                  encoding="utf-8", errors="replace") as f:
            lines = f.read().splitlines()
    except FileNotFoundError:
        return set()
    out = set()
    for line in lines:
        words = line.strip().split()
        if len(words) >= 3 and words[0] == "#" and words[1] == MARKER and _USER.fullmatch(words[2]):
            out.add(words[2])
        elif len(words) >= 2 and words[0] == "#" + MARKER and _USER.fullmatch(words[1]):
            out.add(words[1])
    return out


def _shallow_keep(path, limit):
    """Why the poll keeps an entry from its first two levels, or None. lstat only."""
    st = os.lstat(path)
    if st.st_mtime > limit:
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
                    if est.st_mtime > limit:
                        return "young"
                    if stat.S_ISDIR(est.st_mode):
                        nxt.append(e.path)
        frontier = nxt
    return None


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
        if not any(e.name.startswith(t + "-") for t in names) or e.is_symlink():
            continue
        try:
            reason = _shallow_keep(e.path, limit)
        except OSError as err:
            reason = "unreadable: %s" % err
        if reason == "young":
            continue
        if reason is None and live_fn(e.path):
            reason = "in live use"
        rows.append({"cls": CLS, "path": e.path, "bytes": 0, "reason": reason,
                     "why": "off-box build leftover, unused %d d" % MIN_AGE_DAYS})
    return rows


def plan(home, now, level, norm_action):
    """The rung's actions: from the drain level (80 %), as ``stale-target-artifacts``."""
    if level not in ("drain", "critical"):
        return []
    try:
        return [norm_action(CLS, r, "delete") for r in discover(home, now)]
    except Exception as e:
        return [{"cls": CLS, "path": "-", "bytes": 0, "kind": "skip",
                 "reason": "offbox-build discovery error: %r" % e}]


def reclaimable_bytes(path, now):
    """The act-time check: the entry's bytes when NOTHING in it is newer than the age
    floor, it holds no ``.git`` and every dir was readable; else None. Never follows a
    symlink (a symlinked entry is None)."""
    limit = now - MIN_AGE_DAYS * DAY
    try:
        st = os.lstat(path)
    except OSError:
        return None
    if stat.S_ISLNK(st.st_mode) or st.st_mtime > limit:
        return None
    if not stat.S_ISDIR(st.st_mode):
        return st.st_size
    unreadable, seen, total = [], set(), 0
    for dirpath, dirnames, filenames in os.walk(path, onerror=unreadable.append):
        if ".git" in dirnames or ".git" in filenames:
            return None
        for name in dirnames + filenames:
            try:
                est = os.lstat(os.path.join(dirpath, name))
            except OSError:
                return None
            if est.st_mtime > limit:
                return None
            if not stat.S_ISDIR(est.st_mode) and (est.st_dev, est.st_ino) not in seen:
                seen.add((est.st_dev, est.st_ino))
                total += est.st_size
    return None if unreadable else total


def reclaim(path, now, rm):
    """Freed bytes, or -1 when the entry was used, changed or entered since the plan."""
    from cli_target_purge import _target_in_live_use
    size = reclaimable_bytes(path, now)
    if size is None or _target_in_live_use(path):
        return -1
    rm(path)
    return size
