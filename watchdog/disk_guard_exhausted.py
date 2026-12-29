"""#1451 — a drain exhausted three times in a row reaches a session as a ticket.

david3@subdev (7.12.2026): ``drain_exhausted_streak`` 12 and ``quota_drain`` 99 -> 99.
The guard knew for 12 runs that it freed nothing; only the owner's footer badge showed
it (#1137 made the SEVERE line journal-only), and the owner found the gap two days
later. The gap is always a byte class no rung reclaims, so the fix belongs in airuleset.

Two halves, one record format:

* BOX (watchdog Job 40, every account): ``disk_guard_post._record_exhausted`` calls
  :func:`write_record` after each real drain. It keeps ``~/.claude/disk-guard/
  exhausted.json`` while the fs streak (``drain_exhausted_streak``) or the QUOTA streak
  (this poll's ``quota_drain`` won no room: david3's 99 -> 99 with the disk at 69 %) is
  above 0: both streaks, fs and quota %, how many skips per rung, and once a streak
  reaches ``STREAK_MIN`` the home's top-level directories (:func:`top_dirs`, ``du -x
  -d 1``, timeout capped by the poll's budget, refreshed at most every ``DU_REFRESH_S``;
  a failed walk keeps the last list). Both streaks at 0 remove it.
* CONTROLLER (watchdog Job 16, the hourly fleet fetch): the fetch's ONE ssh command per
  account also prints the record after ``SECTION_MARKER`` (no new ssh, fail2ban-safe);
  :func:`escalate_fleet` groups fresh records by box and, once per box and UTC day (again
  when a disk at AGAIN_PCT is AGAIN_POINTS fuller than at the last word, #1611), comments on
  the open ``disk-guard: drain exhausted on <box>`` airuleset ticket or creates it. The controller's gh is the only one that can write airuleset for every
  box (a stream's App token reaches only odoo-erp), and airuleset is where a rung is
  added or fixed. airuleset is a PUBLIC repo: the body names only home-relative
  top-level dirs (``~/tmp``) and rung names, never a deeper path. The open ticket is
  found by a plain listing (no search index lag, so a killed sweep cannot file a twin).
  A failed gh call is retried on the next run. Stdlib only.
"""
import datetime
import json
import os
import subprocess

RECORD_NAME = "exhausted.json"
STREAK_MIN = 3
DU_REFRESH_S = 6 * 3600
DU_TIMEOUT_S = 25
DU_MIN_S = 3                        # less poll budget left than this = no walk now
TOP_N = 8
FRESH_S = 6 * 3600                  # an older record is a box whose drain stopped
REPO = "zbynekdrlik/airuleset"
TITLE = "disk-guard: drain exhausted on %s"
SECTION_MARKER = "===AIRULESET-FLEET-DISK==="
REMOTE_CMD = ("echo '" + SECTION_MARKER + "'; "
              "cat ~/.claude/disk-guard/" + RECORD_NAME + " 2>/dev/null || true")
STATE_KEY = "disk_exhausted_day"     # {box: [UTC day, disk %]}
AGAIN_PCT, AGAIN_POINTS, DRAINED_PCT = 90, 3, 85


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


def top_dirs(home, run=None, timeout=DU_TIMEOUT_S):
    """The home's largest top-level entries, one filesystem, as home-relative names:
    ``[{path: "~/tmp", bytes}]``, largest first. None when ``du`` fails or times out
    (a partial walk is no answer; ``du`` exits 1 on an unreadable subdir, its totals
    still count)."""
    run = run or subprocess.run
    try:
        r = run(["du", "-x", "-k", "-d", "1", "--", str(home)], capture_output=True,
                text=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError):
        return None
    if r.returncode not in (0, 1):
        return None
    base = str(home).rstrip("/") + "/"
    rows = []
    for line in (r.stdout or "").splitlines():
        kib, _, path = line.partition("\t")
        if kib.strip().isdigit() and path.startswith(base) and "/" not in path[len(base):]:
            rows.append({"path": "~/" + path[len(base):], "bytes": int(kib) * 1024})
    rows.sort(key=lambda r: r["bytes"], reverse=True)
    return rows[:TOP_N]


def _quota_streak(now, status, prev):
    """+1 when THIS poll's quota pass (``quota_drain`` stamped ``now``) won no room,
    0 when it won room or no quota pass ran (no quota pressure)."""
    qd = status.get("quota_drain")
    if not (isinstance(qd, dict) and qd.get("ts") == now and not qd.get("dry_run")
            and not qd.get("cut_short")):
        return 0
    before, after = qd.get("before_room_mb"), qd.get("after_room_mb")
    if not all(isinstance(v, (int, float)) for v in (before, after)) or after > before:
        return 0
    last = prev.get("quota_streak")
    return (last if isinstance(last, int) else 0) + 1


def _rung_counts(skipped):
    """``{rung: skips}``: the rung names only (their paths stay on the box)."""
    out = {}
    for r in skipped or []:
        if isinstance(r, dict):
            name = str(r.get("rung") or r.get("cls") or "?")
            out[name] = out.get(name, 0) + 1
    return out


def write_record(home, now, post, status, du_fn=None, du_budget_s=None):
    """Keep the record while either streak is above 0, remove it at 0/0 (see the
    module doc). Best-effort; a test never writes into, or walks, the real home."""
    if _real_home_under_pytest(home):
        return
    streak = post.get("drain_exhausted_streak") or 0
    path = _path(home)
    try:
        prev = read_record(home) or {}
        q_streak = _quota_streak(now, status, prev)
        vol = prev.get("volume") if _vol_streak(prev, now) else None    # #1393: kept while fresh
        if not streak and not q_streak and not vol:
            if os.path.exists(path):
                os.unlink(path)
            return
        consumers, cts = prev.get("consumers"), prev.get("consumers_ts")
        timeout = DU_TIMEOUT_S if du_budget_s is None else min(DU_TIMEOUT_S, du_budget_s)
        stale = not isinstance(cts, (int, float)) or not 0 <= now - cts < DU_REFRESH_S
        if max(streak, q_streak) >= STREAK_MIN and stale and timeout >= DU_MIN_S:
            walked = (du_fn or top_dirs)(str(home), timeout=timeout)
            if walked is not None:
                consumers, cts = walked, now
        rec = {"ts": now, "streak": streak, "quota_streak": q_streak,
               "worst_pct": post.get("worst_pct"), "quota_pct": status.get("quota_pct"),
               "user": os.path.basename(os.path.normpath(str(home))),
               "skipped_rungs": _rung_counts(status.get("drain_skipped_rungs")),
               "consumers": consumers, "consumers_ts": cts}
        if vol:
            rec["volume"] = vol
        _write(path, rec)
    except OSError as e:
        from watchdog import disk_guard as dg
        dg._dbg("exhausted record write: %r" % e)


def _real_home_under_pytest(home):
    """A test never writes into, or walks, the real home."""
    from watchdog.disk_guard_escalation import running_under_pytest
    import pwd
    return running_under_pytest() and any(_same(home, h) for h in (
        os.path.expanduser("~"), pwd.getpwuid(os.getuid()).pw_dir))


def _write(path, rec):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(rec, f)
    os.replace(tmp, path)


def _vol_streak(rec, now=None):
    """The ``volume`` entry's streak; 0 when absent, malformed, or (with ``now``)
    older than FRESH_S, so a volume no pass refreshes any more never keeps the
    record alive."""
    v = rec.get("volume")
    s = v.get("streak") if isinstance(v, dict) else None
    if not isinstance(s, int) or isinstance(s, bool):
        return 0
    ts = v.get("ts")
    if now is not None and not (isinstance(ts, (int, float)) and 0 <= now - ts < FRESH_S):
        return 0
    return s


def _num(x):
    return "%d" % x if isinstance(x, (int, float)) and not isinstance(x, bool) else "?"


def record_volume(home, now, vol):
    """#1393: the data volume's exhaustion streak rides in the same record as its
    own ``volume`` entry (``name``, ``pct``, ``streak``, its own ``ts``), written by
    the volume pass (``disk_guard_volume``); :func:`write_record` keeps it. A
    streak of 0 drops the entry, and the record with it when no root streak is
    left. Best-effort."""
    if _real_home_under_pytest(home):
        return
    path = _path(home)
    try:
        rec = read_record(home) or {"streak": 0, "quota_streak": 0,
                                    "user": os.path.basename(os.path.normpath(str(home)))}
        streak = vol.get("drain_exhausted_streak") or 0
        if streak:
            rec["volume"] = {"name": vol.get("name"), "pct": vol.get("worst_pct"),
                             "streak": streak, "ts": now}
        else:
            rec.pop("volume", None)
        if not streak and not _worst_streak(rec):
            if os.path.exists(path):
                os.unlink(path)
            return
        _write(path, rec)
    except OSError as e:
        from watchdog import disk_guard as dg
        dg._dbg("exhausted record (volume) write: %r" % e)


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
        lines.append("**%s** — fs streak %s, quota streak %s, disk %s %%, quota %s %%" % (
            name, _num(rec.get("streak")), _num(rec.get("quota_streak")),
            _num(rec.get("worst_pct")), _num(rec.get("quota_pct"))))
        vname = (rec.get("volume") or {}).get("name") if _vol_streak(rec) else None
        if isinstance(vname, str) and _safe_name("~/" + vname):     # #1393
            lines.append("- data volume `%s` %s %%, session-scratch age-out exhausted %s×"
                         % (vname, _num(rec["volume"].get("pct")), _vol_streak(rec)))
        for c in rec.get("consumers") or []:
            if isinstance(c, dict) and _safe_name(c.get("path")):
                lines.append("- `%s` %s" % (c["path"], _human(c.get("bytes") or 0)))
        skipped = rec.get("skipped_rungs")
        if isinstance(skipped, dict) and skipped:
            lines.append("- skipped: " + ", ".join(
                "%s x%s" % (k, v) for k, v in sorted(skipped.items())
                if isinstance(v, int) and _safe_name("~/" + str(k))))
        lines.append("")
    lines += ["Impact: `%s` keeps filling; at 95 %% every session on it stops writing." % box,
              "",
              "Filed by watchdog Job 16 on the controller (#1451); one ticket per box, a "
              "comment per day while it stays exhausted, more while it still fills. Close it once the missing rung "
              "or gate is fixed."]
    return "\n".join(lines)


def _safe_name(path):
    """A ``~/<one name>`` with nothing deeper: what a public ticket may show."""
    return (isinstance(path, str) and path.startswith("~/") and "/" not in path[2:]
            and len(path) <= 80 and path.isprintable() and "`" not in path)


def _open_ticket(gh, title):
    """The open ticket's number by exact title from a plain listing (consistent at once,
    unlike the search index), or None; ``(number, listed ok)``."""
    rc, out = gh(["issue", "list", "-R", REPO, "--state", "open", "--json",
                  "number,title", "--limit", "1000"])
    if rc != 0:
        return None, False
    try:
        rows = json.loads(out or "[]")
    except ValueError:
        return None, False
    nums = [r.get("number") for r in rows if isinstance(r, dict) and r.get("title") == title]
    return (nums[0] if nums else None), True


def _worst_streak(rec):
    return max([v for v in (rec.get("streak"), rec.get("quota_streak"))
                if isinstance(v, int) and not isinstance(v, bool)] or [0])


def _fresh_streak(rec, now):
    """The record's worst streak whose own ``ts`` is fresh: the root streaks by the
    record's ``ts``, the #1393 volume streak by the ``volume`` entry's."""
    def fresh(ts):
        return isinstance(ts, (int, float)) and 0 <= now - ts < FRESH_S
    vol = rec.get("volume") if isinstance(rec.get("volume"), dict) else {}
    return max(_worst_streak(rec) if fresh(rec.get("ts")) else 0,
               _vol_streak(rec) if fresh(vol.get("ts")) else 0)


def _is_pct(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def escalate_fleet(now, state, records, gh_fn=None, dry_run=False):
    """File or comment ONE airuleset ticket per box whose accounts report a fresh record
    with streak >= STREAK_MIN: once per box and UTC day, and again while the disk still
    fills. Returns log lines."""
    by_box = {}
    for name, rec in (records or {}).items():
        if isinstance(rec, dict) and _fresh_streak(rec, now) >= STREAK_MIN:
            by_box.setdefault(str(name).split("@")[-1], {})[name] = rec
    if not by_box:
        return []
    day = datetime.datetime.fromtimestamp(now, datetime.timezone.utc).strftime("%Y-%m-%d")
    done = state.get(STATE_KEY) if isinstance(state.get(STATE_KEY), dict) else {}
    gh = gh_fn or default_gh
    logs = []
    for box, recs in sorted(by_box.items()):
        last = done.get(box)
        said, at = last if isinstance(last, list) and len(last) == 2 and _is_pct(last[1]) else (last, 0)
        full = max((r["worst_pct"] for r in recs.values()
                    if _is_pct(r.get("worst_pct")) and now - (r.get("ts") or 0) <= FRESH_S), default=0)
        if said == day and full < max(AGAIN_PCT, at + AGAIN_POINTS):
            if full < DRAINED_PCT and not dry_run:      # it was cleaned: the next rise is news again
                done[box] = [day, full]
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
        done[box] = [day, full]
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
