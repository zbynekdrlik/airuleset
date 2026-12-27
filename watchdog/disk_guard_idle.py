"""#1596: a drain that found nothing is repeated once an hour, not every few minutes.

Over 80 % each account searches its home and /tmp for something to delete, every 2 to 10
minutes. On dev1 38 accounts did that 1,259 times in three hours for next to nothing, which
took one of its 16 threads. After ``IDLE_DRAINS`` complete drains in a row that freed less
than ``LOW_YIELD_THRESHOLD``, the next one waits ``IDLE_INTERVAL_S``, unless the disk is
fuller than at the last one or than it has been since. From ``DISK_CRITICAL_PCT`` on, ``run_disk_guard`` drains on every
poll whatever this says."""
import json

IDLE_DRAINS = 3
IDLE_INTERVAL_S = 3600
FELL_PCT = 2          # a smaller fall is flicker between two percents, not room that fills again
NAME = "idle-drains.json"


def _read(home):
    """``(complete drains in a row for nothing, the disk's % at the last one)``."""
    from watchdog import disk_guard as dg
    try:
        d = json.loads((dg._guard_dir(home) / NAME).read_text(encoding="utf-8"))
        return int(d["idle"]), float(d["pct"])
    except (OSError, ValueError, KeyError, TypeError, OverflowError):
        return 0, 0.0


def _write(home, idle, pct):
    from watchdog import disk_guard as dg
    dg._dgt.put_text(dg._guard_dir(home) / NAME, json.dumps({"idle": idle, "pct": pct}))


def interval(home, worst_pct, interval_s, dry_run=False):
    """The least seconds between two drains; ``interval_s`` None is the caller's default."""
    idle, pct = _read(home)
    if idle < IDLE_DRAINS or worst_pct > pct:
        return interval_s
    if worst_pct <= pct - FELL_PCT and not dry_run:
        _write(home, idle, worst_pct)
    return IDLE_INTERVAL_S


def note(home, freed, worst_pct, complete):
    """After a real drain. One the poll's budget cut short goes on with the next poll."""
    from watchdog import disk_guard as dg
    idle, _pct = _read(home)
    if freed >= dg.LOW_YIELD_THRESHOLD:
        idle = 0
    else:
        idle = idle + 1 if complete else min(idle, IDLE_DRAINS - 1)
    _write(home, idle, worst_pct)
