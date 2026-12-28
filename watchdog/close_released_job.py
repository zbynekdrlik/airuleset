"""#1435 — run `close-released --apply` without a /goal loop.

#1428 wired the closer into `stream-wait` only, so it ran only in a session
with an armed /goal. A stream the owner runs without the loop (david3, owner
flag 25.10.) kept its released tickets open for days (owner 4.12.: "david3 ma
c29"). This job closes them on the watchdog cadence instead.

On a stream box (`shared-stream`) or the gatekeeper box (`gk`), per project checkout whose footer facts cache
(`~/.claude/tickets-status/facts-*.json`, written by `cli_ticket_facts.refresh`)
is as fresh as the footer trusts it (FRESH_S), at most once per INTERVAL_S and
one checkout per sweep: spawn ONE detached `airuleset.py close-released --apply`
in that checkout as the transient user unit UNIT_NAME (`watchdog/user_unit.py`,
the one detached launcher: a plain Popen child stays in the oneshot's cgroup
and dies with the sweep; its log is the unit's journal). The
closer itself is the judge (its own guard, evidence, epic / open-checklist
keep, refusal TTL and per-run cap); this leaf only schedules it, so a sweep
never waits on gh. A dry run spawns nothing.
"""
import json
import os
import sys
from pathlib import Path

STATE_KEY = "close_released"
INTERVAL_S = 3600        # one closer run per checkout per hour
UNIT_NAME = "airuleset-close-released"   # fixed name = single-flight
UNIT_MAX_S = 900         # slice-quals (<= 180 s) + up to 10 closes
FRESH_S = 600            # the footer trusts facts this long (cli_ticket_facts FACTS_MAX_AGE_S)
REPO = Path(__file__).resolve().parent.parent


def fresh_roots(now, home=None):
    """Checkout roots whose facts cache is at most FRESH_S old."""
    d = Path(home or os.path.expanduser("~")) / ".claude" / "tickets-status"
    roots = []
    for path in sorted(d.glob("facts-*.json")):
        try:
            data = json.loads(path.read_text())
        except (OSError, ValueError):
            continue
        if not isinstance(data, dict):
            continue
        stamp, root = data.get("ts"), data.get("root")
        if (isinstance(stamp, (int, float)) and not isinstance(stamp, bool)
                and isinstance(root, str) and root and 0 <= now - stamp <= FRESH_S):
            roots.append(root)
    return roots


def _spawn(root, skips_only=False):
    """Start the closer for `root` in its own transient unit. `(ok, why)`.
    `skips_only` = nothing but the return of skipped tickets."""
    from watchdog import user_unit
    from watchdog.disk_guard_escalation import running_under_pytest
    if running_under_pytest():      # a test must never start a real closer
        return False, "systemd-run not used under test"
    return user_unit.launch(UNIT_NAME, root,
                            [sys.executable, str(REPO / "airuleset.py"),
                             "close-released", *(["--skips"] if skips_only else []), "--apply"], UNIT_MAX_S)


def _box_class(home=None):
    try:
        return (Path(home or os.path.expanduser("~")) / ".claude" /
                "airuleset-box-class").read_text().split()[0]
    except (OSError, IndexError):
        return ""


def run_job(now, state, home=None, spawn=None, dry_run=False):
    """Schedule the closer for ONE fresh checkout due again (one spawn per
    sweep, so several checkouts never fire in the same minute), on a stream
    box (`shared-stream`) and on the gatekeeper box (`gk`, owner 4.12.: its
    released C rows sat for weeks; gk is the box that closes tickets). On a
    project box (`workstation`, `controller`) only the skipped tickets are looked at
    (#1522): its session closes its own. Returns the roots
    spawned (a dry run returns those it would spawn, spawning none)."""
    box = _box_class(home)
    if box not in ("shared-stream", "gk", "workstation", "controller"):
        return []
    spawn = spawn or (lambda root: _spawn(root, skips_only=box in ("workstation", "controller")))
    roots = fresh_roots(now, home)
    last = {r: t for r, t in (state.get(STATE_KEY) or {}).items() if r in roots}
    state[STATE_KEY] = last      # a checkout no longer fresh drops out (bounded state)
    due = []
    for root in roots:
        stamp = last.get(root)
        if isinstance(stamp, (int, float)) and now - stamp < INTERVAL_S:
            continue
        due.append(root)
        if dry_run:
            break
        ok, why = spawn(root)
        if not ok:   # no systemd-run / a bus error: logged, retried next hour
            print("close-released job: %s: not started (%s)" % (root, why))
        last[root] = now
        break
    return due
