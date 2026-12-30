"""#1611: the unpacked library sources no Cargo of the account uses any more.

Every account keeps its own: one folder per crate version (``registry/src``) and one checkout per
version of a git dependency (``git/checkouts``); a new version of one of our stacks is a new checkout
in every project (dev1, 30.12.2026: 35 GB, 30 versions of dstack in one account). Cargo takes them
only after a month without use, and the stable channel has no setting for it.

- **What is unused** says Cargo's own record of the last use (``.global-cache``). The files' dates say
  nothing: a search and the backup read them. The checkout used last of each repository stays however
  old it is: tests without Cargo read it by its path (mediabox).
- **Nothing is lost**: the packed ``.crate`` files and the git databases stay, and Cargo unpacks from
  them again without the network (a submodule's data only since Cargo 0.95).
- **Never under a build**: a running build holds ``.package-cache-mutate`` shared all the time
  (Cargo's ``src/util/cache_lock.rs``). Both locks are only tried, never waited for, and held for the
  renames alone; the deletion comes after. A killed run so leaves no half crate that Cargo would take
  for a whole one, only a folder of its own that the next run removes. Between resolving and building
  a Cargo holds neither for a moment, so with both held any Cargo of the account ends the pass.
- A folder that cannot be moved or deleted (root built there once) is said and passed over.

Runs with the build folder pass (``disk_guard_target_cap.run_detached``). Stdlib only.
"""
import fcntl
import os
import sqlite3
import sys
import tempfile
from urllib.parse import quote

from watchdog import disk_guard_cargo_sweep as cs
from watchdog.disk_guard_cargo_sweep import used_pct

KEEP_DAYS = 3
ASIDE = ".airuleset-unused"            # in `registry` and in `git`: Cargo and the backup pass both over
_LOCKS = (".package-cache-mutate", ".package-cache")        # Cargo's order
_CRATES = "SELECT p.name, t.name FROM registry_src t JOIN registry_index p ON p.id = t.registry_id WHERE t.timestamp < ?"
_CHECKOUTS = ("SELECT p.name, t.name FROM git_checkout t JOIN git_db p ON p.id = t.git_id WHERE t.timestamp < ?"
              " AND t.timestamp < (SELECT max(timestamp) FROM git_checkout WHERE git_id = t.git_id)")
_KINDS = (("registry", "src", _CRATES), ("git", "checkouts", _CHECKOUTS))


def _warn(what, path, err):
    sys.stderr.write("disk-guard cargo-cache: %s %s: %r\n" % (what, path, err))


def _unused(cargo, before):
    """``(kind, folder)`` of what Cargo last used before ``before``; nothing behind a link, and no
    name with a path in it."""
    out = []
    db = sqlite3.connect("file:%s?mode=ro" % quote(os.path.join(cargo, ".global-cache")), uri=True, timeout=5)
    try:
        for kind, sub, query in _KINDS:
            rows = db.execute(query, (before,)).fetchall()
            if os.path.islink(os.path.join(cargo, kind)) or os.path.islink(os.path.join(cargo, kind, sub)):
                continue               # another account may build from there under its own locks
            for row in rows:
                path = os.path.join(cargo, kind, sub, *row)
                if (all(n not in ("", ".", "..") and "/" not in n for n in row)
                        and os.path.isdir(path) and not os.path.islink(path)):
                    out.append((kind, path))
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
            to = tempfile.mkdtemp(dir=aside)
            try:
                os.rename(path, to)    # onto an empty folder: one step
            except OSError as e:
                os.rmdir(to)
                _warn("cannot move", path, e)
    except BlockingIOError:            # airuleset:script-ok a build or a download runs: the next pass
        pass
    finally:
        for f in held:
            f.close()


def _delete_aside(cargo):
    """What was set aside, by this run or by one that was killed. Returns ``(folders, bytes)``."""
    count = freed = 0
    for kind, _sub, _query in _KINDS:
        aside = os.path.join(cargo, kind, ASIDE)
        if not os.path.isdir(aside):
            continue
        for name in os.listdir(aside):
            try:
                freed += cs._remove(os.path.join(aside, name))
                count += 1
            except OSError as e:
                _warn("cannot delete", os.path.join(aside, name), e)
        if not os.listdir(aside):
            os.rmdir(aside)
    return count, freed


def clean(home, now, note, busy):
    """On a disk from the guard's drain level on; a leftover goes at any level. Returns the bytes freed."""
    from watchdog.disk_guard import DRAIN_PCT
    cargo = os.path.join(home, ".cargo")
    if not os.path.isfile(os.path.join(cargo, ".global-cache")):
        return 0
    try:
        before = int(now) - KEEP_DAYS * 86400
        if used_pct(cargo) >= DRAIN_PCT and _unused(cargo, before):
            snapshot = cs._snapshot()
            if snapshot:
                _set_aside(cargo, before, snapshot, busy)
    except sqlite3.Error as e:
        note("CAP-SKIP", cargo, 0, "Cargo's record of the last use cannot be read: %s" % e)
    except OSError as e:
        _warn("cannot clean", cargo, e)
    try:
        count, freed = _delete_aside(cargo)
    except OSError as e:
        _warn("cannot clean", cargo, e)
        return 0
    if count:
        note("CARGO-CACHE", cargo, freed, "%d not used for %d days; Cargo unpacks them again when it needs them"
             % (count, KEEP_DAYS))
    return freed
