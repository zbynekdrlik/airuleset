"""#1286: drain rung for Cargo output no other rung owns.

The Tier-0 `target/` purge (#315) was retired by #1137, so a Cargo `target/`
outside an agent worktree never aged out: dev2 held 200 GB of it with the guard
reporting `drain_exhausted`. A directory is a candidate only when Cargo's own
files prove what it is, it has no file newer than MIN_AGE_DAYS, every entry was
readable, and no process uses it. Cargo output is regenerable, so nothing else qualifies: a
worktree in a build scratch dir can hold uncommitted work and stays.
A young target ends its scan at the first fresh file and gives no row, so a
poll under pressure neither re-walks it whole nor logs it.
A project that builds daily never ages out (dev1, 4.11.: 590 GB), so at critical disk
a second rung takes only the ``incremental/`` dirs of an idle target: they are
regenerable and cost one slower rebuild, while ``deps/`` stays. One pass takes the
largest deletable target, because the ladder rechecks the disk only between rungs.
A review builds into its session's scratchpad under any name and leaves the output
there while the session runs on (#1506), so there a day and a night are enough. Such a folder can
also be the build a session works with, so in a scratchpad a read counts as use, a copy is as
young as its folder, and anything a program put beside its own binary keeps the whole folder.
Stdlib only at module level; shared helpers are deferred imports.
"""
import contextlib
import fcntl
import glob
import json
import os
import stat

CLS = "stale-build"
INCREMENTAL_CLS = "build-incremental"
# Classes whose act re-checks a build or test run before it removes anything.
HOME_TMP_CLS = "home-tmp"                   # #1436/#1451, watchdog/disk_guard_home_tmp.py
GUARDED_CLASSES = frozenset({CLS, INCREMENTAL_CLS, "tmp-test", HOME_TMP_CLS})
MIN_AGE_DAYS = 14
SCRATCH_MIN_AGE_DAYS = 1.2         # #1506: Cargo output in a Claude session's scratchpad; relatime notes a read once a day
SCRATCH_MAX_DEPTH = 8              # <root>/s/<session>/scratchpad/<review>/a/b/target
INCREMENTAL_MIN_IDLE_S = 3600      # a session between two builds keeps its cache
MAX_LANE_NESTING = 2               # #1470: <repo>/.claude/worktrees/<lane>, one lane in a lane
WORK_PRODUCTS = os.path.join(".claude", "work-products")       # the owner's data (#1380); wall-songs built 39 GB there
MAX_DEPTH = 5                      # ~/copy/src-tauri/target, ~/devel/app/plugins/x/ffi/target
_PRUNE = {"node_modules"}
_TAG_SIGNATURE = "Signature: 8a477f597d28d172789f06886806bc55"


def _is_cargo_target(path, any_name=False):
    """CACHEDIR.TAG is a generic convention, so Cargo's own marker must sit beside it.
    Cargo writes the tag only when IT creates the root, so a root a script made first
    (``mkdir -p target/release``, dev2 presenter, #1436: 62 G no rung saw) carries
    none: there Cargo's rustc cache plus a profile's own ``.cargo-lock`` prove it.
    ``any_name``: also a CARGO_TARGET_DIR called otherwise (#1506), always with a profile's
    lock; only for a caller that removes single units, never the whole dir."""
    named = os.path.basename(path) == "target"
    if not (named or any_name) or not os.path.isfile(os.path.join(path, ".rustc_info.json")):
        return False
    tagged = _has_cargo_tag(path)
    return named and tagged or (tagged or _rustc_info_is_cargos(path)) and _has_profile_lock(path)


def _has_cargo_tag(target):
    """An unreadable or missing tag is simply no tag: the other proof decides. Read without a
    trace: a scratchpad child is aged by its last read (#1195)."""
    def quiet(path, flags):
        try:
            return os.open(path, flags | getattr(os, "O_NOATIME", 0))
        except PermissionError:            # not our file
            return os.open(path, flags)
    try:
        with open(os.path.join(target, "CACHEDIR.TAG"), encoding="utf-8", errors="replace", opener=quiet) as f:
            return f.readline().strip() == _TAG_SIGNATURE
    except OSError:
        return False


def read_small_json(path):
    """The JSON value of a small regular file, or None. Read with O_NOATIME (reading
    never makes a stale Cargo unit look used; a file this account does not own gives
    EPERM, so None), never through a symlink, never blocking on a FIFO, <= 1 MiB."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW
                     | getattr(os, "O_NOATIME", 0))
    except OSError:
        return None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_size > (1 << 20):
            return None
        return json.loads(os.read(fd, st.st_size + 1).decode("utf-8", "replace"))
    except (OSError, ValueError, RecursionError):      # RecursionError: nested JSON
        return None
    finally:
        os.close(fd)


def _rustc_info_is_cargos(target):
    """``.rustc_info.json`` is Cargo's rustc cache: a JSON object with an integer
    ``rustc_fingerprint``. An unreadable or unowned file is no proof."""
    data = read_small_json(os.path.join(target, ".rustc_info.json"))
    return isinstance(data, dict) and type(data.get("rustc_fingerprint")) is int


def _has_profile_lock(target):
    """A regular ``<profile>/.cargo-lock`` or ``<triple>/<profile>/.cargo-lock``: Cargo's
    own lock beside its output (``_is_profile_dir``). An unreadable dir is skipped, so
    the answer never depends on the listing order; an unreadable target is no proof."""
    try:
        firsts = _subdirs(target)
    except OSError:
        return False
    for first in firsts:
        if _is_profile_dir(first):
            return True
        try:
            if any(_is_profile_dir(p) for p in _subdirs(first)):
                return True
        except OSError:
            continue
    return False


def _is_profile_dir(parent):
    try:
        return stat.S_ISREG(os.lstat(os.path.join(parent, ".cargo-lock")).st_mode)
    except OSError:
        return False


def _cargo_targets(home, _lanes=0, any_name=False):
    """Cargo target dirs under ``home``. Never follows a symlink, never enters a
    hidden dir, and never descends into a match."""
    found = []
    base = os.path.join(home, "")
    for dirpath, dirnames, _files in os.walk(home, followlinks=False):
        depth = dirpath[len(base):].count(os.sep) + 1 if dirpath != home else 0
        keep = []
        for name in dirnames:
            full = os.path.join(dirpath, name)
            if name == ".claude" and depth < MAX_DEPTH and not os.path.islink(full):   # #1470: lane worktrees
                found.extend(_lane_targets(full, _lanes, any_name))
                own = os.path.join(dirpath, WORK_PRODUCTS)
                if any_name and not os.path.islink(own):        # the cap pass, which only measures there
                    found.extend(t for t in _cargo_targets(own, _lanes, any_name) if _only_cargo(t))
            if (name.startswith(".") or name in _PRUNE or os.path.islink(full)
                    or (depth == 0 and name == "uploads")):     # owner data (#1380)
                continue
            if _is_cargo_target(full, any_name):
                found.append(full)
            elif depth < MAX_DEPTH:
                keep.append(name)
        dirnames[:] = keep
    return found


def _lane_targets(claude_dir, lanes=0, any_name=False):
    """Cargo targets in each ``<claude_dir>/worktrees/<lane>``, every lane its own
    root (fresh depth), at most MAX_LANE_NESTING lanes deep. Symlinks and a lane
    on another device (a bind mount) are never followed."""
    wt = os.path.join(claude_dir, "worktrees")
    if (lanes >= MAX_LANE_NESTING or os.path.islink(claude_dir) or os.path.islink(wt)
            or not os.path.isdir(wt)):
        return []
    roots = []
    try:
        dev = os.lstat(claude_dir).st_dev
        with os.scandir(wt) as it:
            for e in it:
                try:        # a lane removed mid-pass skips only itself
                    if e.is_dir(follow_symlinks=False) and os.lstat(e.path).st_dev == dev:
                        roots.append(e.path)
                except OSError:
                    continue
    except OSError:
        return []
    return [t for lane in sorted(roots) for t in _cargo_targets(lane, lanes + 1, any_name)]


def _scratch_roots(roots):
    if roots is not None:
        return [str(r) for r in roots]
    from watchdog.disk_guard_escalation import running_under_pytest
    if running_under_pytest():         # a test names its roots, never the real /tmp
        return []
    from cli_volume_session import own_scratch_roots
    return [str(r) for r in own_scratch_roots()]


_CARGO_FILES = {".rustc_info.json", "CACHEDIR.TAG", ".future-incompat-report.json", ".cargo-lock"}
_CARGO_DIRS = {"doc", "package", "tmp", "cargo-timings", "nextest", "wasm-bindgen", "wasm-opt"}     # the last two: Trunk


_PROFILE_DIRS = {"deps", "build", ".fingerprint", "incremental", "examples"}
_OUTPUT = (".d", ".rlib", ".rmeta", ".so", ".a", ".dll", ".dylib", ".exe", ".pdb", ".lib", ".exp", ".wasm", ".dwp")


def _only_output(profile):
    """Nothing but Cargo's own dirs and compiled files: a program that writes beside its
    binary leaves recordings or a database there, and those do not come back."""
    for e in os.scandir(profile):
        if e.is_dir(follow_symlinks=False):
            if e.name not in _PROFILE_DIRS:
                return False
        elif not (e.name.endswith(_OUTPUT) or e.name.startswith(".cargo") and e.name.endswith("lock")
                  or "." not in e.name and e.stat(follow_symlinks=False).st_mode & 0o111):
            return False
    return True


def _only_cargo(target):
    """Every entry of ``target`` is one Cargo or its known tools write: a review that
    builds into its own folder keeps notes and checkouts beside the output."""
    try:
        for e in os.scandir(target):
            if not e.is_dir(follow_symlinks=False):
                if e.name not in _CARGO_FILES:
                    return False
            elif _is_profile_dir(e.path):
                if not _only_output(e.path):
                    return False
            elif not (e.name in _CARGO_DIRS or e.name.startswith("flycheck")):
                subs = _subdirs(e.path)                 # a target triple: profiles, and Cargo's own beside them
                profiles = [d for d in subs if _is_profile_dir(d)]
                if (not profiles or not all(d in profiles or os.path.basename(d) in _CARGO_DIRS for d in subs)
                        or not all(_only_output(d) for d in profiles)):
                    return False
    except OSError:
        return False
    return True


def _same_device(path, dev):
    try:
        return os.lstat(path).st_dev == dev
    except OSError:
        return False


def _scratch_targets(roots):
    """Cargo output under the own scratch roots, by Cargo's tag and rustc cache, not by
    name. A mount inside a scratchpad is not entered."""
    found = []
    for root in roots:
        try:
            dev = os.lstat(root).st_dev
        except OSError:
            continue
        for dirpath, dirnames, files in os.walk(root):
            if ".rustc_info.json" in files and _has_cargo_tag(dirpath):
                if _only_cargo(dirpath):
                    found.append(dirpath)
                dirnames[:] = []
            elif dirpath.count(os.sep) - root.count(os.sep) >= SCRATCH_MAX_DEPTH:
                dirnames[:] = []
            else:
                dirnames[:] = [d for d in dirnames if d not in _PRUNE and d != ".git"
                               and _same_device(os.path.join(dirpath, d), dev)]
    return found


def _aged_size(path, now, roots):
    """``_old_size`` under the limit of the place. In a scratchpad a read is a use too, and the
    folder's own change time tells a copy of an old build from the old build."""
    if not any(path.startswith(os.path.join(r, "")) for r in roots):
        return _old_size(path, now - MIN_AGE_DAYS * 86400)
    limit = now - SCRATCH_MIN_AGE_DAYS * 86400
    try:
        if os.lstat(path).st_ctime > limit:
            return None
    except OSError:
        return None
    return _old_size(path, limit, reads=True)


def _old_size(path, limit, reads=False):
    """Total bytes of ``path``, or None at the first file newer than ``limit``
    (``reads``: or read since) or the first entry that cannot be read: an unseen file
    may be a fresh one."""
    unreadable = []
    total = 0
    for dirpath, _dirnames, filenames in os.walk(path, onerror=unreadable.append):
        for name in filenames:
            try:
                st = os.lstat(os.path.join(dirpath, name))
            except OSError:
                return None
            if st.st_mtime > limit or reads and st.st_atime > limit:
                return None
            total += st.st_size
    return None if unreadable else total


def still_stale(path, now, roots=None):
    """The act-time re-check: a build may have run since the plan."""
    from cli_live_snapshot import in_live_use, live_links
    from cli_target_purge import _target_in_live_use
    return (_aged_size(path, now, _scratch_roots(roots)) is not None and not _target_in_live_use(path)
            and not in_live_use(live_links(maps=True), path))       # a library a process has loaded


def discover_stale_build(home=None, now=None, live_fn=None, roots=None):
    """Rows ``{cls, path, bytes, reason}``; ``reason`` None means a delete candidate."""
    if live_fn is None:
        from cli_live_snapshot import batch_checker
        live_fn = batch_checker(maps=True)     # #1216: one /proc pass for the batch
    home = home or os.path.expanduser("~")
    roots = _scratch_roots(roots)
    rows = []
    for path in _cargo_targets(home) + _scratch_targets(roots):
        size = _aged_size(path, now, roots)
        if size is None:
            continue
        rows.append({"cls": CLS, "path": path, "bytes": size,
                     "reason": "in live use" if live_fn(path) else None})
    return rows


def _subdirs(path):
    """Real subdirectories only: a symlink here would lead outside the target."""
    with os.scandir(path) as it:
        return [e.path for e in it if e.is_dir(follow_symlinks=False)]


def _incremental_dirs(target):
    return profile_children(target, "incremental")


def profile_children(target, name):
    """``<profile>/<name>`` and ``<triple-or-custom>/<profile>/<name>``, where
    Cargo's own lock file beside it proves that it is a Cargo profile dir."""
    found = []
    for first in _subdirs(target):
        for parent in [first] + _subdirs(first):
            path = os.path.join(parent, name)
            if os.path.isdir(path) and not os.path.islink(path) and _is_profile_dir(parent):
                found.append(path)
    return sorted(found)


def _owning_target(path):
    """The Cargo target above an incremental dir. Cargo holds ``.cargo-lock`` open there
    during a build, so liveness is asked of the target, never of ``incremental/``."""
    parent = os.path.dirname(path)
    while parent != os.path.dirname(parent):
        if _is_cargo_target(parent):
            return parent
        parent = os.path.dirname(parent)
    return None


def still_idle_incremental(path, now):
    """The act-time re-check: a build may have run since the plan."""
    from cli_target_purge import _target_in_live_use
    target = _owning_target(path)
    if target is None or _old_size(path, now - INCREMENTAL_MIN_IDLE_S) is None:
        return False
    inside = os.path.join(os.path.realpath(target), os.path.relpath(path, target))
    return os.path.realpath(path) == inside and not _target_in_live_use(target)


def _hold_build_locks(profile_dir):
    """Exclusive holds on Cargo's lock files, or None when a build holds one. A build
    that starts during the delete then waits for the lock instead of failing."""
    fds = []
    try:
        locks = glob.glob(os.path.join(glob.escape(profile_dir), ".cargo*lock"))
        for lock in locks:
            fds.append(os.open(lock, os.O_RDONLY))
            fcntl.flock(fds[-1], fcntl.LOCK_EX | fcntl.LOCK_NB)
        if locks:
            return fds
    except OSError:
        pass
    for fd in fds:
        os.close(fd)
    return None


@contextlib.contextmanager
def reclaim_guard(cls, path, now):
    """Yields whether ``path`` may go now. The liveness read runs before the holds:
    our own open lock files would read as a live process in the target."""
    from cli_target_purge import _target_in_live_use
    if cls == CLS:
        yield still_stale(path, now)
    elif cls != INCREMENTAL_CLS:
        yield not _target_in_live_use(path)
    else:
        fds = _hold_build_locks(os.path.dirname(path)) if still_idle_incremental(path, now) else None
        try:
            yield fds is not None
        finally:
            for fd in fds or ():
                os.close(fd)


def reclaim(a, path, now, nbytes, rm):
    """The act for a GUARDED class: freed bytes, or -1 when a build or a test run
    started since the plan."""
    if a.get("cls") == HOME_TMP_CLS:
        from watchdog.disk_guard_home_tmp import reclaim as reclaim_home_tmp
        return reclaim_home_tmp(path, now, rm, min_age_days=a.get("floor_days"),
                                tmp_root=a.get("tmp_root"))
    with reclaim_guard(a["cls"], path, now) as allowed:
        if not allowed:
            return -1
        from watchdog.disk_guard_cargo_sweep import drop_session_locks
        bases = [path] if a["cls"] == INCREMENTAL_CLS else _incremental_dirs(path) if a["cls"] == CLS else []
        for crate in (c for base in bases for c in _subdirs(base)):
            drop_session_locks(crate)
        rm(path)
    return nbytes


def _can_delete(path):
    """Every dir under ``path`` is writable here and no other holder has its build locks.
    Else the same target would fail or be refused on every later pass."""
    for dirpath, _dirnames, _filenames in os.walk(path):
        if not os.access(dirpath, os.W_OK | os.X_OK):
            return False
    fds = _hold_build_locks(os.path.dirname(path))
    for fd in fds or ():
        os.close(fd)
    return fds is not None


def _idle_rows(target, limit):
    """The target's idle, deletable incremental dirs: ``[(dir, bytes)]``."""
    sized = [(d, _old_size(d, limit)) for d in _incremental_dirs(target)]
    sized = [(d, size) for d, size in sized if size]
    return sized


def discover_idle_incremental(home=None, now=None, live_fn=None):
    """Rows ``{cls, path, bytes, reason}``; ``reason`` None means a delete candidate.
    Candidates come from the largest target that can really be deleted."""
    if live_fn is None:
        from cli_live_snapshot import batch_checker
        live_fn = batch_checker()
    home = home or os.path.expanduser("~")
    limit = now - INCREMENTAL_MIN_IDLE_S
    rows, candidates = [], []

    def _keep(target, reason):
        rows.append({"cls": INCREMENTAL_CLS, "path": target, "bytes": 0, "reason": reason})

    for target in _cargo_targets(home):
        try:
            if live_fn(target):
                if _incremental_dirs(target):
                    _keep(target, "in live use")
                continue
            sized = _idle_rows(target, limit)
            if sized and all(_can_delete(d) for d, _size in sized):
                candidates.append(sized)
            elif sized:
                _keep(target, "cannot delete or lock")
        except OSError as e:
            _keep(target, "unreadable: %s" % e)
    if candidates:
        largest = max(candidates, key=lambda sized: sum(size for _d, size in sized))
        rows += [{"cls": INCREMENTAL_CLS, "path": d, "bytes": size, "reason": None}
                 for d, size in largest]
    return rows


def plan_idle_incremental(home, now, level, norm_action):
    """#1286 — incremental output of an idle Cargo target, at critical disk only."""
    if level != "critical":
        return []
    try:
        return [norm_action(INCREMENTAL_CLS, r, "delete")
                for r in discover_idle_incremental(home=home, now=now)]
    except Exception as e:
        return [{"cls": INCREMENTAL_CLS, "path": "-", "bytes": 0, "kind": "skip",
                 "reason": "build-incremental discovery error: %r" % e}]


def pytest_lock_live(run):
    """#1472: pytest writes its pid into ``<run>/.lock`` and removes it on exit, so
    an overlapping older session (not the ``pytest-current`` target) stays."""
    try:
        pid = int((run / ".lock").read_text().strip())
        return pid > 0 and os.path.exists("/proc/%d" % pid)
    except (OSError, ValueError):
        return False


def keep_live_tmp_test(rows):
    """A test-runner dir with an old newest file can still belong to a running process."""
    if any(r.get("path") and r.get("reason") is None for r in rows):
        from cli_live_snapshot import batch_checker
        live_fn = batch_checker()
        for row in rows:
            if row.get("path") and row.get("reason") is None and live_fn(row["path"]):
                row["reason"] = "in live use"
    return rows
