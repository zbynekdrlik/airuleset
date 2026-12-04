"""#1435 — run `close-released --apply` without a /goal loop.

#1428 wired the closer into `stream-wait` only, so it ran only in a session
with an armed /goal. A stream the owner runs without the loop (david3, owner
flag 25.10.) kept its released tickets open for days (owner 4.12.: "david3 ma
c29"). This job closes them on the watchdog cadence instead.

Per project checkout whose footer facts cache (`~/.claude/tickets-status/
facts-*.json`, written by `cli_ticket_facts.refresh`) is fresh (the closer's
evidence needs facts no older than an hour anyway), at most once per
INTERVAL_S: spawn ONE detached `airuleset.py close-released --apply` in that
checkout, output appended to `~/.claude/close-released/watchdog.log`. The
closer itself is the judge (its own guard, evidence, epic / open-checklist
keep, refusal TTL and per-run cap); this leaf only schedules it, so a sweep
never waits on gh. A dry run spawns nothing.
"""
import json
import os
import subprocess
import sys
from pathlib import Path

STATE_KEY = "close_released"
INTERVAL_S = 3600        # one closer run per checkout per hour
FRESH_S = 3600           # the closer's evidence needs facts at most an hour old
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


def _spawn(root, home=None):
    log_dir = Path(home or os.path.expanduser("~")) / ".claude" / "close-released"
    log_dir.mkdir(parents=True, exist_ok=True)
    with open(log_dir / "watchdog.log", "a") as log:
        subprocess.Popen([sys.executable, str(REPO / "airuleset.py"), "close-released",
                          "--apply"], cwd=root, stdout=log, stderr=subprocess.STDOUT,
                         stdin=subprocess.DEVNULL, start_new_session=True)


def run_job(now, state, home=None, spawn=None, dry_run=False):
    """Schedule the closer for every fresh checkout due again. Returns the
    roots spawned (a dry run returns those it would spawn, spawning none)."""
    spawn = spawn or (lambda root: _spawn(root, home))
    last = state.setdefault(STATE_KEY, {})
    due = []
    for root in fresh_roots(now, home):
        stamp = last.get(root)
        if isinstance(stamp, (int, float)) and now - stamp < INTERVAL_S:
            continue
        due.append(root)
        if dry_run:
            continue
        try:
            spawn(root)
        except OSError as exc:   # a missing checkout: logged, retried next hour
            print("close-released job: %s: %s" % (root, exc))
        last[root] = now
    return due
