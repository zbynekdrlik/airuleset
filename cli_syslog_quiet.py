"""The #925-C rsyslog quiet rule on the many-account workstations (#1497) — a pure leaf.

Every project account (#1184) runs its own api-watchdog every 60 s, so dev1
with 30+ accounts is the same load #925-C measured on the shared-stream box.
The quiet rule (``cli_resource_guards.render_rsyslog_quiet``) was installed
only there, and at 95 % disk dev1's /var/log/syslog grew ~11 MB/min of drain
rows (11.4 GB in one rotation week). The journal keeps every line; the rule
only stops rsyslog from copying them to /var/log/syslog.

rsyslog reads /etc/rsyslog.d only at (re)start, so the step restarts it while
the running daemon is older than the rule file: a restart that failed on an
earlier push heals on the next one (the #1355 deployed != effective lesson).
``rsyslogd -N1`` validates the whole config first; a refused config is never
restarted and fails the leg.

Installed by ``cli_disk_guard_root`` on every host that sets ``syslog_quiet``.
``systemctl show --timestamp=unix`` needs systemd >= 251 (dev1/dev2 run 255);
an older box reads an empty start time, so the leg restarts and reports
VERIFY FAIL on every push, loudly, never silently.
"""
import shlex

import cli_resource_guards as rg

PATH = rg.RSYSLOG_QUIET_PATH
RULE = rg.render_rsyslog_quiet().strip().splitlines()[-1]

# `systemctl show --timestamp=unix` prints `@<epoch>`; empty when never started.
_STARTED = ("$(systemctl show -p ActiveEnterTimestamp --timestamp=unix --value "
            "rsyslog.service 2>/dev/null | tr -d '@ ')")


def guard_files():
    return [(PATH, rg.render_rsyslog_quiet(), "0644")]


def build_step():
    q = shlex.quote(PATH)
    return (
        'SQ_FAIL=""\n'
        'sq_start=%s\n'
        'sq_mtime=$(stat -c %%Y %s 2>/dev/null || echo 0)\n'
        'if [ -n "$sq_start" ] && [ -z "${sq_start//[0-9]/}" ] '
        '&& [ "$sq_start" -ge "$sq_mtime" ]; then\n'
        '    echo "  disk-guard-root: rsyslog already runs the quiet rule"\n'
        'elif ! sq_out=$(rsyslogd -N1 2>&1); then\n'
        '    echo "  ⚠ DISK-GUARD-ROOT: rsyslogd -N1 refused the config, rsyslog not '
        'restarted: $(printf %%s "$sq_out" | tail -n 3)" >&2; SQ_FAIL=1\n'
        'elif ! systemctl restart rsyslog.service; then\n'
        '    echo "  ⚠ DISK-GUARD-ROOT: rsyslog restart failed" >&2; SQ_FAIL=1\n'
        'else\n'
        '    echo "  disk-guard-root: rsyslog restarted for the quiet rule"\n'
        'fi' % (_STARTED, q))


def build_readback():
    q = shlex.quote(PATH)
    return (
        'if ! grep -qxF %s %s 2>/dev/null; then\n'
        '    echo "  ⚠ DISK-GUARD-ROOT VERIFY FAIL: rsyslog quiet rule not written" >&2; fail=1\n'
        'fi\n'
        'sq_start=%s\n'
        'if [ -n "$SQ_FAIL" ] || [ -z "$sq_start" ] || [ -n "${sq_start//[0-9]/}" ] '
        '|| [ "$sq_start" -lt "$(stat -c %%Y %s 2>/dev/null || echo 0)" ]; then\n'
        '    echo "  ⚠ DISK-GUARD-ROOT VERIFY FAIL: rsyslog quiet rule not live '
        '(daemon older than the rule)" >&2; fail=1\n'
        'fi' % (shlex.quote(RULE), q, _STARTED, q))
