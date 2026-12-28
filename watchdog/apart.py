"""#1611 -- the two jobs whose length depends on what lies on the disk run beside the sweep.

A sweep has two minutes, then systemd kills it and every job after the running one is lost; the
goal of `/autopilot` (#1610) waits for the running sweep to end. The cleaning of a full disk and
the hourly count of the tokens read many thousands of files and took longer than that on dev1.
So the sweep only decides that they are due and starts each as a transient unit (`user_unit`):
its fixed name lets one run at a time, and its lines stay with the sweep's
(`journalctl --user -t api-watchdog`). Where no unit can be started, the sweep does the work itself.

The bodies are given to `python -c`, not `-m`: the package imports this module first.
"""
import sys
import time
from pathlib import Path

from watchdog import user_unit
from watchdog.disk_guard_escalation import running_under_pytest

MAX_S = 900
CLEAN_S = 300               # after it the cleaning starts no further step; in the sweep it is 45 s
CODE = "import sys; from watchdog import apart; apart.main(sys.argv[1:])"


def _start(unit, *argv):
    """`(True, how)` when the unit runs, or may run: then the sweep must not do the same work."""
    if running_under_pytest():              # a test never cleans or counts a real home
        return False, "not under test"
    ok, why = user_unit.launch(
        unit, str(Path(__file__).resolve().parent.parent), [sys.executable, "-c", CODE, *argv], MAX_S,
        env_prefixes=("GH_", "AIRULESET_"), properties=("Nice=10", "SyslogIdentifier=api-watchdog"))
    return ok or why == user_unit.TIMEOUT_WHY, why


def start_disk_guard():
    return _start("airuleset-disk-guard", "disk-guard")


def start_burn(now, snapshot_path, transcripts_root):
    return _start("airuleset-burn-snapshot", "burn", str(now), str(snapshot_path), str(transcripts_root))


def main(argv):
    """The body of a unit."""
    from watchdog import burn_jobs, disk_guard
    if argv[0] == "burn":
        lines = burn_jobs.burn_snapshot_job(float(argv[1]), {}, snapshot_path=argv[2], transcripts_root=argv[3])
    else:
        disk_guard._dgt.DISK_GUARD_BUDGET_S = CLEAN_S
        lines = disk_guard.run_disk_guard(time.time())
    print("\n".join(lines), flush=True)
