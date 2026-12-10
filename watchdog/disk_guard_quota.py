"""#1140 — per-account QUOTA pressure for the disk guard (watchdog Job 40).

The montalu1 EDQUOT incident (24.9.2026): the account sat at its ext4 usrquota
while the filesystem was at 69 % (``level=ok``). Every drain branch in
``disk_guard.run_disk_guard`` keyed on the FILESYSTEM level, so nothing ever
drained, and the stream session itself cannot free space it has no rung for.

This leaf gives the guard a second pressure source, on SHARED-STREAM boxes only
(a workstation has no per-account quota — the caller never activates it there,
and never as root):

* ``quota_state`` reads the account's quota once per poll (``quota -w -u -p``)
  into ``status["quota_pct"]`` and decides PRESSURE (>= ``QUOTA_DRAIN_PCT``),
  GROWTH (the percentage rose since the cached reading — the same
  growth-beats-cadence rule #925 applies to the filesystem) and EXHAUSTED (the
  last quota pass could not lower the quota — back off to the hourly cadence
  instead of re-walking the ladder every poll at >= 95 %).
* ``run_quota_pass`` runs the EXISTING drain ladder through the EXISTING
  ``execute_drain`` (every scope fence, TOCTOU re-check, live-scratch refusal
  and low-yield skip unchanged), minus the box-level rungs whose files are not
  charged to this account, with the recheck re-reading the QUOTA and the stop
  target ``QUOTA_TARGET_PCT``. A quota read that fails mid-pass STOPS the pass
  (never delete on uncertainty) and is never recorded as a number.
* ``maybe_update_quota_drift`` compares what the quota CHARGES with what ``du``
  finds in the account's home + its ``claude-<uid>`` scratch roots, at most
  hourly, only on a poll where no full drain runs, with the first run
  staggered per uid. It is a heuristic: a positive drift is stale vfsv1
  accounting (the #1140 root cause, re-counted by the root
  ``airuleset-quota-refresh`` timer in ``cli_resource_guards_quota``) OR files
  the account owns outside those two paths.

#1380 (david3, 20.11.2026): the hourly ceiling (#1140 D / #1315) keeps
``hard = used + a few GiB``, so a busy account sits at 95-96 % of its hard
limit BY DESIGN (56385 of 58888 MiB). The percentage alone read that as
permanent pressure: the quota drain ran every poll toward an 80 % the moving
ceiling never allows, deleting everything on the ladder. Pressure now ALSO
needs less than ``QUOTA_MIN_ROOM_KIB`` of real room (``hard - used``), and the
pass stops once ``QUOTA_TARGET_ROOM_KIB`` is free again. For any real ceiling
(>= 10 GiB) 1 GiB of room is already >= 90 %, so the room decides.

Best-effort throughout: a failed read or ``du`` degrades to "no quota data",
never to an exception out of the guard. The parent's helpers (``_dbg``,
``_log_line``, the status cache, ``execute_drain``) are imported lazily inside
the functions — ``disk_guard`` imports this leaf at module load.
"""

import collections
import math
import os
import subprocess

QUOTA_DRAIN_PCT = 90            # quota pressure → the drain ladder runs
QUOTA_TARGET_PCT = 80           # the quota pass stops once usage is back below this
# #1380: the percentage of a ceiling that follows usage is no pressure by itself.
QUOTA_MIN_ROOM_KIB = 1024 * 1024        # pressure needs less real room than 1 GiB
QUOTA_TARGET_ROOM_KIB = 2 * 1024 * 1024  # ... and the pass stops at 2 GiB of room
QUOTA_DRIFT_INTERVAL_S = 3600   # drift (a `du` of the home) at most hourly
QUOTA_DRIFT_FINDING_MB = 1024   # drift above this is a finding
QUOTA_DRIFT_STAGGER_MIN = 10    # first drift run spread over this many minutes by uid
# `du` of a large home; Job 40's min_budget only gates the START, so this is
# the real bound on the extra time drift adds to a (non-drain) poll.
QUOTA_DRIFT_DU_TIMEOUT_S = 25
# Rungs whose files are ROOT/box-owned (or another user's) — deleting them can
# never lower THIS account's quota, so the quota pass skips them (the
# filesystem pass still runs them).
QUOTA_PASS_EXCLUDED_RUNGS = frozenset({
    "apt-cache", "rotated-log", "runner-update", "runner-superseded",
    "runner-checkout", "runner-diag", "docker-image", "journal", "home-worktree",
})

# A quota pass that could not lower the quota backs the drain off to the
# hourly cadence — only while that record is REAL (not a dry-run) and recent.
QUOTA_EXHAUSTED_TTL_S = 2 * 3600

QuotaState = collections.namedtuple(
    "QuotaState", "pct pressure growth exhausted usage usage_fn")
_INACTIVE = QuotaState(None, False, False, False, None, None)


def _dbg(msg):
    from watchdog import disk_guard as dg
    dg._dbg(msg)


def read_quota_usage():
    """``(used_kib, hard_kib)`` for this user on the first quota'd filesystem,
    or None (quota not enabled, no limit, command failed). Uses
    ``quota -w -u -p`` (machine-parseable, no name-wrap). Never raises.

    ``quota`` exits 1 when the soft limit is exceeded (``quota.c showquotas()``
    returns ``over > 0 ? 1 : 0``), so rc=1 is a VALID response with parseable
    stdout — only rc>1 or an exception is a failure. The ``*`` suffix on the
    blocks field marks over-soft and is stripped (#950 review R1)."""
    try:
        r = subprocess.run(["quota", "-w", "-u", "-p"],
                           capture_output=True, text=True, timeout=10)
        if r.returncode > 1:
            return None
        for line in (r.stdout or "").strip().splitlines():
            parts = line.split()
            if len(parts) >= 4 and parts[0].startswith("/"):
                used_kib = int(parts[1].rstrip("*"))
                hard_kib = int(parts[3])
                if hard_kib > 0:
                    return (used_kib, hard_kib)
        return None
    except Exception as e:
        _dbg("quota read failed: %r" % e)
        return None


def quota_pct(usage):
    """Usage as a ceil'd percentage of the hard limit, or None."""
    if not usage:
        return None
    used_kib, hard_kib = usage
    if not hard_kib or hard_kib <= 0:
        return None
    return int(math.ceil(100.0 * used_kib / hard_kib))


def room_kib(usage):
    """#1380: the real room under the hard limit (``hard - used``, KiB), or None."""
    if not usage:
        return None
    used_kib, hard_kib = usage
    if not hard_kib or hard_kib <= 0:
        return None
    return hard_kib - used_kib


def _gib(kib):
    return "%.1fG" % (kib / 1048576.0)


def read_quota_pct():
    """#950 API kept for callers/tests: the percentage, or None."""
    return quota_pct(read_quota_usage())


def _num(d, key):
    v = d.get(key) if isinstance(d, dict) else None
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    return v


def _safe_read(usage_fn):
    try:
        return usage_fn()
    except Exception as e:
        _dbg("quota read: %r" % e)
        return None


# #1432: root caps a live #1184 project account on the shared-stream box by its
# root-owned adoption marker (cli_resource_guards_quota); the account side must
# read that quota too. Duplicated from cli_account_hardening.MARKER_DIR (this
# leaf imports no cli_* module at load; drift-locked by a test).
PROJECT_ACCOUNT_MARKER_DIR = "/etc/airuleset/project-accounts"


def project_account_on_shared_box(user=None, nodename=None, marker_dir=None):
    """True for a live project account (a regular, non-symlink adoption marker)
    on a box in ``cli_fleet.SHARED_STREAM_GUARD_HOSTS``. Never raises."""
    try:
        import pwd
        import cli_fleet
        user = user or pwd.getpwuid(os.getuid()).pw_name
        nodename = nodename or os.uname().nodename
        if nodename not in {h.get("name") for h in cli_fleet.SHARED_STREAM_GUARD_HOSTS}:
            return False
        marker = os.path.join(marker_dir or PROJECT_ACCOUNT_MARKER_DIR, user)
        return os.path.isfile(marker) and not os.path.islink(marker)
    except Exception:   # noqa: BLE001 — an identity probe never breaks the guard
        return False


def quota_state(status, home, now, active, usage_fn=None):
    """One quota reading for this poll. ``active`` is the caller's gate
    (shared-stream box AND not root); inactive → no read at all. Sets
    ``status["quota_pct"]`` and carries the previous poll's ``quota_drift`` /
    ``quota_drain`` records forward (the per-poll status rewrite would drop
    them). Returns a :class:`QuotaState`."""
    if not active:
        return _INACTIVE
    from watchdog import disk_guard as dg
    prior = dg._read_status_cache(home)
    prior = prior if isinstance(prior, dict) else {}
    for k in ("quota_drift", "quota_drain"):
        if isinstance(prior.get(k), dict):
            status[k] = prior[k]
    usage_fn = usage_fn or read_quota_usage
    usage = _safe_read(usage_fn)
    pct = quota_pct(usage)
    if pct is None:
        return QuotaState(None, False, False, False, None, usage_fn)
    status["quota_pct"] = pct
    room = room_kib(usage)
    status["quota_room_mb"] = room // 1024
    prev = _num(prior, "quota_pct")
    pressure = pct >= QUOTA_DRAIN_PCT and room < QUOTA_MIN_ROOM_KIB      # #1380
    last = prior.get("quota_drain")
    before, after, ts = _num(last, "before_pct"), _num(last, "after_pct"), _num(last, "ts")
    # #1380: judged by ROOM when both passes recorded it — 1 % of a 58 GiB
    # ceiling is ~580 MB, so a pass that freed 500 MB read as "exhausted"
    b_room, a_room = _num(last, "before_room_mb"), _num(last, "after_room_mb")
    if b_room is not None and a_room is not None:
        before, after = -b_room, -a_room           # "after >= before" = no room won
    exhausted = (pressure and before is not None and after is not None and after >= before
                 and not last.get("dry_run") and not last.get("cut_short") and ts is not None
                 and 0 <= now - ts < QUOTA_EXHAUSTED_TTL_S)
    prev_room = _num(prior, "quota_room_mb")
    growth = pressure and (room // 1024 < prev_room if prev_room is not None
                           else prev is not None and pct > prev)
    return QuotaState(pct, pressure, growth, exhausted, usage, usage_fn)


def default_du_kib(paths):
    """Total KiB of the EXISTING ``paths`` (one filesystem each, ``du -skxc``),
    niced + idle-IO and bounded; None on any failure/timeout. ``du`` exits 1 on
    an unreadable subdirectory but still prints the total, so the total line —
    not the exit code — is the result."""
    existing = [p for p in paths if os.path.isdir(p)]
    if not existing:
        return None
    try:
        r = subprocess.run(["nice", "-n19", "ionice", "-c3", "du", "-skxc", "--"] + existing,
                           capture_output=True, text=True,
                           timeout=QUOTA_DRIFT_DU_TIMEOUT_S)
    except Exception as e:
        _dbg("quota drift du failed: %r" % e)
        return None
    for line in reversed((r.stdout or "").splitlines()):
        parts = line.split("\t")
        if len(parts) == 2 and parts[1] == "total":
            try:
                return int(parts[0])
            except ValueError:
                return None
    return None


def _st_dev(path):
    """``st_dev`` of ``path``, None when it vanished (a raced root is skipped)."""
    try:
        return os.stat(path).st_dev
    except OSError:
        return None


def maybe_update_quota_drift(status, home, now, q, du_fn=None, logs=None,
                             scratch_roots=None):
    """``status["quota_drift"]`` = what the quota charges minus what ``du``
    finds in the home + every existing ``claude-<uid>`` scratch root (#1393:
    ``cli_volume_session.scratch_roots``, injectable) (MB). Called ONLY on a poll where
    no full drain runs (never a ``du`` in front of the drain ladder). Recomputed
    at most every ``QUOTA_DRIFT_INTERVAL_S``; the FIRST computation waits for
    this uid's minute slot so accounts never ``du`` in lockstep. A drift above
    ``QUOTA_DRIFT_FINDING_MB`` is a finding: one ``QUOTA-DRIFT`` log line per
    computation (hourly at most). A failed ``du`` still stamps ``ts`` (no retry
    storm) with ``error``."""
    if q.usage is None:
        return
    from watchdog import disk_guard as dg
    uid = os.getuid()
    old_ts = _num(status.get("quota_drift"), "ts")
    if old_ts is not None and 0 <= now - old_ts < QUOTA_DRIFT_INTERVAL_S:
        return
    if old_ts is None and (int(now) // 60) % QUOTA_DRIFT_STAGGER_MIN != uid % QUOTA_DRIFT_STAGGER_MIN:
        return
    try:
        import cli_volume_session
        try:   # the usrquota charges only its own filesystem
            home_dev = os.stat(str(home)).st_dev
        except OSError:
            home_dev = None
        roots = [str(r) for r in cli_volume_session.own_scratch_roots(uid=uid, roots=scratch_roots)
                 if home_dev is None or _st_dev(r) == home_dev]
        du_kib = (du_fn or default_du_kib)([str(home)] + roots)
    except Exception as e:
        _dbg("quota drift du: %r" % e)
        du_kib = None
    charged_mb = q.usage[0] // 1024
    if du_kib is None:
        status["quota_drift"] = {"ts": now, "charged_mb": charged_mb,
                                 "error": "du unavailable", "finding": False}
        return
    drift_mb = (q.usage[0] - du_kib) // 1024
    finding = drift_mb > QUOTA_DRIFT_FINDING_MB
    status["quota_drift"] = {"ts": now, "charged_mb": charged_mb,
                             "du_mb": du_kib // 1024, "drift_mb": drift_mb,
                             "finding": finding}
    if not finding:
        return
    line = dg._log_line(
        now, "QUOTA-DRIFT", str(home), drift_mb * 1024 * 1024,
        "quota charges %dMB, du of home + claude-<uid> scratch finds %dMB — %dMB "
        "charged but not found there: stale quota accounting (the root "
        "airuleset-quota-refresh timer re-counts it, #1140) or files the "
        "account owns elsewhere (/tmp, /var/tmp)" % (charged_mb, du_kib // 1024, drift_mb))
    dg._append_log(dg._log_path(home), [line])
    if logs is not None:
        logs.append(line)


def run_quota_pass(status, home, now, dry_run, planners, q, do_action, geteuid_fn,
                   timer=None):
    """The QUOTA drain pass: the existing ladder (minus
    ``QUOTA_PASS_EXCLUDED_RUNGS``) via the existing ``execute_drain``,
    rechecking the QUOTA against ``QUOTA_TARGET_PCT``. An unreadable quota
    returns None to ``execute_drain``, which STOPS the pass. Records the
    decision as ``status["quota_drain"]`` AND in the footer cache
    (read-modify-write, so the record survives a dry-run poll too). Returns
    the log lines."""
    from watchdog import disk_guard as dg
    last = {"usage": None}

    def recheck():
        last["usage"] = _safe_read(q.usage_fn)
        return quota_pct(last["usage"])

    def room_back():
        """#1380: stop once the real room is back (the ceiling follows usage,
        so the 80 % target alone is never reached on a busy account)."""
        room = room_kib(last["usage"])
        if room is not None and room >= QUOTA_TARGET_ROOM_KIB:
            return "quota room %s >= target %s" % (_gib(room), _gib(QUOTA_TARGET_ROOM_KIB))
        return None

    own = [(lab, p) for lab, p in planners if lab not in QUOTA_PASS_EXCLUDED_RUNGS]
    log_path = dg._log_path(home)
    logs = dg.execute_drain(status, home, own, recheck, do_action,
                            geteuid_fn=geteuid_fn, log_path=log_path, now=now,
                            dry_run=dry_run, target_pct=QUOTA_TARGET_PCT,
                            pressure="quota", timer=timer, ladder="quota",
                            stop_fn=room_back)
    after = recheck()
    after_room = room_kib(last["usage"])
    before_room = room_kib(q.usage)
    rec = {"ts": now, "before_pct": q.pct, "after_pct": after,
           "trigger_pct": QUOTA_DRAIN_PCT, "target_pct": QUOTA_TARGET_PCT,
           "before_room_mb": None if before_room is None else before_room // 1024,
           "after_room_mb": None if after_room is None else after_room // 1024,
           "dry_run": bool(dry_run)}
    if timer is not None and timer.cut_short:   # #1067: deferred rungs, not exhausted
        rec["cut_short"] = True
    status["quota_drain"] = rec
    if after is not None:
        status["quota_pct"] = after
        status["quota_room_mb"] = after_room // 1024
    line = dg._log_line(
        now, "QUOTA-DRAIN", str(home), 0,
        "quota %d%% >= %d%% (room %s < %s) → drain toward < %d%% or room >= %s → %s" % (
            q.pct, QUOTA_DRAIN_PCT, _gib(before_room or 0), _gib(QUOTA_MIN_ROOM_KIB),
            QUOTA_TARGET_PCT, _gib(QUOTA_TARGET_ROOM_KIB),
            ("%d%% (room %s)" % (after, _gib(after_room or 0))) if after is not None
            else "quota unreadable (recorded as unknown)"))
    logs.append(line)
    dg._append_log(log_path, [line])
    try:
        cur = dg._read_status_cache(home)
        if isinstance(cur, dict):
            cur["quota_drain"] = rec
            if after is not None:
                cur["quota_pct"] = after
                cur["quota_room_mb"] = after_room // 1024
            dg.write_status_cache(cur, home=home)
    except Exception as e:
        _dbg("quota_drain cache write: %r" % e)
    return logs


def run_drain_passes(status, home, now, dry_run, planners, planners_fn, q,
                      fs_pressure, statvfs_fn, dev_fn, mounts, geteuid_fn, sudo_probe_fn,
                      timer=None):
    """The full drain's passes, under the caller's lock (extracted from
    ``run_disk_guard``, #1140): the #1140 QUOTA pass first when the account's
    quota is under pressure (``disk_guard_quota.run_quota_pass``), then the
    filesystem pass when the box is. The fs pass after a quota pass gets FRESH
    planners — the quota pass consumed the shared scratch rows, and replaying
    them would journal deletions of already-gone paths (a second scratch walk,
    only when BOTH pressures hold). ``timer`` (#1067) is the poll's
    ``disk_guard_timing.PollTimer``, shared by both passes. Returns log lines."""
    from watchdog import disk_guard as dg
    logs = []

    def recheck():
        return dg.disk_status(statvfs_fn=statvfs_fn, dev_fn=dev_fn,
                              mounts=mounts, now=now)["worst_pct"]

    # #854: probe NOPASSWD sudo ONCE per drain — the root-owned rungs
    # (apt/rotated-log/runner-*) delete via `sudo -n` where it exists, else
    # the unprivileged attempt. Never probed in a dry-run (deletes nothing).
    sudo_ok = dg._sudo_available(sudo_probe_fn) if not dry_run else False
    do_action = dg._make_do_action(dry_run, sudo_ok=sudo_ok, run_fn=None, now=now)
    if q.pressure:
        logs += run_quota_pass(status, home, now, dry_run, planners, q,
                               do_action, geteuid_fn, timer=timer)
        # #1067: a quota pass the poll budget cut short defers the fs pass too
        # (the quota is the account's own hard limit; the next poll resumes it)
        if timer is not None and timer.cut_short:
            return logs
        if fs_pressure:
            planners = (planners_fn(home, now) if planners_fn is not None
                        else dg._default_planners(
                            home, now, scratch_rows=None, wt_cache=not dry_run,
                            level=dg._lane_grace_level(status, q, statvfs_fn)))
    if fs_pressure:
        logs += dg.execute_drain(status, home, planners, recheck, do_action,
                                 geteuid_fn=geteuid_fn, log_path=dg._log_path(home),
                                 now=now, dry_run=dry_run, timer=timer)
    return logs


def carry_quota_fields(status, post):
    """A post-drain status rebuilt from ``disk_status`` knows nothing about the
    quota — carry this poll's quota fields over so the footer cache keeps them
    (#1393: and the data volume's row, measured by ``disk_guard_volume``)."""
    for k in ("quota_pct", "quota_room_mb", "quota_drift", "quota_drain", "volume"):
        if k in status:
            post[k] = status[k]
    return post
