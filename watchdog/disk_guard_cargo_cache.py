"""#1611: the unpacked library sources no Cargo of the account uses any more.

Every account keeps its own: one folder per crate version (``registry/src``) and one checkout per
version of a git dependency (``git/checkouts``); a new version of one of our stacks is a new checkout
in every project (dev1, 30.12.2026: 35 GB, 30 versions of dstack in one account). Cargo takes them
only after a month without use, and the stable channel has no setting for it.

- **What is unused** says Cargo's own record of the last use (``.global-cache``); the files' dates say
  nothing, a search reads them too. The checkout used last of each repository stays however old it
  is: tests without Cargo read it by its path (mediabox).
- **Nothing is lost**: the packed ``.crate`` files and the git databases stay, and Cargo unpacks from
  them again without the network (a submodule's data only since Cargo 0.95).
- **Never under a build**: Cargo holds ``.package-cache-mutate`` shared while it compiles and
  ``.package-cache`` while it resolves (its ``src/util/cache_lock.rs``). Both are only tried, never
  waited for. Between the two a Cargo holds neither for a moment, so with both held any Cargo of the
  account ends the pass. Under them the folders are only renamed; the deletion comes after. A killed
  run so leaves no half crate that Cargo would take for a whole one, only what the next run deletes.
- A folder that cannot be moved or deleted (root built there once) is said and passed over.

Runs with the build folder pass (``disk_guard_target_cap.run_detached``). Stdlib only.
"""
import fcntl
import os
import sqlite3
import sys
import time
from urllib.parse import quote

from watchdog import disk_guard_cargo_sweep as cs

KEEP_DAYS = 3
DELETE_S = 240                         # then the rest waits for the next run: the unit is killed at 900 s
ASIDE = ".airuleset-unused"            # in `registry` and in `git`: Cargo and the backup pass both over
_LOCKS = (".package-cache-mutate", ".package-cache")        # Cargo's order
_KINDS = (("registry", "src", "SELECT p.name, t.name, t.timestamp FROM registry_src t"
                              " JOIN registry_index p ON p.id = t.registry_id"),
          ("git", "checkouts", "SELECT p.name, t.name, t.timestamp FROM git_checkout t"
                               " JOIN git_db p ON p.id = t.git_id"))


def _warn(what, path, err):
    sys.stderr.write("disk-guard cargo-cache: %s %s: %r\n" % (what, path, err))


def _level_pct(path):
    """The guard's own level for the disk of ``path``: the worse of bytes and inodes."""
    from watchdog.disk_guard import mount_stats
    return max((m["worst_pct"] for m in mount_stats(mounts=(path,))), default=0)


def _unused(cargo, before):
    """``(kind, folder)`` of what Cargo last used before ``before``. Only what lies in this very
    folder: behind a link another account may build under its own locks."""
    out, root = [], os.path.realpath(cargo)
    db = sqlite3.connect("file:%s?mode=ro" % quote(os.path.join(cargo, ".global-cache")), uri=True, timeout=5)
    try:
        for kind, sub, query in _KINDS:
            last, there = {}, []
            for parent, name, used in db.execute(query):
                path = os.path.join(root, kind, sub, parent, name)
                if os.path.dirname(name) or name in ("", ".", "..") or os.path.realpath(path) != path:
                    continue
                if os.path.isdir(path):
                    there.append((parent, used, path))
                    last[parent] = max(used, last.get(parent, used))
            out += [(kind, path) for parent, used, path in there
                    if used < before and (kind == "registry" or used < last[parent])]
    finally:
        db.close()
    return out


def _set_aside(cargo, before, snapshot, busy):
    """Rename the unused folders into their ``ASIDE`` under Cargo's locks; nothing while a Cargo works."""
    held = []
    try:
        for name in _LOCKS:
            held.append(open(os.path.join(cargo, name), "a"))        # noqa: SIM115 — closed below
            fcntl.flock(held[-1], fcntl.LOCK_EX | fcntl.LOCK_NB)
        for kind, path in [] if busy() else _unused(cargo, before):      # asked again: a build may have used one
            if cs._used(snapshot, path):
                continue
            aside = os.path.join(cargo, kind, ASIDE)
            os.makedirs(aside, exist_ok=True)
            try:
                os.rename(path, os.path.join(aside, "-".join(path.split(os.sep)[-2:])))
            except OSError as e:
                _warn("cannot move", path, e)
    except BlockingIOError:            # airuleset:script-ok a build or a download runs: the next pass
        pass
    finally:
        for f in held:
            f.close()


def _delete_aside(cargo):
    """What was set aside, by this run or an earlier one. Returns ``(folders, bytes)``."""
    count = freed = 0
    end = time.monotonic() + DELETE_S
    for kind, _sub, _query in _KINDS:
        aside = os.path.join(cargo, kind, ASIDE)
        if not os.path.isdir(aside):
            continue
        for name in os.listdir(aside):
            if time.monotonic() > end:
                return count, freed
            try:
                freed += cs._remove(os.path.join(aside, name))
                count += 1
            except OSError as e:
                _warn("cannot delete", os.path.join(aside, name), e)
        if not os.listdir(aside):
            os.rmdir(aside)
    return count, freed


def clean(home, now, note, busy):
    """On a disk from the guard's drain level on; what is set aside goes at any level. Returns the bytes freed."""
    from watchdog.disk_guard import DRAIN_PCT
    cargo = os.path.join(home, ".cargo")
    before = int(now) - KEEP_DAYS * 86400
    count = freed = 0
    try:
        if (os.path.isfile(os.path.join(cargo, ".global-cache")) and _level_pct(cargo) >= DRAIN_PCT
                and _unused(cargo, before)):
            snapshot = cs._snapshot()
            if snapshot:
                _set_aside(cargo, before, snapshot, busy)
            else:
                _warn("nothing taken, no word on what is in use in", "/proc", None)
    except (sqlite3.Error, OSError) as e:
        _warn("no word from Cargo's record of the last use in", cargo, e)
    try:
        count, freed = _delete_aside(cargo)
    except OSError as e:
        _warn("cannot clean", cargo, e)
    if count:
        note("CARGO-CACHE", cargo, freed, "%d not used for %d days; Cargo unpacks them again when it needs them"
             % (count, KEEP_DAYS))
    return freed
