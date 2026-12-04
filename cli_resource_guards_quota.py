"""#950 / #1140 — per-user ext4 disk quota for shared-stream boxes: the
quota slice of the #775 shared-stream guardrails, split out of
``cli_resource_guards`` (it had grown past the ~1000-line budget). Pure
renderers + constants; ``cli_resource_guards`` re-exports every name, installs
the files through its ``guard_files()`` + atomic ``_install``, and embeds
``_render_quota_apply_block()`` in its root apply script.

* #950: ext4 usrquota via legacy journaled quota (vfsv1), the boot unit and the
  usage-aware per-user limits (``_render_quota_limits_block`` — the ONE copy of
  the ceiling math).
* #1140: a vfsv1 file does not track writes made while quota is off, so usage
  drifted upward (montalu1 charged 25.6 GB for 17 GB real, EDQUOT 24.9.2026).
  The boot unit and a daily root refresh re-count with ``quotacheck -u -m /``
  (NEVER the create flag — it recreates the file WITHOUT limits) and the refresh
  re-applies the SAME limits block, so ceilings follow usage between pushes.
* #1140 D: 20 % headroom recomputed once a day was not enough (3+ GB of
  work-product snapshots in one day → EDQUOT again). A cheap HOURLY root
  oneshot re-runs ONLY the limits block (no quotaoff / quotacheck / quotaon)
  under the same lock, and the hard limit is capped at ``used + 50 %`` of the
  filesystem's free space so one account is never granted the whole disk.
* #1315: that cap was per user, so N accounts were promised N x half the free
  space (subdev at 95 %, no account at its quota). The 50 % is now split in
  EQUAL shares over the shared-stream homes: all ceilings together fit the disk.
* #1387: after its limits block the hourly ceiling unit releases the quota lock
  and runs the fleetbackup ACL refresh, which takes its own lock
  (``cli_resource_guards_fleetbackup``). The quota lock file is root-only.
"""
from cli_resource_guards_fleetbackup import (
    FLEETBACKUP_REFRESH_BUDGET_S, render_fleetbackup_hourly_call,
)

# #950: per-user disk quota on shared-stream boxes.  ext4 usrquota via legacy
# journaled quota (NOT `tune2fs -O quota` which is REFUSED on a mounted root
# by e2fsprogs 1.47 — evidenced by the Fable design consult).  Soft = warning
# threshold; hard = ENOSPC wall; grace = time before soft becomes hard.
QUOTA_SOFT_KIB = 8 * 1024 * 1024   # 8G in KiB
QUOTA_HARD_KIB = 10 * 1024 * 1024  # 10G in KiB
QUOTA_GRACE_S = 86400               # 24 hours
# The systemd oneshot unit that re-enables quota at boot (persistence without
# editing the root fstab line — a mangled fstab = unbootable remote VPS).
QUOTA_UNIT_PATH = "/etc/systemd/system/airuleset-quota.service"
# #1140: daily root refresh of the quota accounting + usage-aware ceilings.
# vfsv1 journaled quota does NOT track writes made while quota is off, so usage
# drifts upward (montalu1 was charged 25.6 GB for 17 GB real, 24.9.2026). The
# refresh re-counts with `quotacheck -u -m /` — NEVER `-c` (that recreates the
# file WITHOUT limits) — and re-applies the ONE _render_quota_limits_block().
QUOTA_REFRESH_SCRIPT_PATH = "/usr/local/lib/airuleset/quota-refresh.sh"
QUOTA_REFRESH_SERVICE_PATH = "/etc/systemd/system/airuleset-quota-refresh.service"
QUOTA_REFRESH_TIMER_PATH = "/etc/systemd/system/airuleset-quota-refresh.timer"
QUOTACHECK_BOOT_TIMEOUT_S = 300    # boot unit is Before=ssh.service — bounded
QUOTACHECK_REFRESH_TIMEOUT_S = 1800
# ONE quota writer at a time (#1140 review): the daily refresh and the push
# apply both take this lock, so a push can never `quotaon` under a running
# recount (quotacheck must never rewrite a file the kernel is using). The boot
# unit needs none: it runs Before=ssh (no push yet) and the refresh service is
# ordered After= it. The apply waits less than the push's 180 s ssh timeout.
QUOTA_LOCK_PATH = "/run/airuleset-quota.lock"
QUOTA_LOCK_WAIT_S = 600
QUOTA_APPLY_LOCK_WAIT_S = 120
# #1140 D: HOURLY ceiling re-apply (limits block only, no recount) — the
# daily refresh keeps accounting true, this keeps ceilings following usage.
QUOTA_CEILING_SCRIPT_PATH = "/usr/local/lib/airuleset/quota-ceiling.sh"
QUOTA_CEILING_SERVICE_PATH = "/etc/systemd/system/airuleset-quota-ceiling.service"
QUOTA_CEILING_TIMER_PATH = "/etc/systemd/system/airuleset-quota-ceiling.timer"
# #1140 D: hard <= used + this share of the filesystem's available space, so a
# fast-growing account can never be granted the whole disk (the box-level
# disk guard stays the backstop). #1315: the share is split equally over the
# shared-stream homes, so it bounds the SUM of all accounts' headroom.
QUOTA_FS_AVAIL_BOUND_PCT = 50
# subdev 17.11.2026: 15 homes on 51G free left ~1.7G each and david3 hit its
# quota at 65 % disk. Every account keeps at least min(5 GiB, 10 % of free).
QUOTA_FS_MIN_ROOM_PCT = 10
QUOTA_FS_MIN_ROOM_KIB = 5 * 1024 * 1024


def render_quota_unit():
    """#950: a oneshot systemd unit that re-enables ext4 usrquota at boot.

    Persistence without editing the root fstab line (a mangled fstab =
    unbootable remote VPS, per Fable design consult).  The unit remounts /
    with journaled quota options and turns quota on — a failed unit leaves a
    bootable box with quota off, and the verify job reports it LOUD.
    ExecStartPre loads quota_v2 (fix-forward D1: virtual kernels ship it
    in linux-modules-extra, not the base image).

    #1140: re-counts usage with ``quotacheck -u -m /`` AFTER the remount (the
    journaled mount options are how quotacheck finds the file + format) and
    BEFORE ``quotaon`` — a vfsv1 file does not track writes made while quota
    was off, so without it usage only drifts up. ``-`` prefix: a failed or
    timed-out quotacheck NEVER blocks quotaon. NEVER ``-c`` (recreates the file
    WITHOUT limits). Bounded: the unit runs before ssh on a remote VPS."""
    return (
        "# Managed by airuleset (#950, #1140) — ext4 usrquota at boot.\n"
        "# A failed unit = bootable box with quota off (verify job reports).\n"
        "[Unit]\n"
        "Description=airuleset ext4 usrquota enablement\n"
        "After=local-fs.target\n"
        "Before=ssh.service\n"
        "ConditionPathExists=/aquota.user\n"
        "\n"
        "[Service]\n"
        "Type=oneshot\n"
        "RemainAfterExit=yes\n"
        "ExecStartPre=-/sbin/modprobe quota_v2\n"
        "ExecStartPre=/bin/mount -o remount,usrjquota=aquota.user,jqfmt=vfsv1 /\n"
        "ExecStartPre=-/usr/bin/timeout %d /sbin/quotacheck -u -m /\n"
        "ExecStart=/sbin/quotaon -u /\n"
        "\n"
        "[Install]\n"
        "WantedBy=multi-user.target\n"
        % QUOTACHECK_BOOT_TIMEOUT_S
    )


def _render_quota_script_preamble(tag: str, holders: str, what: str) -> str:
    """#1140: the shared head of the root quota scripts (the daily refresh and
    the hourly ceilings): ``set -euo pipefail``; ``/aquota.user`` missing →
    exit 3; then ``QUOTA_LOCK_PATH`` on fd 9 — ONE quota writer at a time
    (the refresh, the ceilings and the push apply all take it); busy or
    unopenable → exit 4 touching nothing. #1387 review: the lock file is
    root-only (created under umask 077, chmod 0600 before the flock) — any
    local user could flock a world-readable one and stall every writer."""
    return (
        "set -euo pipefail\n"
        "if [ ! -f /aquota.user ]; then\n"
        "    echo \"  ⚠ %s: /aquota.user missing — quota not provisioned\" >&2\n"
        "    exit 3\n"
        "fi\n"
        "# one quota writer at a time — shared with the other quota writers;\n"
        "# root-only, so no other user can open (and flock) it\n"
        "_um=$(umask); umask 077\n"
        "if ! { exec 9>>%s; } 2>/dev/null || ! chmod 0600 %s 2>/dev/null \\\n"
        "        || ! flock -w %d 9; then\n"
        "    umask \"$_um\"\n"
        "    echo \"  ⚠ %s: quota lock %s busy/unopenable\" \\\n"
        "        \"(%s running?) — %s SKIPPED, quota untouched\" >&2\n"
        "    exit 4\n"
        "fi\n"
        "umask \"$_um\"\n"
        % (tag, QUOTA_LOCK_PATH, QUOTA_LOCK_PATH, QUOTA_LOCK_WAIT_S, tag, QUOTA_LOCK_PATH,
           holders, what)
    )


def render_quota_refresh_script() -> str:
    """#1140 A+B: the daily ROOT refresh (bash) — true accounting, then
    usage-aware ceilings from the ONE ``_render_quota_limits_block()``.

    Takes ``QUOTA_LOCK_PATH`` FIRST (shared with the push apply; busy →
    exit 4 touching nothing). Order: ``quotaoff -u /`` when the ``quotaon -pu`` probe says quota is on
    → ``quotacheck -u -m /`` (skipped only when that quotaoff FAILED —
    quotacheck on an ACTIVE file damages it) → ``quotaon -u /``
    UNCONDITIONALLY → the limits block. An EXIT trap armed BEFORE quotaoff
    re-runs ``quotaon`` on ANY exit (error, SIGTERM, systemd timeout), so quota
    is never left off; ``quotaon`` on an already-on fs is a harmless EBUSY.
    NEVER ``-c``. Exits non-zero (LOUD in ``systemctl status``) when quotaoff,
    quotacheck, quotaon or the limits read-back failed — AFTER still running
    quotaon + the limits. Pure renderer."""
    return (
        "#!/bin/bash\n"
        "# Managed by airuleset (#1140) — daily quota accounting refresh +\n"
        "# usage-aware ceilings. NEVER re-create the quota file (drops every limit).\n"
        + _render_quota_script_preamble("quota-refresh", "a push apply", "refresh")
        + "rc=0\n"
        "# quota is NEVER left off: re-enable on ANY exit (a no-op EBUSY if on)\n"
        "trap 'quotaon -u / >/dev/null 2>&1 || true' EXIT\n"
        "trap 'exit 143' TERM INT HUP\n"
        "# quotaoff FAILS on an already-off fs (a failed boot unit) — exactly\n"
        "# when the recount is needed most; quotacheck is safe on an off file.\n"
        "qoff_rc=0; qoff_err=\"\"\n"
        "case \"$(quotaon -pu / 2>&1 || true)\" in\n"
        "    *\"is on\"*|*\"are on\"*) qoff_err=$(quotaoff -u / 2>&1) || qoff_rc=$? ;;\n"
        "esac\n"
        "if [ \"$qoff_rc\" -eq 0 ]; then\n"
        "    qc_err=$(nice -n19 ionice -c2 -n7 timeout %d quotacheck -u -m / 2>&1) \\\n"
        "        && qc_rc=0 || qc_rc=$?\n"
        "    if [ \"$qc_rc\" -ne 0 ]; then\n"
        "        echo \"  ⚠ quota-refresh: quotacheck failed rc=$qc_rc — stderr: $qc_err\" >&2\n"
        "        rc=1\n"
        "    else\n"
        "        echo \"  quota-refresh: quotacheck re-counted usage on /\"\n"
        "    fi\n"
        "else\n"
        "    echo \"  ⚠ quota-refresh: quotaoff failed rc=$qoff_rc — quotacheck SKIPPED\" \\\n"
        "        \"(it would damage an active quota file) — stderr: $qoff_err\" >&2\n"
        "    rc=1\n"
        "fi\n"
        "qon_err=$(quotaon -u / 2>&1) || case \"$qon_err\" in\n"
        "    *busy*) ;;\n"
        "    *) echo \"  ⚠ quota-refresh: quotaon failed — stderr: $qon_err\" >&2; rc=1 ;;\n"
        "esac\n"
        "%s\n"
        "if [ \"$qfail\" -ne 0 ]; then rc=1; fi\n"
        "exit \"$rc\"\n"
        % (QUOTACHECK_REFRESH_TIMEOUT_S, _render_quota_limits_block())
    )


def render_quota_refresh_service() -> str:
    """#1140: the oneshot the daily timer triggers — runs the refresh script.
    ``TimeoutStartSec`` exceeds the script's own quotacheck bound so systemd
    never kills it mid-count. ``After=airuleset-quota.service``: a
    ``Persistent=true`` catch-up at boot waits for the boot unit's recount.
    ``ExecStopPost=-quotaon`` runs even after a SIGKILL/OOM kill the script's
    EXIT trap cannot see — quota is never left off (EBUSY when on: ignored).
    It takes the SAME lock (bounded under ``TimeoutStopSec``): after a
    busy-lock exit 4 the lock holder is mid-work and turns quota on itself."""
    return (
        "# Managed by airuleset (#1140) — quota accounting + ceiling refresh.\n"
        "[Unit]\n"
        "Description=airuleset quota accounting + usage-aware ceiling refresh (#1140)\n"
        "ConditionPathExists=/aquota.user\n"
        "After=airuleset-quota.service\n"
        "\n"
        "[Service]\n"
        "Type=oneshot\n"
        "UMask=0077\n"
        "TimeoutStartSec=%d\n"
        "ExecStart=/bin/bash %s\n"
        "ExecStopPost=-/usr/bin/flock -w 60 %s /sbin/quotaon -u /\n"
        % (QUOTACHECK_REFRESH_TIMEOUT_S + 600, QUOTA_REFRESH_SCRIPT_PATH,
           QUOTA_LOCK_PATH)
    )


def render_quota_refresh_timer() -> str:
    """#1140: daily; ``Persistent=true`` catches a run missed while the box
    was down."""
    return (
        "# Managed by airuleset (#1140) — daily quota refresh so accounting\n"
        "# stays true and ceilings follow usage between pushes.\n"
        "[Unit]\n"
        "Description=airuleset quota refresh timer (#1140)\n"
        "\n"
        "[Timer]\n"
        "OnCalendar=daily\n"
        "Persistent=true\n"
        "Unit=airuleset-quota-refresh.service\n"
        "\n"
        "[Install]\n"
        "WantedBy=timers.target\n"
    )


def render_quota_ceiling_script() -> str:
    """#1140 D: the HOURLY root ceiling re-apply (bash) — runs ONLY the ONE
    ``_render_quota_limits_block()``: no quotaoff, no quotacheck, no quotaon
    (the recount stays daily), so it is a sub-second setquota per account
    with no filesystem walk.

    Same shape as ``render_quota_refresh_script()``: ``set -euo pipefail``,
    ``/aquota.user`` missing → exit 3, then ``QUOTA_LOCK_PATH`` (shared with
    the daily refresh and the push apply; busy → exit 4 touching nothing).
    #1387: then it releases the quota lock and runs the fleetbackup ACL
    refresh (decided: one idempotent refresh, hourly and queued by every push;
    it takes its own lock). Exits 1 (LOUD in
    ``systemctl status``) when the limits block reported a failure (``qfail``)
    or the refresh failed. Pure renderer."""
    return (
        "#!/bin/bash\n"
        "# Managed by airuleset (#1140 D) — hourly usage-aware quota ceilings.\n"
        "# Limits ONLY: no recount, no quota off/on toggle (the daily refresh owns them).\n"
        + _render_quota_script_preamble(
            "quota-ceiling", "a refresh or push apply", "ceilings")
        + _render_quota_limits_block() + "\n"
        + render_fleetbackup_hourly_call()
        + "if [ \"$qfail\" -ne 0 ] || [ \"$fb_rc\" -ne 0 ]; then exit 1; fi\n"
        "exit 0\n"
    )


def render_quota_ceiling_service() -> str:
    """#1140 D: the oneshot the hourly timer triggers. ``After=`` the boot unit
    (a ``Persistent=true`` catch-up at boot waits for its recount) AND the
    daily refresh: ``hourly`` and ``daily`` both elapse at 00:00, and the
    ordering makes systemd queue this job behind the refresh instead of racing
    it for the lock. ``TimeoutStartSec`` exceeds the lock wait, plus the #1387
    fleetbackup refresh's budget (it walks the two trees of every account). No
    ``ExecStopPost=quotaon``: nothing here ever switches quota off."""
    return (
        "# Managed by airuleset (#1140 D) — hourly usage-aware quota ceilings.\n"
        "[Unit]\n"
        "Description=airuleset hourly usage-aware quota ceilings (#1140)\n"
        "ConditionPathExists=/aquota.user\n"
        "After=airuleset-quota.service\n"
        "After=airuleset-quota-refresh.service\n"
        "\n"
        "[Service]\n"
        "Type=oneshot\n"
        "UMask=0077\n"
        "TimeoutStartSec=%d\n"
        "ExecStart=/bin/bash %s\n"
        % (QUOTA_LOCK_WAIT_S + 300 + FLEETBACKUP_REFRESH_BUDGET_S, QUOTA_CEILING_SCRIPT_PATH)
    )


def render_quota_ceiling_timer() -> str:
    """#1140 D: hourly; ``Persistent=true`` catches a run missed while the box
    was down."""
    return (
        "# Managed by airuleset (#1140 D) — hourly quota ceilings so an account's\n"
        "# headroom follows its growth between the daily refreshes.\n"
        "[Unit]\n"
        "Description=airuleset hourly quota ceiling timer (#1140)\n"
        "\n"
        "[Timer]\n"
        "OnCalendar=hourly\n"
        "Persistent=true\n"
        "Unit=airuleset-quota-ceiling.service\n"
        "\n"
        "[Install]\n"
        "WantedBy=timers.target\n"
    )


def _render_quota_kmod_block() -> str:
    """#950 fix-forward D1+D4: ensure quota_v2 kernel module is loaded.

    On virtual kernels (linux-image-virtual) the module lives in
    linux-modules-extra, which is NOT installed by default.  When modprobe
    fails, install the package and retry.  Persist via modules-load.d.
    All stderr is captured and printed on failure (D4)."""
    return (
        '# --- #950: quota_v2 kernel module ---\n'
        'kmod_ok=0\n'
        'kmod_err=$(modprobe quota_v2 2>&1) && kmod_ok=1\n'
        'if [ "$kmod_ok" -eq 0 ]; then\n'
        '    echo "  quota: modprobe quota_v2 failed — installing linux-modules-extra"\n'
        '    apt_err=$(DEBIAN_FRONTEND=noninteractive apt-get install -y \\\n'
        '        -o DPkg::Lock::Timeout=60 \\\n'
        '        "linux-modules-extra-$(uname -r)" linux-image-extra-virtual 2>&1) \\\n'
        '        || echo "  ⚠ quota: apt-get install failed — stderr: $apt_err" >&2\n'
        '    kmod_err=$(modprobe quota_v2 2>&1) && kmod_ok=1\n'
        '    if [ "$kmod_ok" -eq 0 ]; then\n'
        '        echo "  ⚠ quota: modprobe quota_v2 still fails after install — stderr: $kmod_err" >&2\n'
        '        echo "  ⚠ quota: kernel module unavailable — skipping quota setup" >&2\n'
        '    fi\n'
        'fi\n'
        '# Persist so the module loads at next boot\n'
        'if [ "$kmod_ok" -eq 1 ]; then\n'
        '    echo "quota_v2" > /etc/modules-load.d/airuleset-quota.conf\n'
        'fi'
    )


def _render_is_stream_test(path_expr: str) -> str:
    """#1387 review: the bash test "this box-class marker says shared-stream".
    Root reads a file the ACCOUNT owns: a FIFO there (or a symlink to one)
    blocked a plain grep forever and hung every loop over the homes (an
    attacker-held ceiling/push). Regular, non-symlink files only, bounded."""
    return ('[ -f %s ] && [ ! -L %s ] && timeout 5 grep -q "shared-stream" -- %s 2>/dev/null'
            % (path_expr, path_expr, path_expr))


# #1432 (decided by main): a #1184 project account on the shared-stream box is
# capped like a stream. It is recognised by the ROOT-owned adoption marker its
# bootstrap writes (cli_account_hardening.MARKER_DIR, duplicated here so this
# renderer leaf stays import-free; drift-locked), never by a file the account
# owns, and it stays out of AUTHORITY_BY_USER.
PROJECT_ACCOUNT_MARKER_DIR = "/etc/airuleset/project-accounts"


def _render_is_quota_home_test(bcf_expr: str, user_expr: str) -> str:
    """The bash test "this home gets a quota": a shared-stream box-class marker
    OR the root-owned project-account marker of ``user_expr`` (#1432)."""
    marker = '"%s/"%s' % (PROJECT_ACCOUNT_MARKER_DIR, user_expr)
    return "{ %s || { [ -f %s ] && [ ! -L %s ]; }; }" % (
        _render_is_stream_test(bcf_expr), marker, marker)


def _render_quota_limits_block() -> str:
    """#950 fix-forward D3+D4: usage-aware per-user quota application.

    For each shared-stream user, reads current usage from repquota and
    computes hard=max(QUOTA_HARD_KIB, ceil(used*1.2)),
    soft=max(QUOTA_SOFT_KIB, ceil(used*1.1)).  #1140 D: hard is then capped
    at ``used + QUOTA_FS_AVAIL_BOUND_PCT %`` of the free space on /, split in
    equal shares over the N shared-stream homes (#1315) (one ``df``
    per run, hoisted like repquota; an unreadable df is LOUD + ``qfail`` and
    the unbounded ceiling still applies) and soft never exceeds hard. The ONE
    renderer shared by the push apply, the daily refresh and the hourly
    ceiling timer.  When above target, prints a
    LOUD warning about the temporary ceiling.  Read-back verify compares
    against the per-user APPLIED value, not the constant.

    Y6: a failed repquota call or a missing per-user row is NEVER treated
    as zero usage -- both cases print a LOUD warning and skip setquota for
    that user, so a transient repquota failure can never silently apply a
    blind (possibly too-low) limit."""
    # subdev 17.11.2026: a floor of min(QUOTA_FS_MIN_ROOM_KIB, PCT % of free)
    room = ('fs_room_kib=$(( fs_avail_kib * %d / 100 ))\n'
            '    [ "$fs_room_kib" -le %d ] || fs_room_kib=%d\n'
            '    [ "$fs_bound_kib" -ge "$fs_room_kib" ] || fs_bound_kib=$fs_room_kib'
            % (QUOTA_FS_MIN_ROOM_PCT, QUOTA_FS_MIN_ROOM_KIB, QUOTA_FS_MIN_ROOM_KIB))
    return (
        '# --- #950: per-user usage-aware quota limits ---\n'
        'qfail=0; expected=""\n'
        'setquota -t -u %d %d / 2>&1 || true\n'
        '# Y5: hoist repquota above the loop (one call for all users)\n'
        '# Y6: capture rc without letting the assignment itself trip -e\n'
        'rq_out=$(repquota -u / 2>&1) && rq_rc=0 || rq_rc=$?\n'
        '# #1140 D / #1315: fs bound — hard <= used + an equal share of %d%% of the free space on /.\n'
        '# Unreadable -> LOUD + qfail, and the unbounded ceiling still applies\n'
        '# (a stale, lower ceiling IS the EDQUOT incident).\n'
        '# stdout ONLY is parsed (a harmless stderr warning must not void it)\n'
        'df_out=$(df --output=avail -k / 2>/dev/null) && df_rc=0 || df_rc=$?\n'
        'fs_avail_kib=$(echo "$df_out" | tail -n 1 | tr -d \' \')\n'
        'fs_bound_kib=""\n'
        'if [ "$df_rc" -eq 0 ] && [ -n "$fs_avail_kib" ] && [ -z "${fs_avail_kib//[0-9]/}" ]; then\n'
        '    fs_avail_kib=$(( 10#$fs_avail_kib ))\n'
        '    # #1315: an EQUAL share per shared-stream home, so the headroom of\n'
        '    # ALL accounts together is at most %d%% of the free space\n'
        '    fs_share_n=0\n'
        '    for home in /home/*; do\n'
        '        if @@IS_STREAM_HOME@@; then fs_share_n=$(( fs_share_n + 1 )); fi\n'
        '    done\n'
        '    [ "$fs_share_n" -ge 1 ] || fs_share_n=1\n'
        '    fs_bound_kib=$(( fs_avail_kib * %d / 100 / fs_share_n ))\n'
        '    @@ROOM_FLOOR@@\n'
        'else\n'
        '    df_err=$(df --output=avail -k / 2>&1 >/dev/null || true)\n'
        '    echo "  ⚠ quota: df gave no free space for / (rc=$df_rc out=$df_out'
        ' err=$df_err) — fs bound SKIPPED, unbounded ceilings" >&2\n'
        '    qfail=1\n'
        'fi\n'
        'for home in /home/*; do\n'
        '    [ -d "$home" ] || continue\n'
        '    u=$(basename "$home")\n'
        '    bcf="$home/.claude/airuleset-box-class"\n'
        '    @@IS_STREAM_BCF@@ || continue\n'
        '    # Y6: repquota failure -> no usage for ANY user, never guess 0\n'
        '    if [ "$rq_rc" -ne 0 ]; then\n'
        '        echo "  ⚠ quota: repquota gave no usage for $u'
        ' — skipping setquota for $u" >&2\n'
        '        qfail=1; continue\n'
        '    fi\n'
        '    # Read current usage in KiB from the hoisted repquota output\n'
        '    used_kib=$(echo "$rq_out" | awk -v u="$u" \'$1==u{print $3}\')\n'
        '    # Y6: no row for this user -> never treat missing usage as 0\n'
        '    if [ -z "$used_kib" ]; then\n'
        '        echo "  ⚠ quota: repquota gave no usage for $u'
        ' — skipping setquota for $u" >&2\n'
        '        qfail=1; continue\n'
        '    fi\n'
        '    # #1140 D: a non-numeric usage must never abort the loop or guess\n'
        '    if [ -n "${used_kib//[0-9]/}" ]; then\n'
        '        echo "  ⚠ quota: repquota gave non-numeric usage \'$used_kib\' for $u'
        ' — skipping setquota for $u" >&2\n'
        '        qfail=1; continue\n'
        '    fi\n'
        '    used_kib=$(( 10#$used_kib ))\n'
        '    # Target limits (KiB)\n'
        '    target_soft=%d\n'
        '    target_hard=%d\n'
        '    # Usage-aware: never set a limit below current usage\n'
        '    # hard = max(target_hard, ceil(used * 1.2))\n'
        '    # soft = max(target_soft, ceil(used * 1.1))\n'
        '    used_hard=$(( (used_kib * 120 + 99) / 100 ))\n'
        '    used_soft=$(( (used_kib * 110 + 99) / 100 ))\n'
        '    if [ "$used_hard" -gt "$target_hard" ]; then\n'
        '        hard_kib=$used_hard\n'
        '    else\n'
        '        hard_kib=$target_hard\n'
        '    fi\n'
        '    if [ "$used_soft" -gt "$target_soft" ]; then\n'
        '        soft_kib=$used_soft\n'
        '    else\n'
        '        soft_kib=$target_soft\n'
        '    fi\n'
        '    # #1140 D: hard = min(hard, used + fs bound); soft never above hard\n'
        '    if [ -n "$fs_bound_kib" ]; then\n'
        '        fs_cap_kib=$(( used_kib + fs_bound_kib ))\n'
        '        # 0 means NO limit to setquota — never let a full disk invert it\n'
        '        [ "$fs_cap_kib" -ge 1 ] || fs_cap_kib=1\n'
        '        if [ "$hard_kib" -gt "$fs_cap_kib" ]; then\n'
        '            echo "  ⚠ quota: $u ceiling capped by free disk space'
        ' (hard $hard_kib -> $fs_cap_kib KiB = used + %d%% of ${fs_avail_kib} KiB free'
        ' / $fs_share_n accounts)" >&2\n'
        '            hard_kib=$fs_cap_kib\n'
        '        fi\n'
        '    fi\n'
        '    if [ "$soft_kib" -gt "$hard_kib" ]; then soft_kib=$hard_kib; fi\n'
        '    expected="$expected $u=$hard_kib"\n'
        '    sq_err=$(setquota -u "$u" "$soft_kib" "$hard_kib" 0 0 / 2>&1) \\\n'
        '        || { echo "  ⚠ quota: setquota failed for $u — stderr: $sq_err" >&2; qfail=1; }\n'
        '    # Y4: warn whenever applied ceiling exceeds fleet target\n'
        '    if [ "$hard_kib" -gt "$target_hard" ]; then\n'
        '        used_g=$(( used_kib / 1048576 ))\n'
        '        target_g=$(( target_hard / 1048576 ))\n'
        '        ceil_g=$(( hard_kib / 1048576 ))\n'
        '        echo "  ⚠ quota: $u used=${used_g}G > target ${target_g}G'
        ' — temporary ceiling ${ceil_g}G, drain required" >&2\n'
        '    fi\n'
        'done\n'
        'systemctl enable airuleset-quota.service >/dev/null 2>&1 || true\n'
        '# Read-back verify (per-user applied values = the ones computed above)\n'
        'rq_verify=$(repquota -u / 2>&1 || true)\n'
        'for home in /home/*; do\n'
        '    [ -d "$home" ] || continue\n'
        '    u=$(basename "$home")\n'
        '    bcf="$home/.claude/airuleset-box-class"\n'
        '    @@IS_STREAM_BCF@@ || continue\n'
        '    # Re-read the applied hard limit for THIS user\n'
        '    applied_hard=$(echo "$rq_verify" | awk -v u="$u" \'$1==u{print $5}\')\n'
        '    applied_soft=$(echo "$rq_verify" | awk -v u="$u" \'$1==u{print $4}\')\n'
        '    exp_hard=""\n'
        '    for kv in $expected; do [ "${kv%%%%=*}" = "$u" ] && exp_hard="${kv#*=}"; done\n'
        '    if [ -z "$applied_hard" ] || [ "$applied_hard" = "0" ]; then\n'
        '        echo "  ⚠ QUOTA VERIFY FAIL: $u has no hard limit set" >&2\n'
        '        qfail=1\n'
        '    elif [ -n "$exp_hard" ] && [ "$applied_hard" != "$exp_hard" ]; then\n'
        '        echo "  ⚠ QUOTA VERIFY FAIL: $u hard=$applied_hard, expected $exp_hard" >&2\n'
        '        qfail=1\n'
        '    else\n'
        '        ah_g=$(( applied_hard / 1048576 ))\n'
        '        as_g=$(( applied_soft / 1048576 ))\n'
        '        echo "  quota: $u verified (soft=${as_g}G hard=${ah_g}G)"\n'
        '    fi\n'
        'done\n'
        'if [ "$qfail" -ne 0 ]; then\n'
        '    echo "  ⚠ QUOTA read-back verify had failures" >&2\n'
        'else\n'
        '    echo "  quota: all users applied + verified (grace=%ds)"\n'
        'fi'
        % (QUOTA_GRACE_S, QUOTA_GRACE_S,
           QUOTA_FS_AVAIL_BOUND_PCT, QUOTA_FS_AVAIL_BOUND_PCT,
           QUOTA_FS_AVAIL_BOUND_PCT,
           QUOTA_SOFT_KIB, QUOTA_HARD_KIB,
           QUOTA_FS_AVAIL_BOUND_PCT,
           QUOTA_GRACE_S)
    ).replace("@@ROOM_FLOOR@@", room).replace(
        "@@IS_STREAM_HOME@@", _render_is_quota_home_test('"$home/.claude/airuleset-box-class"',
                                                         '"${home##*/}"')
    ).replace("@@IS_STREAM_BCF@@", _render_is_quota_home_test('"$bcf"', '"$u"'))


def _render_quota_timer_enable_block(timer: str, label: str) -> str:
    """#1140: ``enable --now`` one quota timer inside the apply block, then
    read it back with ``is-enabled`` — a mismatch prints ``QUOTA VERIFY FAIL``
    (LOUD in the push output). Used for the daily refresh and the hourly
    ceiling timer."""
    return (
        '        systemctl enable --now %s >/dev/null 2>&1 \\\n'
        '            || echo "  ⚠ quota: %s timer enable failed" >&2\n'
        '        tmr_state=$(systemctl is-enabled %s 2>&1 || true)\n'
        '        if [ "$tmr_state" = "enabled" ]; then\n'
        '            echo "  quota: %s timer enabled + verified"\n'
        '        else\n'
        '            echo "  ⚠ QUOTA VERIFY FAIL: %s timer is-enabled=$tmr_state" >&2\n'
        '        fi\n'
        % (timer, label, timer, label, label)
    )


def _render_quota_apply_lock_block() -> str:
    """#1140 review: ONE quota writer at a time. The push apply takes the SAME
    lock as the daily refresh, so it never ``quotaon``s under a running
    recount (busy → the quota part of this push is SKIPPED, LOUD). An
    unopenable lock (non-root, never in production) proceeds unserialized,
    LOUD. The fd is closed at the end of the apply block. #1387 review: the
    lock file is root-only (umask 077 + chmod 0600 before the flock)."""
    return (
        '    if [ "$quota_fail" -eq 0 ]; then\n'
        '        _um=$(umask); umask 077\n'
        '        if { exec 9>>%s; } 2>/dev/null; then\n'
        '            umask "$_um"\n'
        '            chmod 0600 %s 2>/dev/null || true\n'
        '            if ! flock -w %d 9; then\n'
        '                echo "  ⚠ quota: quota lock busy (a refresh recount running?)" \\\n'
        '                    "— quota apply SKIPPED this push" >&2\n'
        '                quota_fail=1\n'
        '            fi\n'
        '        else\n'
        '            umask "$_um"\n'
        '            echo "  ⚠ quota: cannot open the quota lock — applying unserialized" >&2\n'
        '        fi\n'
        '    fi'
        % (QUOTA_LOCK_PATH, QUOTA_LOCK_PATH, QUOTA_APPLY_LOCK_WAIT_S)
    )


def _render_quota_apply_block() -> str:
    """#950: per-user disk quota bash snippet — ext4 usrquota via legacy
    journaled quota (NOT tune2fs -O quota, which is REFUSED on a mounted root
    by e2fsprogs 1.47). Idempotent: each step is a no-op when already applied.
    Uncertain -> skip. Pure renderer returning the bash snippet.

    Fix-forward (D1-D4): kmod packaging, pipefail-safe already-on check,
    usage-aware limits, loud errors.  Orchestrates the extracted helpers
    _render_quota_kmod_block and _render_quota_limits_block."""
    return (
        '# --- #950: per-user ext4 disk quota ---\n'
        'quota_fail=0; quota_recount_due=0\n'
        'dev=$(findmnt -no SOURCE /); fstype=$(findmnt -no FSTYPE /)\n'
        'if [ "$fstype" != "ext4" ]; then\n'
        '    echo "  ⚠ quota: / is $fstype, not ext4 — skipped"\n'
        '    quota_fail=1\n'
        'elif ! command -v quotaon >/dev/null 2>&1; then\n'
        '    inst_err=$(DEBIAN_FRONTEND=noninteractive apt-get install -y quota 2>&1) \\\n'
        '        || { echo "  ⚠ quota: quota package install failed — stderr: $inst_err" >&2; quota_fail=1; }\n'
        'fi\n'
        'if [ "$quota_fail" -eq 0 ] && [ "$fstype" = "ext4" ] && command -v quotaon >/dev/null 2>&1; then\n'
        + _render_quota_kmod_block() + '\n'
        '    if [ "$kmod_ok" -eq 0 ]; then quota_fail=1; fi\n'
        + _render_quota_apply_lock_block() + '\n'
        '    # Check if quota is already on (D2: pipefail-safe, no | grep -q)\n'
        '    if [ "$quota_fail" -eq 0 ]; then\n'
        '        state=$(quotaon -pu / 2>&1 || true)\n'
        '        case "$state" in\n'
        '            *"is on"*|*"are on"*)\n'
        '                echo "  quota: already enabled on /"\n'
        '                ;;\n'
        '            *)\n'
        '                # Try remount with journaled quota options\n'
        '                rmnt_err=$(mount -o remount,usrjquota=aquota.user,jqfmt=vfsv1 / 2>&1) || {\n'
        '                    echo "  ⚠ quota: remount with usrjquota refused — stderr: $rmnt_err" >&2\n'
        '                    quota_fail=1\n'
        '                }\n'
        '                if [ "$quota_fail" -eq 0 ] && [ ! -f /aquota.user ]; then\n'
        '                    qc_err=$(nice -n19 ionice -c3 timeout 1800 quotacheck -cum / 2>&1) || {\n'
        '                        echo "  ⚠ quota: quotacheck failed — stderr: $qc_err" >&2\n'
        '                        quota_fail=1\n'
        '                    }\n'
        # #1140: found OFF with an existing file → the usage is stale; the
        # recount is queued to the refresh service after this block (an inline
        # recount could outlive the push's 180 s ssh budget)
        '                elif [ "$quota_fail" -eq 0 ]; then\n'
        '                    quota_recount_due=1\n'
        '                fi\n'
        '                if [ "$quota_fail" -eq 0 ]; then\n'
        '                    qon_err=$(quotaon -u / 2>&1) || {\n'
        '                        # D2: treat EBUSY / "busy" as already-on\n'
        '                        case "$qon_err" in\n'
        '                            *"Device or resource busy"*|*"busy"*)\n'
        '                                echo "  quota: already enabled (quotaon returned busy)"\n'
        '                                ;;\n'
        '                            *)\n'
        '                                echo "  ⚠ quota: quotaon failed — stderr: $qon_err" >&2\n'
        '                                quota_fail=1\n'
        '                                ;;\n'
        '                        esac\n'
        '                    }\n'
        '                fi\n'
        '                ;;\n'
        '        esac\n'
        '    fi\n'
        '    if [ "$quota_fail" -eq 0 ]; then\n'
        + _render_quota_limits_block() + '\n'
        # #1140: the daily refresh timer + the #1140 D hourly ceiling timer,
        # each with a read-back (LOUD on mismatch)
        + _render_quota_timer_enable_block("airuleset-quota-refresh.timer", "refresh")
        + _render_quota_timer_enable_block("airuleset-quota-ceiling.timer", "ceiling")
        + '    fi\n'
        '    exec 9>&-\n'
        '    if [ "${quota_recount_due:-0}" = 1 ]; then\n'
        '        systemctl start --no-block airuleset-quota-refresh.service \\\n'
        '            && echo "  quota: was off — recount queued (airuleset-quota-refresh)" \\\n'
        '            || echo "  ⚠ quota: was off and the recount could not be queued" >&2\n'
        '    fi\n'
        'fi'
    )
