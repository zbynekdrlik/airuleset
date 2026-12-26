"""Install takes away the model gateway it once set up (ref issue 1585).

A LiteLLM proxy ran on the controller for a second Claude window with another
model. That trial is gone from this repository, its service is not gone from the
machine: this stops it and deletes what install and the command wrote. The keys
in ~/.secrets and the record of what the proxy cost stay. Once no machine has
the unit, this file, its call in cmd_install and its test can go.
"""
import os
import shutil
from pathlib import Path

UNIT = "model-gateway.service"
LEFT = (".config/airuleset/model-gateway.yaml", ".config/airuleset/model-gateway.env",
        ".config/airuleset/model_gateway_spend_logger.py",
        ".claude/airuleset-model-gateway.json", ".claude/airuleset-model-backends.json",
        ".local/share/airuleset/model-gateway-venv")


def remove_gateway(home=None, systemctl=None):
    """The line install prints, "" where there is nothing to remove."""
    if systemctl is None:
        from cli_filedrop_watchdog import _run_systemctl as systemctl
    home = Path(home or Path.home())
    unit = home / ".config/systemd/user" / UNIT
    cache = home / ".config/airuleset/__pycache__"
    # the unit last: while it is there, a run that failed half way is repeated in full
    there = [p for p in (*(home / name for name in LEFT), *cache.glob("model_gateway_spend_logger.*.pyc"), unit) if os.path.lexists(p)]
    if not there:
        return ""
    if unit in there:
        rc, _out, err = systemctl(["disable", "--now", UNIT])
        if rc != 0:         # without its unit it would run on with nothing to stop it by
            return "model gateway: NOT removed, %s did not stop (%s)" % (UNIT, err.strip() or "rc %d" % rc)
    for path in there:
        if path.is_dir() and not path.is_symlink():
            shutil.rmtree(path)
        else:
            path.unlink()
    if cache.is_dir() and not any(cache.iterdir()):
        cache.rmdir()
    if unit in there:
        systemctl(["daemon-reload"])
    return "model gateway: %sremoved %d leftovers" % ("stopped, " if unit in there else "", len(there))
