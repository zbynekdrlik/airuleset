"""Install takes away the user units of parts that are gone from this repository (ref issue 1476).

`venue-bypass-sync` copied the public addresses of the two churches into Cloudflare every three
minutes, so that nobody there met a login; the rig's own network answers the names now. Once no
machine has a unit any more, its name can go from the list.
"""
import os
from pathlib import Path

UNITS = ("venue-bypass-sync.timer", "venue-bypass-sync.service")


def remove_units(home=None, systemctl=None):
    """The line install prints, "" where there is nothing to remove."""
    if systemctl is None:
        if os.environ.get("PYTEST_CURRENT_TEST"):
            return ""       # the account that runs the tests has real units
        from cli_filedrop_watchdog import _run_systemctl as systemctl
    folder = Path(home or Path.home()) / ".config/systemd/user"
    there = [u for u in UNITS if (folder / u).exists()]
    if not there:
        return ""
    rc, _out, err = systemctl(["disable", "--now", *there])
    if rc != 0:         # without its unit it would run on with nothing to stop it by
        return "retired units: NOT removed, %s did not stop (%s)" % (", ".join(there), err.strip() or "rc %d" % rc)
    for unit in there:
        (folder / unit).unlink()
    systemctl(["daemon-reload"])
    systemctl(["reset-failed", *there])     # its last run may have failed; that entry outlives the file
    return "retired units: stopped and removed %s" % ", ".join(there)
