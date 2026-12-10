"""Disk-guard per mount: the declared data volume (#1393) — satellite of disk_guard.py.

Job 40 measured only ``/``, ``/home`` and ``/tmp`` (``disk_guard.MOUNTS``), so the
data volume a box declares in ``cli_fleet.REMOTE_HOSTS`` (gk ``/mnt/gk-vol1``:
session scratch since #1393, the transcripts after the relocation, runners,
docker) could fill with no drain step and no alarm. This pass, every poll:

* measures the mount (its realpath must be a mountpoint) and records
  ``status["volume"]`` (``mount``, ``name``, ``used_pct``/``inode_pct``/
  ``worst_pct``, ``dim``, ``level``, ``drain_exhausted_streak``) for the footer
  cache; a declared volume that is NOT mounted is one ``VOLUME-UNMOUNTED``
  journal line per day (the relocated runners/docker then write to root);
* at >= ``DRAIN_PCT`` runs a ladder of VOLUME-FREEING rungs only — session
  scratch under the scratch roots that lie on the mount — through the shared
  ``execute_drain`` (class fence, protected-owner fence, journal). The root
  rungs free root bytes, so volume pressure never drives them (#1393 review
  round 2). Rung labels are its own (the low-yield memory is keyed by label),
  and the ladder runs on its OWN timer with half the poll's remaining budget,
  so a slow volume ladder never cuts the root drain short; a cut ladder starts
  the next poll at the deferred rung (``resume`` in ``volume.json``);
* keeps its cadence stamp, exhaustion streak and SEVERE dedup key in its own
  guard-dir file (``volume.json``, #1195: never in the rebuilt status.json),
  writes one ``VOLUME-SEVERE`` journal line per UTC day and band at >= 95 % or
  an exhaustion streak >= 2 (the footer shows ``disk <name> NN%`` then), and
  hands the streak to the #1451 controller record (``record_volume``). A dry
  run writes no state and no journal line of its own.
"""

import json
import os
import time
from pathlib import Path

STATE_NAME = "volume.json"
LADDER = "volume"


def _resolve_decl():
    """This box's ``volume`` declaration; None under pytest, so no test can ever
    drain a real volume (tests inject it)."""
    from watchdog.disk_guard_escalation import running_under_pytest
    if running_under_pytest():
        return None
    import cli_volume_session
    return cli_volume_session._box_decl()


def _ismount(path):
    return os.path.ismount(path)


def _under(path, mount):
    p = os.path.realpath(str(path))
    return p.startswith(os.path.realpath(mount).rstrip("/") + "/")


def volume_roots(mount):
    """The account's scratch roots that lie on ``mount`` (the readers re-check
    name, owner and symlink per root)."""
    import cli_volume_session
    return [r for r in cli_volume_session.claude_scratch_roots() if _under(r, mount)]


def volume_planners(home, now, roots, level):
    """The volume ladder: #980 dead-session dirs, then #355/#863 aged scratch
    entries + stale scratchpad children of live sessions, both on ``roots``."""
    from watchdog import disk_guard as dg

    def session():
        from watchdog.disk_guard_runner import discover_session_scratch
        return [dg._norm_action("session-scratch", r, "delete")
                for r in discover_session_scratch(now=now, home=home, roots=roots)]

    def scratch():
        from cli_scratch_sweep import discover_claude_scratch_candidates
        out = []
        for r in discover_claude_scratch_candidates(
                now=now, home=home, roots=roots,
                min_age_days=dg._effective_scratch_age_days(),
                child_min_age_days=dg._scratch_child_floor(level)) or []:
            out.append(dg._row_to_action("scratch", r, "delete"))
            out += [dg._row_to_action("scratch", c, "delete")
                    for c in r.get("stale_children", [])]
        return out
    return [("volume-session-scratch", session), ("volume-scratch", scratch)]


def measure(mount, statvfs_fn=None, name=None):
    """The volume row (``mount_stats``' df formula), or None when unmeasurable."""
    from watchdog import disk_guard as dg
    rows = dg.mount_stats(statvfs_fn, dev_fn=lambda p: p, mounts=(mount,))
    if not rows:
        return None
    row = dict(rows[0], name=name or os.path.basename(mount.rstrip("/")) or mount)
    row["level"] = dg.level_for(row["worst_pct"])
    return row


def _state(home):
    from watchdog import disk_guard as dg
    try:
        st = json.loads((dg._guard_dir(home) / STATE_NAME).read_text(encoding="utf-8"))
        return st if isinstance(st, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(home, st):
    from watchdog import disk_guard as dg
    p = dg._guard_dir(home) / STATE_NAME
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(st), encoding="utf-8")
        os.replace(tmp, p)
    except OSError as e:
        dg._dbg("volume state write failed: %r" % e)


def _journal(home, dry_run, logs, line):
    """A line of the volume pass: always returned, journalled only on a real run."""
    from watchdog import disk_guard as dg
    logs.append(line)
    if not dry_run:
        dg._append_log(dg._log_path(home), [line])


def _once_a_day(st, band, now, home, dry_run, logs, line_fn):
    """Journal ``line_fn()`` once per UTC day and ``band`` (None = out of every
    band: re-arms the next episode)."""
    if band is None:
        st.pop("severe", None)
        return
    key = [time.strftime("%Y%m%d", time.gmtime(now)), band]
    if st.get("severe") != key:
        st["severe"] = key
        _journal(home, dry_run, logs, line_fn())


def _severe_line(vol, now):
    from watchdog import disk_guard as dg
    pct, streak = vol["worst_pct"], vol.get("drain_exhausted_streak", 0)
    why = (">= %d %%" % dg.SEVERE_PCT if pct >= dg.SEVERE_PCT
           else "session-scratch age-out freed nothing %d× in a row" % streak)
    return dg._log_line(now, "VOLUME-SEVERE", vol["mount"], 0, (
        "data volume %s %d%% (%s), %s — what fills it: `du -xsh %s/*` (runners, docker, "
        "cache, transcripts)" % (vol["name"], pct, vol["dim"], why, vol["mount"].rstrip("/"))))


def run_pass(status, home, now, dry_run, is_root, timer=None, statvfs_fn=None,
             geteuid_fn=None, is_shared=False):
    """Job 40's volume pass (called by ``run_disk_guard`` before the root scratch
    discovery, so the root ladder never replays a path removed here). Sets
    ``status["volume"]``; returns the log lines. Never raises."""
    from watchdog import disk_guard as dg
    logs = []
    try:
        declared = ((_resolve_decl() or {}).get("mount") or "").rstrip("/")
        if not declared:
            return logs
        mount, name = os.path.realpath(declared), os.path.basename(declared)
        st = _state(home)
        before = dict(st)
        if not _ismount(mount):
            status["volume"] = {"mount": declared, "name": name, "mounted": False}
            _once_a_day(st, "unmounted", now, home, dry_run, logs, lambda: dg._log_line(
                now, "VOLUME-UNMOUNTED", declared, 0, "declared data volume is not mounted: "
                "the relocated dirs on it now write to the root disk"))
        else:
            vol = measure(mount, statvfs_fn, name)
            if vol is None:
                return logs + ["disk-guard: volume %s unmeasurable" % mount]
            status["volume"] = vol
            streak = _streak(vol, mount, st, home, now, dry_run, is_root, timer, statvfs_fn,
                             geteuid_fn, is_shared, logs)
            vol["mount"] = declared             # shown as declared, measured by realpath
            vol["drain_exhausted_streak"] = st["streak"] = streak
            _once_a_day(st, "severe" if vol["worst_pct"] >= dg.SEVERE_PCT else
                        "exhausted" if streak >= 2 else None, now, home, dry_run, logs,
                        lambda: _severe_line(vol, now))
            if not dry_run and (streak or before.get("streak")):
                from watchdog.disk_guard_exhausted import record_volume     # #1451
                record_volume(home, now, vol)
        if not dry_run and st != before:
            _save(home, st)
    except Exception as e:  # noqa: BLE001 — the volume pass never breaks the root guard
        logs.append("disk-guard: volume pass error: %r" % e)
    return logs


def _streak(vol, mount, st, home, now, dry_run, is_root, timer, statvfs_fn, geteuid_fn,
            is_shared, logs):
    """Decide and run this poll's volume drain; returns the exhaustion streak
    (only a volume at >= CRITICAL_PCT can be exhausted)."""
    from watchdog import disk_guard as dg
    pct = vol["worst_pct"]
    streak = st.get("streak") if isinstance(st.get("streak"), int) else 0
    if pct < dg.CRITICAL_PCT:
        streak = 0
    if pct < dg.DRAIN_PCT:
        return 0
    if is_root:
        logs.append("disk-guard: volume %d%% but euid==0 — drain refused" % pct)
        return streak
    interval = (dg.SHARED_STREAM_DRAIN_INTERVAL_S if is_shared
                else dg.CRITICAL_DRAIN_INTERVAL_S if pct >= dg.CRITICAL_PCT
                else dg.MIN_DRAIN_INTERVAL_S)
    last = st.get("last_drain")
    due = not isinstance(last, (int, float)) or (now - last) >= interval
    if not dg._cadence_allows_drain(pct, due, dry_run):
        logs.append("disk-guard: volume %s %d%% — drain cadence-gated this poll"
                    % (vol["name"], pct))
        return streak
    return _drain(vol, mount, st, streak, home, now, dry_run, timer, statvfs_fn, geteuid_fn,
                  logs)


def _sub_timer(timer, now):
    """Half of the poll's remaining budget on the poll's clock, no persisted state."""
    from watchdog import disk_guard_timing as dgt
    if timer is None or not hasattr(timer, "clock"):
        return None
    left = max(1.0, timer.budget_s - timer.elapsed())
    return dgt.PollTimer(clock_fn=timer.clock, budget_s=left / 2, now=now)


def _drain(vol, mount, st, streak, home, now, dry_run, timer, statvfs_fn, geteuid_fn, logs):
    """Run the volume ladder on ``mount`` (the realpath) under the guard's lock;
    returns the new streak."""
    from watchdog import disk_guard as dg
    lock = dg._acquire_lock(home)
    if lock is None:
        logs.append("disk-guard: volume %d%% — another drain holds the lock, skipping"
                    % vol["worst_pct"])
        return streak
    if lock is dg._LOCK_UNAVAILABLE:
        logs.append("disk-guard: volume %d%% — lock uncreatable, draining LOCKLESS"
                    % vol["worst_pct"])
    sub, planned, ran = _sub_timer(timer, now), [], []

    def tap(label, plan):
        def run():
            ran.append(label)
            rows = plan()
            # only a whole session dir empties its cwd-key dir (#863: root picks
            # uuid rows the same way); a uuid-named scratchpad child never does
            planned.extend(r["path"] for r in rows if r.get("kind") == "delete"
                           and r.get("cls") == "session-scratch")
            return rows
        return run
    try:
        level = "critical" if vol["worst_pct"] >= dg.CRITICAL_PCT else None
        ladder = [(lab, tap(lab, p)) for lab, p in
                  volume_planners(home, now, volume_roots(mount), level)]
        labels = [lab for lab, _p in ladder]
        if st.get("resume") in labels:      # a cut ladder starts at the deferred rung
            i = labels.index(st.pop("resume"))
            ladder = ladder[i:] + ladder[:i]
        _journal(home, dry_run, logs, dg._log_line(
            now, "VOLUME-DRAIN", vol["mount"], 0, "data volume %s %d%% >= %d%% → session "
            "scratch age-out toward < %d%%" % (vol["name"], vol["worst_pct"], dg.DRAIN_PCT,
                                               dg.TARGET_PCT)))
        logs += dg.execute_drain({"dim": vol["dim"], "level": vol["level"]}, home, ladder,
                                 lambda: (measure(mount, statvfs_fn) or {}).get("worst_pct"),
                                 dg._make_do_action(dry_run, now=now), geteuid_fn=geteuid_fn,
                                 log_path=dg._log_path(home), now=now, dry_run=dry_run,
                                 pressure="volume", timer=sub, ladder=LADDER)
        if not dry_run and planned:       # #863: the cwd-key dirs a session left empty
            from cli_scratch_sweep import _remove_empty_cwd_key_dirs
            for row in _remove_empty_cwd_key_dirs({str(Path(p).parent) for p in planned}):
                if row.get("removed"):
                    _journal(home, dry_run, logs, dg._log_line(now, "RMDIR", row["path"], 0, ""))
    finally:
        dg._release_lock(lock)
    if dry_run:
        return streak
    if sub is not None and sub.cut_short:   # deferred rungs are not an exhausted ladder
        rest = [lab for lab, _p in ladder if lab not in ran]
        if rest:
            st["resume"] = rest[0]
        return streak
    st["last_drain"] = now
    row = measure(mount, statvfs_fn, vol["name"])
    if row is None:
        return streak
    exhausted = row["worst_pct"] >= dg.CRITICAL_PCT and row["worst_pct"] >= vol["worst_pct"]
    vol.update(row)
    return streak + 1 if exhausted else 0
