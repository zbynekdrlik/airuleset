"""#1611: the unpacked library sources no Cargo of the account uses any more.

Every account keeps its own: one folder per crate version (``registry/src``) and one checkout per
version of a git dependency (``git/checkouts``); a new version of one of our stacks is a new checkout
in every project (dev1, 30.12.2026: 46 GB, 30 versions of dstack in one account). Cargo takes them
only after a month without use, and the stable channel has no setting for it.

- **What is unused** says Cargo's own record of the last use (``.global-cache``). The files' dates say
  nothing: a search and the backup read them.
- **Nothing is lost**: the packed ``.crate`` files and the git databases stay, and Cargo unpacks from
  them again without the network.
- **Never under a build**: a running build holds ``.package-cache-mutate`` shared all the time
  (Cargo's ``src/util/cache_lock.rs``). Both locks are only tried, never waited for, and held for the
  renames alone; the deletion comes after. A killed run so leaves no half crate that Cargo would take
  for a whole one, only a folder of its own that the next run removes. Between resolving and building
  a Cargo holds neither for a moment, so with both held any Cargo of the account ends the pass.

Runs with the build folder pass (``disk_guard_target_cap.run_detached``). Stdlib only.
"""
import fcntl
import os
import shutil
import sqlite3
from urllib.parse import quote

from watchdog import disk_guard_cargo_sweep as cs
from watchdog.disk_guard_cargo_sweep import used_pct

KEEP_DAYS = 3
ASIDE = ".airuleset-unused"
_LOCKS = (".package-cache-mutate", ".package-cache")        # Cargo's order
_KINDS = (("registry/src", "registry_src", "registry_index", "registry_id"),
          ("git/checkouts", "git_checkout", "git_db", "git_id"))


def _unused(cargo, record, before):
    """The folders Cargo last used before ``before``; a link or a name with a path in it is no folder of Cargo's."""
    db = sqlite3.connect("file:%s?mode=ro" % quote(record), uri=True, timeout=5)
    try:
        found = [(base, parent, name) for base, table, parents, key in _KINDS
                 for parent, name in db.execute(
                     "SELECT p.name, t.name FROM %s t JOIN %s p ON p.id = t.%s WHERE t.timestamp < ?"
                     % (table, parents, key), (before,))]
    finally:
        db.close()
    paths = [os.path.join(cargo, *row) for row in found
             if all(n not in ("", ".", "..") and "/" not in n for n in row[1:])]
    return [p for p in paths if os.path.isdir(p) and not os.path.islink(p)]


def _set_aside(cargo, record, before, snapshot, busy):
    """Rename the unused folders into ``ASIDE`` under Cargo's locks; [] while a Cargo works."""
    held, moved = [], []
    try:
        for name in _LOCKS:
            held.append(open(os.path.join(cargo, name), "a"))        # noqa: SIM115 — closed below
            fcntl.flock(held[-1], fcntl.LOCK_EX | fcntl.LOCK_NB)
        for path in [] if busy() else _unused(cargo, record, before):       # asked again: a build may have used it
            if not cs._used(snapshot, path):
                to = os.path.join(cargo, ASIDE, str(len(moved)))
                os.makedirs(os.path.dirname(to), exist_ok=True)
                os.rename(path, to)
                moved.append(to)
    except BlockingIOError:            # airuleset:script-ok a build or a download runs: the next pass
        pass
    finally:
        for f in held:
            f.close()
    return moved


def clean(home, now, note, busy):
    """On a disk from the guard's drain level on. Returns the bytes freed."""
    from watchdog.disk_guard import DRAIN_PCT
    cargo = os.path.join(home, ".cargo")
    record, aside = os.path.join(cargo, ".global-cache"), os.path.join(cargo, ASIDE)
    if not os.path.isfile(record) or used_pct(cargo) < DRAIN_PCT:
        return 0
    freed, before = 0, int(now) - KEEP_DAYS * 86400
    try:
        if os.path.isdir(aside):
            shutil.rmtree(aside)
        snapshot = cs._snapshot() if _unused(cargo, record, before) else None
        moved = _set_aside(cargo, record, before, snapshot, busy) if snapshot else []
        for path in moved:
            freed += cs._remove(path)
        if moved:
            os.rmdir(aside)
            note("CARGO-CACHE", cargo, freed, "%d not used for %d days; Cargo unpacks them again when it needs them"
                 % (len(moved), KEEP_DAYS))
    except sqlite3.Error as e:
        note("CAP-SKIP", record, 0, "Cargo's record of its sources reads differently: %s" % e)
    except OSError as e:
        cs._warn("cannot clean", cargo, e)
    return freed
