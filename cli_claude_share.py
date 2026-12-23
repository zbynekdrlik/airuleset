"""Installs `claude_share_root.py`, the one download of Claude Code per box (#1534).

The program, its service and its timer go out with the root step of a push
(`cli_disk_guard_root`) to every box of `DISK_GUARD_ROOT_HOSTS`. What it does and why it is
careful stands in the program itself.
"""
from pathlib import Path

from cli_disk_guard_common import render_oneshot_service, render_timer

SCRIPT_PATH = "/usr/local/lib/airuleset/claude-share.py"
SERVICE_PATH = "/etc/systemd/system/airuleset-claude-share.service"
TIMER_PATH = "/etc/systemd/system/airuleset-claude-share.timer"
TIMER_UNIT = "airuleset-claude-share.timer"
_HEADER = ("Managed by airuleset (#1534): one download of Claude Code per box.",)


def guard_files(paused=()):
    """(path, content, mode) for the root step's installer; ``paused``: accounts the job leaves alone."""
    service = render_oneshot_service(
        _HEADER, "airuleset: one download of Claude Code for all accounts (#1534)",
        " ".join((SCRIPT_PATH,) + tuple(sorted(paused))),
        extra=("Nice=19", "IOSchedulingClass=idle", "TimeoutStartSec=30min", "NoNewPrivileges=yes", "PrivateTmp=yes",
               "ProtectSystem=strict", "ReadWritePaths=/home", "RuntimeDirectory=airuleset", "RuntimeDirectoryPreserve=yes"),
        interpreter="/usr/bin/python3 -I", after="network-online.target")
    timer = render_timer(_HEADER, "airuleset: look for a new Claude Code every 5 minutes (#1534)",
                         ("OnBootSec=20s", "OnUnitActiveSec=5min"), "airuleset-claude-share.service")
    program = Path(__file__).with_name("claude_share_root.py").read_text(encoding="utf-8")
    return [(SCRIPT_PATH, program, "0755"), (SERVICE_PATH, service, "0644"), (TIMER_PATH, timer, "0644")]


def build_enable_step():
    return ("systemctl enable --now %s "
            '|| echo "  ⚠ disk-guard-root: claude-share timer enable failed (non-fatal)"' % TIMER_UNIT)


def build_readback():
    """A failed last run is only said: the accounts then update themselves as before."""
    return ("if ! systemctl is-enabled %s >/dev/null 2>&1; then\n"
            '    echo "  ⚠ DISK-GUARD-ROOT VERIFY FAIL: claude-share timer not enabled" >&2; fail=1\n'
            "fi\n"
            "if systemctl is-failed -q airuleset-claude-share.service; then\n"
            '    echo "  ⚠ claude-share: the last run failed: $(cat /run/airuleset/claude-share.json 2>/dev/null)" >&2\n'
            "fi" % TIMER_UNIT)
