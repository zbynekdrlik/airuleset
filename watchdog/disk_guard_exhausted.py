"""#1451 — a drain exhausted three times in a row reaches a session as a ticket.

david3@subdev (7.12.2026): ``drain_exhausted_streak`` 12 and ``quota_drain`` 99 -> 99.
The guard knew for 12 runs that it freed nothing; only the owner's footer badge showed
it (#1137 made the SEVERE line journal-only), and the owner found the gap two days
later. The gap is always a byte class no rung reclaims, so the fix belongs in airuleset.

Two halves, one record format:

* BOX (watchdog Job 40, every account): ``disk_guard_post._record_exhausted`` calls
  :func:`write_record` after each real drain. While ``drain_exhausted_streak`` >=
  ``STREAK_MIN`` it writes ``~/.claude/disk-guard/exhausted.json``: streak, fs and quota
  %, the rungs that had to skip, and the home's top directories (:func:`top_dirs`, a
  bounded ``du -x -d 2``, refreshed at most every ``DU_REFRESH_S``). A drain that is no
  longer exhausted removes it.
* CONTROLLER (watchdog Job 16, the hourly fleet fetch): the fetch's ONE ssh command per
  account also prints the record after ``SECTION_MARKER`` (no new ssh, fail2ban-safe);
  :func:`escalate_fleet` groups fresh records by box and, at most once per box per UTC
  day, comments on the open ``disk-guard: drain exhausted on <box>`` airuleset ticket or
  creates it. The controller's gh is the only one that can write airuleset for every
  box (a stream's App token reaches only odoo-erp), and airuleset is where a rung is
  added or fixed. A failed gh call is retried on the next run. Stdlib only.
"""
import datetime
import json
import os
import subprocess

RECORD_NAME = "exhausted.json"
STREAK_MIN = 3
DU_REFRESH_S = 6 * 3600
DU_TIMEOUT_S = 25
TOP_N = 8
FRESH_S = 6 * 3600                  # an older record is a box whose drain stopped
REPO = "zbynekdrlik/airuleset"
TITLE = "disk-guard: drain exhausted on %s"
SECTION_MARKER = "===AIRULESET-FLEET-DISK==="
REMOTE_CMD = ("echo '" + SECTION_MARKER + "'; "
              "cat ~/.claude/disk-guard/" + RECORD_NAME + " 2>/dev/null || true")
STATE_KEY = "disk_exhausted_day"
MAX_SKIPPED = 10


def _path(home):
    return os.path.join(str(home), ".claude", "disk-guard", RECORD_NAME)


def _same(a, b):
    try:
        return os.path.realpath(str(a)) == os.path.realpath(str(b))
    except (OSError, ValueError):
        return True


def read_record(home):
    """The box's record, or None (absent, unreadable, not an object)."""
    try:
        with open(_path(home), encoding="utf-8") as f:
            rec = json.load(f)
    except (OSError, ValueError):
        return None
    return rec if isinstance(rec, dict) else None


def local_record():
    """The controller's own record for Job 16; None under pytest (never the real home)."""
    from watchdog.disk_guard_escalation import running_under_pytest
    return None if running_under_pytest() else read_record(os.path.expanduser("~"))


def top_dirs(home, run=None):
    """The home's largest directories, depth <= 2, one filesystem: ``[{path, bytes}]``,
    largest first, the home itself left out. ``[]`` when ``du`` fails or times out."""
    run = run or subprocess.run
    try:
        r = run(["du", "-x", "-k", "-d", "2", "--", str(home)], capture_output=True,
                text=True, timeout=DU_TIMEOUT_S)
    except (OSError, subprocess.SubprocessError):
        return []
    rows = []
    for line in (r.stdout or "").splitlines():
        kib, _, path = line.partition("\t")
        if kib.strip().isdigit() and path and path.rstrip("/") != str(home).rstrip("/"):
            rows.append({"path": path, "bytes": int(kib) * 1024})
    rows.sort(key=lambda r: r["bytes"], reverse=True)
    return rows[:TOP_N]


def write_record(home, now, post, status, du_fn=None):
    """Write (streak >= STREAK_MIN) or remove (streak 0) the record. Best-effort; a
    test never writes into, or walks, the real home."""
    from watchdog.disk_guard_escalation import running_under_pytest
    import pwd
    if running_under_pytest() and any(_same(home, h) for h in (
            os.path.expanduser("~"), pwd.getpwuid(os.getuid()).pw_dir)):
        return
    streak = post.get("drain_exhausted_streak") or 0
    path = _path(home)
    try:
        if streak < STREAK_MIN:
            if streak == 0 and os.path.exists(path):
                os.unlink(path)
            return
        prev = read_record(home) or {}
        consumers, cts = prev.get("consumers"), prev.get("consumers_ts")
        if not isinstance(cts, (int, float)) or not 0 <= now - cts < DU_REFRESH_S:
            consumers, cts = (du_fn or top_dirs)(str(home)), now
        rec = {"ts": now, "streak": streak, "worst_pct": post.get("worst_pct"),
               "quota_pct": status.get("quota_pct"),
               "user": os.path.basename(os.path.normpath(str(home))),
               "skipped_rungs": (status.get("drain_skipped_rungs") or [])[:MAX_SKIPPED],
               "consumers": consumers, "consumers_ts": cts}
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(rec, f)
        os.replace(tmp, path)
    except OSError as e:
        from watchdog import disk_guard as dg
        dg._dbg("exhausted record write: %r" % e)


def split_section(text):
    """``(text before the marker, the record or None)`` of one fleet ssh reply part."""
    head, sep, tail = (text or "").partition(SECTION_MARKER)
    if not sep:
        return head, None
    try:
        rec = json.loads(tail.strip())
    except ValueError:
        return head, None
    return head, rec if isinstance(rec, dict) else None


def default_gh(argv):
    """``(rc, stdout)`` of ``gh <argv>``. Refuses under pytest: a test never files."""
    from watchdog.disk_guard_escalation import running_under_pytest
    if running_under_pytest():
        raise RuntimeError("default_gh refused under pytest — inject gh_fn")
    try:
        r = subprocess.run(["gh"] + list(argv), capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError) as e:
        return 1, str(e)
    return r.returncode, r.stdout or ""


def _human(n):
    for unit in ("B", "K", "M", "G"):
        if abs(n) < 1024:
            return "%.0f%s" % (n, unit)
        n /= 1024.0
    return "%.1fT" % n


def _body(box, recs, now):
    day = datetime.datetime.fromtimestamp(now, datetime.timezone.utc).strftime("%Y-%m-%d")
    lines = ["<!-- disk-guard-exhausted:%s -->" % box,
             "%s — the disk guard on `%s` freed nothing it may delete for %d+ drains in a "
             "row. Some byte class there has no rung, or a rung's gate never opens."
             % (day, box, STREAK_MIN), ""]
    for name, rec in sorted(recs.items()):
        lines.append("**%s** — streak %s, disk %s %%, quota %s %%" % (
            name, rec.get("streak"), rec.get("worst_pct"), rec.get("quota_pct")))
        for c in rec.get("consumers") or []:
            if isinstance(c, dict):
                lines.append("- `%s` %s" % (c.get("path"), _human(c.get("bytes") or 0)))
        for r in rec.get("skipped_rungs") or []:
            if isinstance(r, dict):
                lines.append("- skipped %s `%s`: %s" % (r.get("rung") or r.get("cls"),
                                                       r.get("path"), r.get("reason")))
        lines.append("")
    lines += ["Impact: `%s` keeps filling; at 95 %% every session on it stops writing." % box,
              "",
              "Filed by watchdog Job 16 on the controller (#1451); one ticket per box, a "
              "comment per day while it stays exhausted. Close it once the missing rung "
              "or gate is fixed."]
    return "\n".join(lines)


def _open_ticket(gh, title):
    rc, out = gh(["issue", "list", "-R", REPO, "--state", "open", "--search",
                  'in:title "%s"' % title, "--json", "number,title", "--limit", "20"])
    if rc != 0:
        return None, False
    try:
        rows = json.loads(out or "[]")
    except ValueError:
        return None, False
    nums = [r.get("number") for r in rows if isinstance(r, dict) and r.get("title") == title]
    return (nums[0] if nums else None), True


def escalate_fleet(now, state, records, gh_fn=None, dry_run=False):
    """File or comment ONE airuleset ticket per box whose accounts report a fresh record
    with streak >= STREAK_MIN; at most once per box per UTC day. Returns log lines."""
    by_box = {}
    for name, rec in (records or {}).items():
        if (isinstance(rec, dict) and isinstance(rec.get("streak"), int)
                and rec["streak"] >= STREAK_MIN and isinstance(rec.get("ts"), (int, float))
                and 0 <= now - rec["ts"] < FRESH_S):
            by_box.setdefault(str(name).split("@")[-1], {})[name] = rec
    if not by_box:
        return []
    day = datetime.datetime.fromtimestamp(now, datetime.timezone.utc).strftime("%Y-%m-%d")
    done = state.get(STATE_KEY) if isinstance(state.get(STATE_KEY), dict) else {}
    gh = gh_fn or default_gh
    logs = []
    for box, recs in sorted(by_box.items()):
        if done.get(box) == day:
            continue
        title = TITLE % box
        if dry_run:
            logs.append("[dry-run] disk-exhausted %s: would file/comment %r" % (box, title))
            continue
        try:
            num, ok = _open_ticket(gh, title)
            if not ok:
                logs.append("disk-exhausted %s: gh issue list failed — retry next run" % box)
                continue
            body = _body(box, recs, now)
            argv = (["issue", "comment", str(num), "-R", REPO, "--body", body] if num
                    else ["issue", "create", "-R", REPO, "--title", title, "--body", body])
            rc, out = gh(argv)
        except Exception as e:      # airuleset:script-ok one box never breaks Job 16
            logs.append("disk-exhausted %s: %r — retry next run" % (box, e))
            continue
        if rc != 0:
            logs.append("disk-exhausted %s: gh %s failed — retry next run" % (box, argv[1]))
            continue
        done[box] = day
        state[STATE_KEY] = done
        logs.append("disk-exhausted %s: %s %s" % (
            box, "commented #%s" % num if num else "filed", (out or "").strip()))
    return logs


def from_fleet(now, state, host_rows, escalate_fn=None, local_fn=None):
    """Job 16's hand-off: the fetched rows' ``disk`` records plus this box's own go to
    ``escalate_fn`` (default :func:`escalate_fleet`). Never raises: the hour's burn
    row is already written."""
    disk = {n: r["disk"] for n, r in (host_rows or {}).items()
            if isinstance(r, dict) and isinstance(r.get("disk"), dict)}
    try:
        local = (local_fn or local_record)()
        if local:
            disk[os.uname().nodename] = local
        return (escalate_fn or escalate_fleet)(now, state, disk)
    except Exception as e:      # airuleset:script-ok one bad record never breaks Job 16
        return ["disk-exhausted escalation error: %r" % (e,)]
