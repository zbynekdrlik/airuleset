"""Post-drain bookkeeping for watchdog Job 40 (``disk_guard.run_disk_guard``).

Extracted verbatim-in-behaviour from ``run_disk_guard`` (#1067 slice 1e, which
also had to teach it about a drain the poll budget cut short, and
``disk_guard.py`` sits at its size-ratchet ceiling). After the drain passes:

* the #925/#968 ``drain_exhausted`` flag + ``drain_exhausted_streak`` — the
  consecutive count of drains at >= the effective critical level that freed
  nothing (the footer badge shows at streak >= 2) — plus the #980 per-rung
  skip reasons and the post-drain ``worst_pct``/``level``/``ts`` go into the
  footer cache. A CUT-SHORT drain (#1067) freed nothing because its rungs were
  DEFERRED, not exhausted: it keeps the previous flag and streak. A streak >= 3
  also writes the ``exhausted.json`` record the controller files a ticket from
  (#1451, ``disk_guard_exhausted``);
* the #892 top-consumers walk refreshes ``top_consumers`` in the cache (only on
  the default planners path, and not past the budget — a cut-short poll keeps
  the list the cache already carries);
* at CRITICAL, the #849 escalation and the #895 SEVERE journal line (>=
  SEVERE_PCT, or ``drain_exhausted`` at >= the effective critical level,
  #1136) get ONE top-consumers list (#896-899) — a fresh walk, or on a
  cut-short poll the cached list, so no heavy walk runs after the budget is
  spent; #1137: no ticket is filed;
* below CRITICAL, a small root exhausted from its 85 % effective critical
  level (#1136) writes the SEVERE line with the cached list.

Every ``disk_guard`` helper is looked up on the module at call time, so the
existing test seams (``monkeypatch.setattr(dg, "_collect_top_consumers", …)``,
``dg.escalate``…) keep working.
"""


def _record_exhausted(status, post, home, statvfs_fn, cut_short, du_budget_s=None):
    from watchdog import disk_guard as dg
    from watchdog.disk_guard_worktrees import effective_critical_pct
    cur = dg._read_status_cache(home)
    prev = cur.get("drain_exhausted_streak", 0) if isinstance(cur, dict) else 0
    if not isinstance(prev, int):
        prev = 0
    if cut_short:
        post["drain_exhausted"] = bool(isinstance(cur, dict) and cur.get("drain_exhausted"))
        post["drain_exhausted_streak"] = prev
    else:
        crit = effective_critical_pct(statvfs_fn)
        is_exhausted = (post["worst_pct"] >= crit
                        and post["worst_pct"] >= status.get("worst_pct", 0))
        post["drain_exhausted"] = is_exhausted
        post["drain_exhausted_streak"] = prev + 1 if is_exhausted else 0
        from watchdog.disk_guard_exhausted import write_record      # #1451
        write_record(home, post.get("ts") or 0, post, status, du_budget_s=du_budget_s)
    try:
        if isinstance(cur, dict):
            cur["drain_exhausted"] = post["drain_exhausted"]
            cur["drain_exhausted_streak"] = post["drain_exhausted_streak"]
            cur["drain_skipped_rungs"] = status.get("drain_skipped_rungs", [])
            cur["worst_pct"] = post["worst_pct"]
            cur["level"] = post["level"]
            cur["ts"] = post["ts"]
            dg.write_status_cache(cur, home=home)
    except Exception as e:
        dg._dbg("drain_exhausted cache write: %r" % e)


def _budget_left(timer):
    """Seconds of the poll's budget left (the #1451 ``du`` may use them), else None."""
    try:
        return max(0.0, timer.budget_s - timer.elapsed() - 5)
    except (AttributeError, TypeError):
        return None


def _cached_top(status):
    """The carried ``top_consumers`` rows as the ``(path, bytes)`` pairs the
    escalation and the SEVERE line take."""
    return [(r["path"], r["bytes"]) for r in status.get("top_consumers") or []
            if isinstance(r, dict) and "path" in r and "bytes" in r]


def after_drain(status, home, now, dry_run, timer, planners_fn, scratch_rows,
                statvfs_fn, dev_fn, mounts, top_consumers_fn):
    """Everything ``run_disk_guard`` does after the drain passes; returns the
    log lines. ``timer`` is the poll's ``disk_guard_timing.PollTimer``."""
    from watchdog import disk_guard as dg
    from watchdog import disk_guard_quota as dgq
    from watchdog.disk_guard_worktrees import effective_critical_pct
    logs = []
    crit = effective_critical_pct(statvfs_fn)
    post = dg.disk_status(statvfs_fn=statvfs_fn, dev_fn=dev_fn, mounts=mounts, now=now)
    if not dry_run:
        dg._dgi.note(home, status.get("drain_freed", 0), post["worst_pct"], not timer.cut_short)
        _record_exhausted(status, post, home, statvfs_fn, timer.cut_short,
                          du_budget_s=_budget_left(timer))
    # #892: only on the DEFAULT planners path (an injected planners_fn = test;
    # the walk would re-discover scratch, doubling the du walk).
    top = None
    if planners_fn is None and not timer.cut_short:
        try:
            with timer.step("top-consumers", logs):         # one walk serves the escalation below too (#1611)
                top = dg._collect_top_consumers(home, now, limit=5 if post["level"] == "critical" else 3,
                                                scratch_rows=scratch_rows)
            post["top_consumers"] = [{"path": p, "bytes": b} for p, b in top[:3]]
            post["top_consumers_ts"] = now
            if "largest_live_scratch" in status:
                post["largest_live_scratch"] = status["largest_live_scratch"]
            # #980: keep the per-rung skip reasons _record_exhausted just wrote
            post["drain_skipped_rungs"] = status.get("drain_skipped_rungs", [])
            dg.write_status_cache(dgq.carry_quota_fields(status, post), home=home)
        except Exception as e:
            logs.append("disk-guard: top-consumers post-drain write error: %r" % e)
    if post["level"] == "critical":
        if timer.cut_short:
            top_now = _cached_top(status)
        elif top is not None and top_consumers_fn is None:
            top_now = top
        else:
            with timer.step("top-consumers", logs):
                top_now = (top_consumers_fn(home, now, limit=5) if top_consumers_fn is not None
                           else dg._collect_top_consumers(home, now, limit=5,
                                                          scratch_rows=scratch_rows))
        logs += dg.escalate(post, home, now, dry_run,
                            top_consumers_fn=lambda *_a, **_kw: top_now)
        # #895: the SEVERE line owns its trigger (>= SEVERE_PCT, or
        # drain_exhausted at >= crit, #1136); #1137: a journal line, no ticket.
        logs += dg.severe_journal(post, home, now, top_now, dry_run=dry_run,
                                  critical_pct=crit)
    elif post.get("drain_exhausted") is True:
        # #1136: a small root is exhausted from 85 %, below the 90 % CRITICAL
        # level; no fresh walk here, the list the cache already carries.
        logs += dg.severe_journal(
            post, home, now, _cached_top(post) or _cached_top(status),
            dry_run=dry_run, critical_pct=crit)
    else:
        dg.clear_severe_stamp(home, dry_run)
    return logs
