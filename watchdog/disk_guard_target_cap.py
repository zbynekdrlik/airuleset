"""#1318 size budget (owner 15.11.2026): a Cargo ``target/`` may hold at most its cap.

Every other build rule judges by AGE, so a project that builds every day with new
hashes never has anything old enough and grows without limit (dev1, 15.11.: 494.5 G of
761 G used were ``target/`` dirs, dstack alone 218 G). The disk guard asks on EVERY
poll, whatever the filesystem level, as the account (never as root), whether a target
is due (each at most once per MEASURE_INTERVAL_S); a due pass runs DETACHED as the
transient user unit UNIT_NAME (niced, idle I/O), never inside the poll budget:

- **copies** (#1506): a version bump gives every workspace program a new hash and Cargo
  leaves the old one (dev1, 22.12.: up to 59 copies of one test program, 467 GB of
  targets). In a target over COPIES_FROM_GB a unit goes once KEEP_COPIES newer copies of
  the same program with the same settings have existed for COPIES_SETTLED_S and it is
  older than COPY_IDLE_S. The count is what a resting project keeps, however long it
  rests. A copy read within COPY_IDLE_S stays too: a return to an old version compiles
  nothing then, and ``cargo test`` frees the build lock before it runs its programs
  (reviews 2 and 3 broke one). But a search over the tree reads everything (22.12.: all
  3091 copies of obs, back to November), so on a disk over FULL_PCT a read counts only
  until QUIET_S without any Cargo (noted by every poll). The KEEP_USED copies used last
  stay in any case: a project may work on an old version;
- **incremental/** (#1506; dev1, 23.12.: 47 GB in six targets, 1,241 crate dirs in four hours,
  two thirds never used again): every new hash starts a dir. On a disk over FULL_PCT a crate
  name keeps KEEP_VERSIONS for each of its programs (lib, bin, tests and check share the
  name), at least KEEP_COPIES, and all compiled within SETTLED_S of its newest, so a resting
  project keeps its last work. Nobody starts these files, so no wait for Cargo is needed.
  Copies of programs are NOT counted that early: a script may start one without Cargo;
- **settings** (#1611): what a ``debug`` profile holds from before the box's Cargo settings
  changed (`settings_since`) goes once the same group was built after it and nothing read
  the old one for COPY_IDLE_S: Cargo cannot use it again. A project that has not built
  since keeps everything;
- the cap is ``SERVICE_ACCOUNTS[acct]["target_cap_gb"]`` (validated in
  ``cli_account_policy.validate_build_budget``), default DEFAULT_CAP_GB GiB, sized from
  the measured clean builds on dev1 with headroom, so a normal build never trips it;
- over the cap, whole STALE units and ``incremental/`` crate dirs go, least recently
  used first, until the target is under TARGET_FRACTION of the cap;
- a unit is the old layout's ``<name>-<hash>`` (``deps/``, ``build/``,
  ``.fingerprint/`` entries) or Cargo 1.100's ``<profile>/build/<pkg>/<hash>/`` dir;
  its last use is the newest ``max(atime, mtime)`` in its fingerprint dir;
- never a candidate (owner 15.11.: the cap must never disturb development): anything
  used within MIN_IDLE_S (the owner's 24 h, doubled because relatime bumps an atime
  at most once a day), the newest unit of each group while used within 14 days
  (package + its source id + the unit kinds its fingerprint names, so one clean
  build stays whole; a superseded dependency version ages out), the newest
  incremental dir of a crate, a unit found in use at the last act (KEEP_S), and
  (under Cargo's held build lock) any unit with an entry a running process maps,
  holds open or sits in;
- a target still over the cap after that is noted in the guard journal once a day
  (CAP-OVER) and left alone: no footer, no ping, no harder rule;
- the detached run stops between targets at CHILD_MAX_S; a target the deadline or a
  build's lock stopped comes back in RETRY_CUT_S, quietly;
- anti-thrash: every removed key is remembered 90 days; a key that comes back was rebuilt by
  a later build, so it is logged once (CAP-THRASH) and protected for as long as it
  exists (plus MEMORY_DAYS): never a delete-rebuild loop.

The plan walks the target BEFORE the lock (a walk under the lock would hold a starting
build); the act holds ``.cargo*lock`` of the profile for at most HOLD_S at a time,
takes a ``/proc`` snapshot under it and re-checks every unit. A unit loses its
fingerprint FIRST: a kill mid-unit leaves a unit Cargo rebuilds, never one it reads as
fresh with ``out/`` gone. State lives in ``~/.claude/disk-guard/target-cap.json``.
"""
import json
import os
import pwd
import sys
import time

from watchdog import disk_guard_cargo_sweep as cs
from watchdog.disk_guard_stale_build import (WORK_PRODUCTS, _cargo_targets, _hold_build_locks, _is_cargo_target,
                                             _scratch_roots, _scratch_targets, _subdirs, profile_children,
                                             read_small_json)

CLS = "target-cap"
DEFAULT_CAP_GB = 40
GIB = 1 << 30
DAY = 86400
COPIES_FROM_GB = 4                # a smaller target is not worth the walk
KEEP_COPIES = 4                   # two versions, each built alone and with the workspace
COPIES_SETTLED_S = 12 * 3600      # a day of many version bumps keeps all of them till the next
KEEP_USED = 2                     # ... and this many of the last used, however old
KEEP_VERSIONS = 2                 # incremental dirs per program of the crate name, on a full disk
SETTLED_S = 2 * 3600              # ... beyond that a dir goes this long before the crate's newest
QUIET_S = 2 * 3600                # no Cargo of the account for this long: nobody works there
POLL_GAP_S = 600                  # a longer gap between two looks: nobody knows, count anew
FULL_PCT = 85                     # a disk fuller than this: a read alone keeps no old copy
COPY_IDLE_S = 36 * 3600           # relatime hides up to a day, so 12 hours surely without a use
TARGET_FRACTION = 0.8
MIN_IDLE_S = cs.MAX_AGE_DAYS * DAY   # owner's 24 h; relatime makes 1 day unsafe
MEMORY_DAYS = 7                   # a protected key gone this long, a target unseen this long
REMOVED_MEMORY_DAYS = 90          # a weekly config rebuilt after 8 days is still known
NEWEST_KEEP_S = 14 * DAY          # a group's newest unit is kept only while used this recently
KEEP_S = DAY                      # a unit found in use is not planned again for a day
MEASURE_INTERVAL_S = 3600         # a dstack-size walk takes ~20 s: once an hour per target
OVER_LOG_INTERVAL_S = DAY         # a target left over the cap is noted once a day
CAP_BUDGET_S = 120                # one target's act (after its walk) stops between units
HOLD_S = 2                        # a starting build waits at most this (+ one snapshot)
RETRY_CUT_S = 600                 # a cut or lock-blocked target is due again this soon
CHILD_MAX_S = 600                 # the detached run stops between targets past this
UNIT_MAX_S = 900                  # systemd kills a run past this (fingerprint-first = safe)
UNIT_NAME = "airuleset-target-cap"
UNIT_PROPERTIES = ("Nice=10", "IOSchedulingClass=idle")
STATE_NAME = "target-cap.json"
LAUNCH_NAME = "target-cap.launched"
LOCK_NAME = "target-cap.lock"
# not `-m`: the watchdog package imports this module first, so runpy would load a
# second copy as __main__ (a RuntimeWarning in the journal, two module states)
CHILD_CODE = ("import sys; from watchdog.disk_guard_target_cap import main; "
              "sys.exit(main(['--run'] + sys.argv[1:]))")
CUTS_NOTE = 3                     # this many cut passes in a row = one daily CAP-SKIP
_FP_SKIP = {"invoked.timestamp"}
_SETTINGS = ("features", "profile", "target", "config", "compile_kind", "rustflags")
_FP_PREFIXES = ("dep-", "output-")
_HEX = frozenset("0123456789abcdef")
_STAMP_MAPS = ("removed", "protected", "kept")
_STAMPS = ("measured", "seen", "over_logged", "skip_logged", "cuts", "bytes", "built")


# --------------------------------------------------------------------------- #
# the declaration
# --------------------------------------------------------------------------- #
def cap_bytes(user=None, accounts=None):
    """The account's cap in bytes: its declared ``target_cap_gb`` or the default."""
    try:
        user = user or pwd.getpwuid(os.getuid()).pw_name
        if accounts is None:
            import cli_account_bootstrap
            accounts = cli_account_bootstrap.SERVICE_ACCOUNTS
        gb = (accounts.get(user) or {}).get("target_cap_gb", DEFAULT_CAP_GB)
    except Exception as e:      # noqa: BLE001 — an unreadable declaration keeps the default
        cs._warn("cap declaration unreadable, default", user, e)
        gb = DEFAULT_CAP_GB
    if type(gb) is not int or gb <= 0:
        gb = DEFAULT_CAP_GB
    return gb * GIB


# --------------------------------------------------------------------------- #
# measuring
# --------------------------------------------------------------------------- #
class Cut(Exception):
    """The pass reached its deadline: retried in RETRY_CUT_S, nothing decided."""


def _check(deadline):
    if deadline is not None and time.monotonic() > deadline:
        raise Cut()


def target_size(target, deadline=None, rec=None):
    """Apparent bytes of ``target`` (``st_size``; the cap is set in apparent bytes):
    every inode once (Cargo hard-links uplifted binaries), never through a symlink.
    An entry gone mid-walk (a build) is skipped. ``rec["built"]`` = its newest file's time."""
    seen, total, newest = set(), 0, 0
    for dirpath, _dirs, files in os.walk(target):
        _check(deadline)
        for name in files:
            try:
                st = os.lstat(os.path.join(dirpath, name))
            except FileNotFoundError:
                continue
            if (st.st_dev, st.st_ino) not in seen:
                seen.add((st.st_dev, st.st_ino))
                total += st.st_size
                newest = max(newest, st.st_mtime)
    if rec is not None:
        rec["built"] = newest
    return total


def _kinds(fp_dir):
    """The unit kinds a fingerprint dir names (``lib-serde``, ``test-lib-app``,
    ``run-build-script-build-script-build``) and the first ``*.json`` in it: a lib,
    its build script, its test harness and a bin of one package are separate groups."""
    out, first_json = set(), None
    with os.scandir(fp_dir) as it:
        for e in it:
            name = e.name
            if name in _FP_SKIP:
                continue
            if name.endswith(".json"):
                first_json = min(first_json or e.path, e.path)
                name = name[:-5]
            for p in _FP_PREFIXES:
                if name.startswith(p):
                    name = name[len(p):]
            out.add(name)
    return tuple(sorted(out)), first_json


def _identity(profile, pkg, fp_dir):
    """``(group, program)``. The group holds the package's source id (the fingerprint
    JSON's ``path`` hash): ``syn`` 1.x and 2.x share name and kinds but not this. The
    program adds the settings Cargo keeps apart (its ``profile`` hash covers check, test
    and build); None when they cannot be read. Read with O_NOATIME (``read_small_json``),
    so reading never makes a stale unit look used."""
    kinds, first_json = _kinds(fp_dir)
    data = read_small_json(first_json) if first_json else None
    data = data if isinstance(data, dict) else None
    group = ("u", profile, pkg, str(data.get("path")) if data else None, kinds)
    if not data or not all(k in data for k in _SETTINGS):
        return group, None
    return group, group + tuple(str(data[k]) for k in _SETTINGS)


def _built(fp_dir):
    """When Cargo built the unit: the mtime of its ``invoked.timestamp``."""
    try:
        return os.lstat(os.path.join(fp_dir, "invoked.timestamp")).st_mtime
    except FileNotFoundError:
        return None


class Unit:
    """One removable thing: a unit or an incremental crate dir. ``program`` and ``built``
    (None when unknown) are for the copies rule, ``copy`` marks what that rule chose,
    ``read`` a chosen copy that must stay if a Cargo of this account runs by then."""
    __slots__ = ("key", "group", "last", "entries", "fp_dirs", "incremental", "profile",
                 "program", "built", "copy", "read")

    def __init__(self, key, group, last, entries, fp_dirs, incremental, profile,
                 program=None, built=None):
        self.key, self.group, self.last = key, group, last
        self.entries, self.fp_dirs = entries, fp_dirs
        self.incremental, self.profile = incremental, profile
        self.program, self.built, self.copy = program, built, False
        self.read = False              # an old copy chosen although read lately

    def paths(self):
        return self.entries + self.fp_dirs


def _old_layout(target, profile, deadline=None):
    """``<name>-<hash>`` units of the pre-1.100 layout. A unit that vanishes under
    the walk (a build is replacing it) is skipped: it is in use, not a candidate."""
    fps = cs._fingerprints(profile)
    entries = {}
    for sub in cs._UNIT_DIRS:
        for h, paths in cs._grouped(os.path.join(profile, sub), set(fps)).items():
            entries.setdefault(h, []).extend(paths)
    units = []
    for h, dirs in fps.items():
        _check(deadline)
        if not dirs:
            continue
        pkg = os.path.basename(dirs[0])[:-17]
        try:
            group, program = _identity(profile, pkg, dirs[0])
            units.append(Unit(os.path.relpath(dirs[0], target), group,
                              max(cs._last_use(d) for d in dirs),
                              sorted(entries.get(h, [])), dirs, False, profile,
                              program if len(dirs) == 1 else None, _built(dirs[0])))
        except FileNotFoundError:
            continue        # replaced by a running build right now: in use
    return units


def _new_layout(target, profile, deadline=None):
    """Cargo 1.100's ``build/<pkg>/<hash>/`` units (``fingerprint/``, ``out/``, ``run/``)."""
    base = os.path.join(profile, "build")
    units = []
    if not os.path.isdir(base) or os.path.islink(base):
        return units
    with os.scandir(base) as pkgs:
        for pkg in pkgs:
            if not pkg.is_dir(follow_symlinks=False) or cs._hash_of(pkg.name):
                continue
            try:
                hashes = list(os.scandir(pkg.path))
            except FileNotFoundError:
                continue    # removed under the walk
            for h in hashes:
                _check(deadline)
                fp = os.path.join(h.path, "fingerprint")
                if (len(h.name) != 16 or not set(h.name) <= _HEX
                        or not h.is_dir(follow_symlinks=False)
                        or not os.path.isdir(fp) or os.path.islink(fp)):
                    continue
                try:
                    group, program = _identity(profile, pkg.name, fp)
                    units.append(Unit(os.path.relpath(h.path, target), group,
                                      cs._last_use(fp), [h.path], [fp], False, profile,
                                      program, _built(fp)))
                except FileNotFoundError:
                    continue    # replaced by a running build right now: in use
    return units


def _incremental(target, profile, deadline=None):
    """``incremental/<crate>-<id>`` dirs (rustc's cache; the unit-hash rules do not apply)."""
    base = os.path.join(profile, "incremental")
    units = []
    if not os.path.isdir(base) or os.path.islink(base):
        return units
    with os.scandir(base) as it:
        for e in it:
            _check(deadline)
            m = cs._CRATE_RX.match(e.name)
            if m and e.is_dir(follow_symlinks=False):
                try:
                    units.append(Unit(os.path.relpath(e.path, target),
                                      ("i", profile, m.group(1)), cs._crate_last_use(e.path),
                                      [e.path], [], True, profile,
                                      built=os.lstat(e.path).st_mtime))    # each compile makes a session dir
                except FileNotFoundError:
                    continue    # rustc is rotating this session dir: in use
    return units


def profiles(target):
    """Cargo profile dirs (a ``.cargo-lock`` beside them) of either layout. A profile
    with no lock file is never touched: there is nothing to hold against a build."""
    found = set()
    for name in (".fingerprint", "build", "incremental"):
        found.update(os.path.dirname(p) for p in profile_children(target, name))
    return sorted(found)


def collect(target, deadline=None):
    """Every unit and incremental dir of ``target``."""
    out = []
    for profile in profiles(target):
        out += _old_layout(target, profile, deadline) + _new_layout(target, profile, deadline)
        out += _incremental(target, profile, deadline)
    return out


def _freeable(unit):
    """Bytes removing ``unit`` frees; an entry gone since the walk frees nothing."""
    total = 0
    for p in dict.fromkeys(unit.paths()):
        if any(p != q and p.startswith(q + os.sep) for q in unit.entries):
            continue                   # a new-layout fingerprint inside its unit dir
        try:
            total += cs._freeable(p)
        except FileNotFoundError:
            continue
    return total


# --------------------------------------------------------------------------- #
# planning
# --------------------------------------------------------------------------- #
def _owner(st):
    return st.st_uid


def _quiet_path(home):
    return os.path.join(home, ".claude", "disk-guard", "cargo-quiet.json")


def note_cargo(home, now):
    """One poll's look for a Cargo of this account: since when there was none."""
    since, polled = _quiet(home)
    if since is None or not 0 <= now - polled <= POLL_GAP_S or cargo_running():
        since = now
    path = _quiet_path(home)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        json.dump({"since": since, "polled": now}, f)
    os.replace(path + ".tmp", path)


def _quiet(home):
    try:
        with open(_quiet_path(home), encoding="utf-8") as f:
            d = json.load(f)
        return float(d["since"]), float(d["polled"])
    except (OSError, ValueError, KeyError, TypeError):    # airuleset:script-ok unknown: count anew
        return None, 0.0


def cargo_quiet(home, now):
    """True when no Cargo of this account ran for QUIET_S and the polls saw it."""
    since, polled = _quiet(home)
    return (since is not None and 0 <= now - polled <= POLL_GAP_S and now - since >= QUIET_S
            and not cargo_running())


def cargo_running(proc="/proc", uid=None):
    """True while this account runs a Cargo (``cargo``, ``cargo-nextest``,
    ``cargo-mutants`` ...), and when /proc cannot be read."""
    uid = os.getuid() if uid is None else uid
    try:
        pids = [e for e in os.scandir(proc) if e.name.isdigit()]
    except OSError:
        return True
    for e in pids:
        try:
            if _owner(e.stat()) in (uid, 0):     # root builds in anyone's tree
                with open(os.path.join(e.path, "comm"), encoding="utf-8", errors="replace") as f:
                    if f.read().startswith("cargo"):
                        return True
        except OSError:                # airuleset:script-ok it ended between the two reads
            continue
    return False


def disk_full(path):
    """True when the disk of ``path`` is over FULL_PCT (``df``'s own percentage)."""
    v = os.statvfs(path)
    used = v.f_blocks - v.f_bfree
    return used * 100 > FULL_PCT * (used + v.f_bavail)


def _old_copies(units, now, reads_count=True):
    """The units older than COPY_IDLE_S that have KEEP_COPIES newer copies of the
    same program, all of them there for COPIES_SETTLED_S, and are not among its
    KEEP_USED last used; with ``reads_count`` only those also unread for
    COPY_IDLE_S. Oldest first."""
    programs, limit = {}, now - COPY_IDLE_S
    for u in units:
        if u.program is not None and u.built is not None:
            programs.setdefault(u.program, []).append(u)
    out = []
    for copies in programs.values():
        used = {id(u) for u in sorted(copies, key=lambda u: (-u.last, -u.built))[:KEEP_USED]}
        copies.sort(key=lambda u: -u.built)
        out += [u for i, u in enumerate(copies)
                if i >= KEEP_COPIES and id(u) not in used and copies[i - KEEP_COPIES].built <= now - COPIES_SETTLED_S
                and (u.last if reads_count else u.built) < limit]
    return sorted(out, key=lambda u: u.built)


def settings_since(path=None):
    """When the box's Cargo settings last changed what a dev build makes, or None."""
    from cli_host_memory_guard import CARGO_CONFIG_PATH, CARGO_LIBS
    path = path or CARGO_CONFIG_PATH
    try:
        with open(path, encoding="utf-8") as f:
            return os.fstat(f.fileno()).st_mtime if CARGO_LIBS in f.read() else None
    except OSError:                    # airuleset:script-ok most boxes have no such file
        return None


def _other_settings(units, now, since):
    """The units and incremental dirs of a ``debug`` profile from before ``since`` that were
    built again after it and not read for COPY_IDLE_S. Oldest first."""
    if since is None or now < since + COPY_IDLE_S:
        return []
    again = {u.group for u in units if u.built is not None and u.built >= since}
    return sorted((u for u in units if u.group in again and u.built is not None and u.built < since
                   and u.last < now - COPY_IDLE_S and os.path.basename(u.profile) == "debug"), key=lambda u: u.built)


def _old_incremental(units):
    """The incremental dirs beyond the newest KEEP_VERSIONS for each program of that crate name
    (at least KEEP_COPIES), last compiled more than SETTLED_S before its newest. Oldest first."""
    crates, programs = {}, {}
    for u in units:
        if u.incremental:
            crates.setdefault(u.group, []).append(u)
        else:
            for kind in u.group[4]:            # ``test-integration-test-all`` compiles crate ``all``
                programs.setdefault((u.profile, kind.replace("-", "_")), set()).add(u.program or u.group)
    out = []
    for (_i, profile, crate), dirs in crates.items():
        mine = set().union(*(found for (where, kind), found in programs.items()
                             if where == profile and kind.endswith("_" + crate)))
        dirs.sort(key=lambda u: -u.built)
        out += [u for u in dirs[max(KEEP_COPIES, KEEP_VERSIONS * len(mine)):]
                if u.built < dirs[0].built - SETTLED_S]
    return sorted(out, key=lambda u: u.built)


def plan(target, cap, now, exclude=(), size=None, deadline=None, rebuilt=(), quiet=False):
    """``(size, chosen units, projected size)``: the old copies, then over the cap the
    units unused for MIN_IDLE_S. Under COPIES_FROM_GB (and the cap) nothing is chosen.
    ``rebuilt`` (removed once, built again) stays out as well, an old copy only while read
    within NEWEST_KEEP_S. Liveness is NOT asked here: the act asks it under the held lock. A group's
    ``quiet`` (`cargo_quiet`): on a full disk a read keeps no old copy.
    newest unit is kept only while used within NEWEST_KEEP_S: a superseded
    dependency version (its own source id, so its own group) must not stay forever."""
    size = target_size(target, deadline) if size is None else size
    if size <= min(cap, COPIES_FROM_GB * GIB):
        return size, [], size
    units, projected, chosen = collect(target, deadline), size, []
    full = disk_full(target)
    for u in dict.fromkeys(_old_copies(units, now, not (quiet and full)) + _other_settings(units, now, settings_since())
                           + (_old_incremental(units) if full else [])):
        _check(deadline)
        stays = u.key in exclude or (u.key in rebuilt and u.last >= now - NEWEST_KEEP_S)
        freed = 0 if stays else _freeable(u)
        if freed:
            u.copy, u.read = True, u.last >= now - COPY_IDLE_S and not u.incremental
            chosen.append(u)
            projected -= freed
    if projected <= cap:
        return size, chosen, projected
    by_group = {}
    for u in units:
        if not u.copy:
            by_group.setdefault(u.program or u.group, []).append(u)
    cands = []
    for units in by_group.values():
        units.sort(key=lambda u: u.last)
        keep = 1 if units[-1].last >= now - NEWEST_KEEP_S else 0
        cands += [u for u in units[:len(units) - keep]
                  if u.last < now - MIN_IDLE_S and u.key not in exclude and u.key not in rebuilt]
    cands.sort(key=lambda u: u.last)
    goal = cap * TARGET_FRACTION
    for u in cands:
        if projected <= goal:
            break
        _check(deadline)
        freed = _freeable(u)
        if freed:
            chosen.append(u)
            projected -= freed
    return size, chosen, projected


# --------------------------------------------------------------------------- #
# state
# --------------------------------------------------------------------------- #
def _state_path(home):
    return os.path.join(home, ".claude", "disk-guard", STATE_NAME)


def _num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _clean_rec(rec):
    """One target's record with every malformed field dropped (a torn or
    hand-edited file must never break the pass, #1318 review)."""
    if not isinstance(rec, dict):
        return {}
    out = {k: rec[k] for k in _STAMPS if _num(rec.get(k))}
    for k in _STAMP_MAPS:
        m = rec.get(k)
        if isinstance(m, dict):
            out[k] = {key: t for key, t in m.items() if isinstance(key, str) and _num(t)}
    return out


def load_state(home):
    """The cap memory, shape-checked; a missing or broken file starts empty."""
    try:
        with open(_state_path(home), encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        data = {}
    except (OSError, ValueError) as e:
        cs._warn("state unreadable, starting empty", _state_path(home), e)
        data = {}
    data = data if isinstance(data, dict) else {}
    targets = data.get("targets") if isinstance(data.get("targets"), dict) else {}
    listed = data.get("list") if isinstance(data.get("list"), list) else None
    return {"targets": {t: _clean_rec(r) for t, r in targets.items() if isinstance(t, str)},
            "listed": data["listed"] if _num(data.get("listed")) else 0,
            "list": [t for t in listed if isinstance(t, str)] if listed is not None else None}


def save_state(home, state):
    p = _state_path(home)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f)
    os.replace(tmp, p)


def _recreated(rec, target, now, note):
    """Removed keys that exist again were rebuilt: protected for as long as they
    exist and MEMORY_DAYS after, noted ONCE per pass with a count (a project idle
    for weeks can bring back thousands at once). Old memory is dropped."""
    limit = now - MEMORY_DAYS * DAY
    removed = {k: t for k, t in rec.get("removed", {}).items()      # incremental dirs: a thousand a day
               if t >= (limit if "/incremental/" in k else now - REMOVED_MEMORY_DAYS * DAY)}
    protected = {}
    for key, t in rec.get("protected", {}).items():
        if os.path.lexists(os.path.join(target, key)):
            protected[key] = now
        elif t >= limit:
            protected[key] = t
    back = sorted(k for k in removed if os.path.lexists(os.path.join(target, k)))
    for key in back:
        protected[key] = now
        del removed[key]
    if back:
        note("CAP-THRASH", target, 0, "%d unit(s) rebuilt after the cap removed them, "
             "now kept while they exist: %s" % (len(back), ", ".join(back[:3])))
    rec["removed"], rec["protected"] = removed, protected
    return protected


# --------------------------------------------------------------------------- #
# acting
# --------------------------------------------------------------------------- #
def _unit_last(unit):
    """The unit's last use now, or None when its fingerprint is gone."""
    if unit.incremental:
        return cs._crate_last_use(unit.entries[0]) if os.path.isdir(unit.entries[0]) else None
    fp = [d for d in unit.fp_dirs if os.path.isdir(d) and not os.path.islink(d)]
    return max(cs._last_use(d) for d in fp) if fp else None


def _still_removable(unit, snapshot, now):
    """The act-time re-check under the held lock: unused since the plan, idle
    MIN_IDLE_S (an old copy is not judged by time), no entry in use, and no rustc
    session lock held."""
    paths = [p for p in unit.paths() if os.path.lexists(p)]
    last = _unit_last(unit) if paths else None
    if last is None or last > unit.last or (last >= now - MIN_IDLE_S and not unit.copy):
        return False
    if any(cs._used(snapshot, p) for p in paths):
        return False
    return not unit.incremental or cs._session_locks_free(unit.entries[0])


def _remove(unit):
    """The fingerprint FIRST, then the rest. A kill or a failure after it leaves
    output with no fingerprint (Cargo rebuilds it; an orphan file only leaks space),
    never a fingerprint over a half-gone ``out/`` that Cargo reads as fresh (it then
    fails the build, measured with Cargo 1.100 in the #1318 review)."""
    if unit.incremental:
        cs.drop_session_locks(unit.entries[0])
        return cs._remove(unit.entries[0])
    freed = 0
    for fp in unit.fp_dirs:
        if os.path.lexists(fp):
            freed += cs._remove(fp)
    for entry in unit.entries:
        if os.path.lexists(entry):
            freed += cs._remove(entry)
    return freed


def _one(u, target, snapshot, now, note, removed, kept):
    """Re-check and remove one unit under the held lock; returns the bytes freed."""
    path = os.path.join(target, u.key)
    try:
        ok = _still_removable(u, snapshot, now)
    except FileNotFoundError:
        return 0            # a build replaced it a moment ago: in use, not "kept"
    if not ok:
        if any(os.path.lexists(q) for q in u.paths()):
            kept[u.key] = now
            note("CAP-KEEP", path, 0, "used or in use since the plan; kept a day")
        return 0
    try:
        got = _remove(u)
    except OSError as e:
        cs._warn("cannot remove", path, e)
        if u.fp_dirs and not any(os.path.lexists(d) for d in u.fp_dirs):
            removed[u.key] = now     # its fingerprint is gone: a rebuild is known
        return 0
    if not os.path.lexists(path):
        removed[u.key] = now
    note("CAP-REMOVE", path, got, "last used %s"
         % time.strftime("%Y-%m-%d %H:%M", time.localtime(u.last)))
    return got


def _act_profile(target, profile, units, now, deadline, note, removed, kept):
    """One profile's units, the build lock held at most HOLD_S at a time.
    Returns ``(freed, locked, cut)``."""
    freed, i = 0, 0
    while i < len(units):
        if time.monotonic() > deadline:
            return freed, False, True
        fds = _hold_build_locks(profile)
        if fds is None:
            return freed, True, False
        try:
            snapshot = cs._snapshot()
            if snapshot is None:
                note("CAP-SKIP", profile, 0, "/proc unusable, nothing removed")
                return freed, False, False
            running = any(u.read for u in units[i:]) and cargo_running()
            hold_end = min(time.monotonic() + HOLD_S, deadline)
            start = i              # at least one unit per hold: a slow snapshot never spins
            while i < len(units) and (i == start or time.monotonic() <= hold_end):
                if not (running and units[i].read):      # else: tried again next pass
                    freed += _one(units[i], target, snapshot, now, note, removed, kept)
                i += 1
        finally:
            for fd in fds:
                os.close(fd)
    return freed, False, False


def _act(target, chosen, now, deadline, note, removed, kept):
    """Remove the chosen units profile by profile. ``(freed, locked, cut)``."""
    freed, locked = 0, False
    by_profile = {}
    for u in chosen:
        by_profile.setdefault(u.profile, []).append(u)
    for profile, units in sorted(by_profile.items()):
        got, was_locked, was_cut = _act_profile(target, profile, units, now, deadline,
                                                note, removed, kept)
        freed += got
        locked = locked or was_locked
        if was_cut:
            return freed, locked, True
    return freed, locked, False


def enforce_target(target, cap, now, rec, note, dry_run=False, act_s=CAP_BUDGET_S,
                   deadline=None, quiet=False):
    """One target's pass: ``{path, bytes, cap, state, why}``; ``state`` is ``ok``
    (at most the cap), ``reduced`` (now under TARGET_FRACTION of it), ``reducing``
    (the deadline or a build's lock stopped it with stale units left), ``refused``
    (the mount cannot be trusted) or ``over``."""
    refusal = cs.mount_refusal(target)
    if refusal:
        return {"path": target, "bytes": 0, "cap": cap, "state": "refused", "why": refusal}
    protected = (rec.get("protected", {}) if dry_run
                 else _recreated(rec, target, now, note))
    kept = {k: t for k, t in rec.get("kept", {}).items() if t >= now - KEEP_S}
    try:
        size = target_size(target, deadline, rec)
        size, chosen, projected = plan(target, cap, now, set(kept), size=size, deadline=deadline,
                                       rebuilt=set(protected), quiet=quiet)
    except Cut:
        return {"path": target, "bytes": 0, "cap": cap, "state": "reducing", "retry": True}
    row = {"path": target, "bytes": size, "cap": cap,
           "plan_bytes": size - projected, "plan_units": len(chosen)}
    if size <= cap and not chosen:
        row["state"] = "ok"
        return row
    over = projected > cap or not all(u.copy for u in chosen)
    goal = cap * TARGET_FRACTION if over else cap
    reachable = projected <= goal
    if dry_run:
        row["state"] = "reduced" if reachable else "over"
        return row
    act_end = time.monotonic() + act_s           # the walk above is not charged to it
    act_end = act_end if deadline is None else min(act_end, deadline)
    try:
        freed, locked, cut = _act(target, chosen, now, act_end, note,
                                  rec.setdefault("removed", {}), kept)
    finally:
        rec["kept"] = kept
    row.update(bytes=size - freed, freed=freed, retry=locked or cut)
    if locked or cut:
        row["state"] = "reducing"
    elif size - freed <= goal:
        row["state"] = "reduced"
    else:
        row["state"] = "over"
        row["why"] = "everything else was used within %d h or is kept" % (MIN_IDLE_S // 3600)
    return row


def _owners(target, home):
    """It lies among work products or uploads, also behind a link: the owner's data (#1380)."""
    from watchdog.disk_guard import _protected_owner_path
    return os.path.join("", WORK_PRODUCTS, "") in target or _protected_owner_path(target, home) is not None


def _cache_targets(home):
    """Targets directly in ``~/.cache``, which the walk over the home does not enter (#1611)."""
    try:
        return [d for d in _subdirs(os.path.join(home, ".cache")) if _is_cargo_target(d, any_name=True)]
    except OSError:         # none, or not ours to read
        return []


def _targets(home, now, state, dry_run):
    """The account's Cargo targets, in its home and its scratchpads (dev1, 23.12.: 47 GB in one
    session's): walked at most once per MEASURE_INTERVAL_S. Another ``home`` has no scratchpads."""
    if dry_run or state.get("list") is None or now - state.get("listed", 0) >= MEASURE_INTERVAL_S:
        found = _cargo_targets(home, any_name=True)     # single units only, so any name is safe
        found += [t for t in _cache_targets(home) if os.path.realpath(t) not in {os.path.realpath(f) for f in found}]
        if os.path.realpath(home) == os.path.realpath(os.path.expanduser("~")):
            found += _scratch_targets(_scratch_roots(None))
        if not dry_run:
            state["list"], state["listed"] = found, now
            for t in found:
                state["targets"].setdefault(t, {})["seen"] = now
        return found
    return list(state["list"])


def _daily(rec, key, now, note, *args):
    if now - rec.get(key, 0) >= OVER_LOG_INTERVAL_S:
        rec[key] = now
        note(*args)


def _settle(rec, row, target, cap, now, note):
    """Bookkeeping after one target: retry time, the daily notes."""
    if row.get("retry"):
        rec["measured"] = now - MEASURE_INTERVAL_S + RETRY_CUT_S
        rec["cuts"] = rec.get("cuts", 0) + 1
        if rec["cuts"] >= CUTS_NOTE:
            _daily(rec, "skip_logged", now, note, "CAP-SKIP", target, row["bytes"],
                   "%d passes in a row stopped by the deadline or a build's lock; "
                   "next note in 24 h" % rec["cuts"])
    else:
        rec.pop("cuts", None)
    if row["state"] in ("ok", "reduced"):
        rec.pop("over_logged", None)
        rec.pop("skip_logged", None)
    elif row["state"] == "over":
        _daily(rec, "over_logged", now, note, "CAP-OVER", target, row["bytes"],
               "over the %d GiB cap; %s; next note in 24 h" % (cap // GIB, row["why"]))
    elif row["state"] == "refused":
        _daily(rec, "skip_logged", now, note, "CAP-SKIP", target, 0,
               "%s; next note in 24 h" % row["why"])


def enforce(home, now, dry_run=False, cap=None, act_s=CAP_BUDGET_S, deadline=None,
            flush=None):
    """Every DUE Cargo target under ``home`` (all of them in a dry run), until
    ``deadline``: ``(rows, decision tuples)``. The state is saved before any walk and
    after every target, and ``flush(lines)`` (the journal) is called with that
    target's decisions right then. Over the cap after a pass = one CAP-OVER a day."""
    lines = []

    def note(action, path, nbytes, reason):
        lines.append((action, path, nbytes, reason))

    state = load_state(home)
    tstate = state["targets"]
    if not dry_run:
        try:        # before any walk: an unwritable state (disk full) costs no walk
            save_state(home, state)
        except OSError as e:
            note("CAP-SKIP", _state_path(home), 0, "state unwritable, pass skipped: %r" % e)
            return [], lines
    found = _targets(home, now, state, dry_run)
    due = sorted((t for t in found if dry_run
                  or now - tstate.get(t, {}).get("measured", 0) >= MEASURE_INTERVAL_S),
                 key=lambda t: tstate.get(t, {}).get("measured", 0))
    cap = cap_bytes() if cap is None else cap
    rows, quiet = [], cargo_quiet(home, now)
    for target in due:
        if deadline is not None and time.monotonic() > deadline:
            break                   # the rest stay due for the next run
        rec = tstate.setdefault(target, {})
        if not dry_run:
            rec["measured"] = now
        try:
            if _owners(target, home):           # gates/buildnote.py names it, no machine cleans it
                row = {"path": target, "bytes": target_size(target, deadline, rec), "cap": cap, "state": "ok"}
            else:
                row = enforce_target(target, cap, now, rec, note, dry_run=dry_run, act_s=act_s,
                                     deadline=deadline, quiet=quiet)
        except (FileNotFoundError, Cut):        # a build replaced part of the tree under the walk, or no time is left
            row = {"path": target, "bytes": 0, "cap": cap, "state": "reducing", "retry": True}
        except OSError as e:
            row = {"path": target, "bytes": 0, "cap": cap, "state": "refused",
                   "why": "unreadable: %s" % e}
        rows.append(row)
        if not dry_run:
            rec["bytes"] = row["bytes"] or rec.get("bytes", 0)      # gates/buildnote.py tells the session
            _settle(rec, row, target, cap, now, note)
            try:
                save_state(home, state)
            except OSError as e:
                note("CAP-SKIP", _state_path(home), 0, "state unwritable: %r" % e)
                return rows, lines
            finally:
                if flush is not None:
                    flush(lines[:])
                    del lines[:]
    if not dry_run:
        for gone in [t for t, r in tstate.items()
                     if now - r.get("seen", now) > MEMORY_DAYS * DAY]:
            del tstate[gone]
        try:
            save_state(home, state)
        except OSError as e:
            note("CAP-SKIP", _state_path(home), 0, "state unwritable: %r" % e)
    return rows, lines


# --------------------------------------------------------------------------- #
# the poll hook and the detached run
# --------------------------------------------------------------------------- #
def due(home, now):
    """Read-only: does any target (or the target list) need a pass now?"""
    state = load_state(home)
    if state["list"] is None or now - state["listed"] >= MEASURE_INTERVAL_S:
        return True
    return any(now - state["targets"].get(t, {}).get("measured", 0) >= MEASURE_INTERVAL_S
               for t in state["list"])


def _launch(home):
    """Start the pass as the transient ``--user`` unit UNIT_NAME (the ONE launcher,
    ``watchdog/user_unit.py``): its own cgroup, niced and idle-I/O, killed after
    UNIT_MAX_S. A fixed unit name is the single-flight."""
    from watchdog import user_unit
    from watchdog.disk_guard_escalation import running_under_pytest
    if running_under_pytest():      # a test must never start a real pass on a real home
        return False, "systemd-run not used under test"
    repo = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return user_unit.launch(UNIT_NAME, repo,
                            [sys.executable, "-c", CHILD_CODE, home],
                            UNIT_MAX_S, env_keys=("PATH", "HOME", "LANG", "LC_ALL"),
                            env_prefixes=(), properties=UNIT_PROPERTIES)


def run_pass(home, now, dry_run, logs, is_root, launch_fn=None):
    """The disk-guard poll hook (every poll, any fs level): never as root, never
    raises; a dry run only says a pass is due. It only decides whether a pass is due and starts the
    detached run: a dstack-size pass takes longer than a whole poll (the #1318
    re-review measured it), so it never runs inside the poll budget. A launch is
    retried at most every RETRY_CUT_S; only a failed launch reaches the poll log."""
    if is_root:
        return
    try:
        if not dry_run and load_state(home)["list"] and disk_full(home):
            note_cargo(home, now)
        if not due(home, now):
            return
        if dry_run:
            logs.append("disk-guard: target-cap pass due (dry run: not launched)")
            return
        stamp = os.path.join(os.path.dirname(_state_path(home)), LAUNCH_NAME)
        try:
            last = os.stat(stamp).st_mtime
        except FileNotFoundError:
            last = 0
        if 0 <= now - last < RETRY_CUT_S:     # a future stamp (clock stepped back) never blocks
            return
        os.makedirs(os.path.dirname(stamp), exist_ok=True)
        with open(stamp, "w", encoding="utf-8") as f:
            f.write("%d\n" % now)
        os.utime(stamp, (now, now))
        from watchdog import user_unit
        ok, why = (launch_fn or _launch)(home)
        if not ok and why != user_unit.TIMEOUT_WHY:     # a timeout may have started it
            logs.append("disk-guard: target-cap launch failed (%s); retry in %d min"
                        % (why, RETRY_CUT_S // 60))
    except Exception as e:      # noqa: BLE001 — one pass must never break the poll
        logs.append("disk-guard: target-cap error: %r" % e)


def run_detached(home=None, now=None):
    """The detached run: every due target until CHILD_MAX_S, decisions to the guard
    journal. One run at a time (an flock beside the state, besides the unit name).
    Returns the journal lines it wrote; each target's lines are written as soon as
    that target is done, so a kill mid-run keeps the record of what was removed."""
    import fcntl
    from watchdog import disk_guard as dg
    home = home or os.path.expanduser("~")
    now = time.time() if now is None else now
    if os.geteuid() == 0:
        return []
    os.makedirs(os.path.dirname(_state_path(home)), exist_ok=True)
    fd = os.open(os.path.join(os.path.dirname(_state_path(home)), LOCK_NAME),
                 os.O_RDWR | os.O_CREAT, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return []               # another run is at it
        written = []

        def flush(lines):
            out = [dg._log_line(now, a, p, b, r) for a, p, b, r in lines]
            if not out:
                return
            try:
                dg._append_log(dg._log_path(home), out)
            except OSError as e:
                cs._warn("journal unwritable", dg._log_path(home), e)
            written.extend(out)
        _rows, rest = enforce(home, now, deadline=time.monotonic() + CHILD_MAX_S, flush=flush)
        flush(rest)
        return written
    finally:
        os.close(fd)


def main(argv=None):
    args = sys.argv[1:] if argv is None else argv
    if not args or args[0] != "--run" or len(args) > 2:
        sys.stderr.write("usage: main(['--run', <home>])  (the detached run, see _launch)\n")
        return 2
    out = run_detached(args[1]) if len(args) == 2 else run_detached()
    removed = sum(1 for ln in out if " CAP-REMOVE " in ln)
    print("target-cap: %d journal line(s), %d unit(s) removed" % (len(out), removed))
    return 0


if __name__ == "__main__":
    sys.exit(main())
