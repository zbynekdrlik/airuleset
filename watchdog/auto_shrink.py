"""#1434 — Job 57 `auto-shrink`: restart an idle oversized session through the
transcript shrink, and nothing else.

`airuleset.py session-shrink` (#1395) rewrites a transcript with Claude Code's
own compactor, but only for a session that is NOT running, so it never ran by
itself: the owner read `shrink <N>M` in the footer and had to exit, shrink and
`claude -c` by hand. This job does that for a session nobody is using.

Candidates = this account's `~/.claude/sessions/<pid>.json` records with
`kind: interactive`, the pid alive with the recorded start time, a tmux pane,
and a transcript `~/.claude/projects/*/<sid>.jsonl` (a regular file) of at
least `cli_session_shrink.DEFAULT_MIN_MIB` (the one footer threshold). Below it
there is no line. Every candidate gets ONE journal line per sweep,
`auto-shrink <pane> sid=<8> <N>MiB -> <decision>`, and every gate fails closed
(an unreadable input skips with its reason), cheapest first:

- `skip:pane-unseen` (the sweep's pane list lacks it), `skip:latched` (one
  restart per session per LATCH_S), `skip:failed-backup` (a `.failed.gz` is the
  tool's "a person must look" marker), `skip:owner-stop` (`owner_stop`);
- `skip:status-<x>`: the record is not `idle` (`busy` = a turn, also while it
  waits for a background agent; `shell` = a background Bash);
- `skip:no-bg-signal` / `skip:bg-tasks` / `skip:crons` from the #486 heartbeat
  of the last main Stop (`bg_tasks`, `crons`; a pending `/loop` wakeup leaves
  the record `idle`, so only `crons` shows it). No fields, a heartbeat older
  than the record's idle flip (minus HB_SLACK_S), or a task status outside
  DONE_TASK = no restart;
- `skip:goal-active` / `skip:goal-unknown`: the newest goal marker (the
  persisted `state["goal_mark"]` record plus the bytes after its offset, else
  the canonical seed scan). Claude Code's compactor keeps no goal row, so an
  active goal would be lost; nothing here ever arms or writes a goal (#1324);
- `skip:recent-input`: under IDLE_S since the transcript mtime, the record's
  `statusUpdatedAt` or tmux `#{session_activity}` (a client key or attach,
  never `send-keys`; unreadable = recent), plus `goal._recovery_recent_human`;
- `skip:thrash-held`, `skip:in-mode`, `skip:draft` (no bare `❯`),
  `skip:busy-waiting` (the Waiting line or an agent-strip row);
- `skip:foreign-launcher`: the process env carries `ANTHROPIC_BASE_URL` (the
  #1060 implementer window) or cannot be read;
- `skip:cwd-unresolved` / `skip:no-launcher`.

Then: the kill switch (`AIRULESET_AUTO_SHRINK` in OFF_VALUES, or the flag file
`~/.claude/watchdog-disable-auto-shrink`) journals `would restart -- disabled`;
a dry run `would restart -- dry-run`; otherwise the latch is stamped and the
pane respawned (`relaunch_pane`, `-c <cwd>`) into `cli_session_restart.py`,
which waits for the old process, shrinks, writes `~/.claude/auto-shrink/<sid>
.json` and resumes the session on its own id. The next sweep journals that
outcome once (`auto-shrink sid=<8> -> result:<what>`). Under pytest the job
acts only with an injected tmux runner AND home (#1318 rule): never real panes.
"""
import glob
import json
import os
import re
import shlex
import stat
import sys
from pathlib import Path

STATE_KEY = "auto_shrink"
LATCH_S = 24 * 3600            # one restart per session per day
PRUNE_S = 7 * 24 * 3600        # latch / outcome memory
IDLE_S = 30 * 60               # no input for this long
HB_SLACK_S = 300               # a Stop heartbeat may precede the idle flip
ENV = "AIRULESET_AUTO_SHRINK"
OFF_VALUES = ("0", "off", "false", "no")
FLAG_NAME = "watchdog-disable-auto-shrink"
OUTCOME_DIR = "auto-shrink"
LAUNCHER = "airuleset-claude-launch.sh"
DONE_TASK = ("completed", "failed", "killed", "stopped", "cancelled")
MIB = 1024 * 1024
REPO = Path(__file__).resolve().parent.parent
WRAPPER = REPO / "cli_session_restart.py"
REFUSED = "auto-shrink -> refused: under test"
_SID_RX = re.compile(r"^[0-9A-Za-z-]{8,64}$")
_PANE_RX = re.compile(r"^%\d+$")


def default_min_bytes():
    import cli_session_shrink as css
    return css.DEFAULT_MIN_MIB * css.MIB


def pane_shell(inner):
    """The respawn command: an interactive bash with no rc files gives `inner`
    its own foreground process group (tmux names the child as the pane's
    command), then the pane stays a login shell."""
    return "bash --norc --noprofile -ic " + shlex.quote(inner + "; exec bash -l")


def restart_command(sid, pid, start, tpath):
    argv = [sys.executable, str(WRAPPER), "--sid", sid, "--pid", str(pid),
            "--proc-start", str(start), "--transcript", tpath]
    return pane_shell(" ".join(shlex.quote(a) for a in argv))


def _read_json(path):
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _num(v):
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def _transcript(projects_dir, sid):
    """`(path, lstat)` of the ONE regular `<sid>.jsonl`, else None."""
    try:
        dirs = sorted(os.listdir(projects_dir))
    except OSError:
        return None
    hits = []
    for d in dirs:
        p = os.path.join(projects_dir, d, sid + ".jsonl")
        try:
            hits.append((p, os.lstat(p)))
        except OSError:
            continue
    if len(hits) != 1 or not stat.S_ISREG(hits[0][1].st_mode):
        return None
    return hits[0]


def candidates(home, projects_dir, min_bytes, proc_dir="/proc"):
    """The live interactive sessions in a tmux pane at or over the floor."""
    from cli_session_restart import same_process
    d = os.path.join(home, ".claude", "sessions")
    try:
        names = sorted(n for n in os.listdir(d) if n.endswith(".json"))
    except OSError:
        return []
    out = []
    for n in names:
        rec = _read_json(os.path.join(d, n))
        if not rec or rec.get("kind") != "interactive":
            continue
        sid, pid, tmux = rec.get("sessionId"), rec.get("pid"), rec.get("tmux")
        start = rec.get("procStart")
        pane = tmux.rsplit(".", 1)[-1] if isinstance(tmux, str) else ""
        if not (isinstance(sid, str) and _SID_RX.match(sid) and _PANE_RX.match(pane)
                and isinstance(pid, int) and not isinstance(pid, bool)
                and isinstance(start, (str, int)) and same_process(pid, start, proc_dir)):
            continue
        found = _transcript(projects_dir, sid)
        if found and found[1].st_size >= min_bytes:
            out.append({"rec": rec, "sid": sid, "pid": pid, "start": str(start),
                        "pane": pane, "tpath": found[0], "st": found[1]})
    return out


def _background(sid, rec, now, status_dir):
    """The heartbeat gate: "" or the skip reason."""
    from watchdog import session_status
    st = session_status.read_status(sid=sid, base_dir=status_dir, now=now,
                                    on_warn=lambda _msg: None)
    data, flip = st.data, _num(rec.get("statusUpdatedAt"))
    crons = data.get("crons") if isinstance(data, dict) else None
    if (not isinstance(data, dict) or data.get("kind") != "main"
            or not isinstance(data.get("bg_tasks"), list)
            or not isinstance(crons, int) or isinstance(crons, bool) or crons < 0
            or flip is None or st.age_s is None
            or now - st.age_s < flip / 1000.0 - HB_SLACK_S):
        return "skip:no-bg-signal"
    if any(not isinstance(t, dict) or t.get("status") not in DONE_TASK
           for t in data["bg_tasks"]):
        return "skip:bg-tasks"
    return "skip:crons" if crons else ""


def _goal(sid, tpath, state):
    """The goal gate: "" or the skip reason. Reads, never writes, the record."""
    from watchdog import goal as wgoal
    from watchdog import goal_scan
    rec = (state.get("goal_mark") or {}).get(sid)
    if (isinstance(rec, dict) and rec.get("pv") == wgoal._GOAL_MARK_PARSER_VERSION
            and isinstance(rec.get("off"), int)):
        _off, new = goal_scan.scan_goal_markers(tpath, off=rec["off"])
        mark = new if new is not None else rec.get("mark")
    else:
        _off, mark, seeded = goal_scan.seed_goal_marker(tpath)
        if seeded == "unknown-past-cap":
            return "skip:goal-unknown"
    return "skip:goal-active" if isinstance(mark, dict) and mark.get("state") == "set" else ""


def _recent_input(c, now, run):
    from watchdog import goal as wgoal
    flip = _num(c["rec"].get("statusUpdatedAt"))
    for ts in (c["st"].st_mtime, flip / 1000.0 if flip is not None else None):
        if ts is None or abs(now - ts) < IDLE_S:
            return True
    out = (run(["tmux", "display-message", "-p", "-t", c["pane"], "#{session_activity}"])
           or "").strip()
    if not out.isdigit() or abs(now - int(out)) < IDLE_S:
        return True
    return bool(wgoal._recovery_recent_human(c["sid"], c["rec"].get("cwd"), c["tpath"], now,
                                             pid=c["pane"], run=run))


def _foreign(pid, proc_dir):
    try:
        with open(os.path.join(proc_dir, str(pid), "environ"), "rb") as fh:
            env = fh.read()
    except OSError:
        return True
    return any(e.startswith(b"ANTHROPIC_BASE_URL=") for e in env.split(b"\0"))


def _cwd(c):
    import cli_session_shrink as css
    try:
        cwd = css.recorded_cwd(c["tpath"])
    except Exception:          # noqa: BLE001 -- unreadable = unresolved (skip)
        return None
    return cwd if cwd and cwd == c["rec"].get("cwd") and os.path.isdir(cwd) else None


def _decide(c, now, book, state, seen, run, home, status_dir, proc_dir):
    """`(reason, cwd)`: reason "" when every gate passes."""
    import watchdog
    from watchdog import owner_stop, thrash
    sid, pane, rec = c["sid"], c["pane"], c["rec"]
    latch = _num((book.get(sid) or {}).get("ts")) if isinstance(book.get(sid), dict) else None
    status = rec.get("status")
    if pane not in seen:
        return "skip:pane-unseen", None
    if latch is not None and now - latch < LATCH_S:
        return "skip:latched", None
    if glob.glob(glob.escape(c["tpath"]) + ".shrink-*.failed.gz"):
        return "skip:failed-backup", None
    if owner_stop.pane_latch(pane):
        return "skip:owner-stop", None
    if status != "idle":
        return "skip:status-%s" % (re.sub(r"[^a-z_-]", "", str(status or "")) or "none"), None
    why = _background(sid, rec, now, status_dir) or _goal(sid, c["tpath"], state)
    if why:
        return why, None
    if _recent_input(c, now, run):
        return "skip:recent-input", None
    if thrash.held(c["tpath"]):
        return "skip:thrash-held", None
    if (run(["tmux", "display-message", "-p", "-t", pane, "#{pane_in_mode}"]) or "").strip() != "0":
        return "skip:in-mode", None
    captured = watchdog.capture_pane(pane, run)
    if not watchdog.pane_at_idle_prompt(captured):
        return "skip:draft", None
    if watchdog._pane_has_bg_agent(captured):
        return "skip:busy-waiting", None
    if _foreign(c["pid"], proc_dir):
        return "skip:foreign-launcher", None
    cwd = _cwd(c)
    if not cwd:
        return "skip:cwd-unresolved", None
    if not os.access(os.path.join(home, ".claude", LAUNCHER), os.X_OK):
        return "skip:no-launcher", None
    return "", cwd


def _describe(out):
    result = out.get("result") if out.get("result") in (
        "shrunk", "untouched", "refused", "restored", "error") else "unknown"
    if result == "shrunk":
        before, after = _num(out.get("before")), _num(out.get("after"))
        if before is not None and after is not None:
            return "shrunk %.1fMiB->%.1fMiB" % (before / MIB, after / MIB)
    return ("%s %s" % (result, str(out.get("why") or "")[:300])).rstrip()


def _journal_outcomes(now, book, home):
    """One line per wrapper outcome not journalled yet (`seen` = its ts)."""
    d = os.path.join(home, ".claude", OUTCOME_DIR)
    try:
        names = sorted(n for n in os.listdir(d) if n.endswith(".json"))
    except OSError:
        return []
    logs = []
    for n in names:
        sid, out = n[:-len(".json")], _read_json(os.path.join(d, n))
        ts = _num(out.get("ts")) if out else None
        if ts is None or now - ts > PRUNE_S or not _SID_RX.match(sid):
            continue
        entry = book.get(sid) if isinstance(book.get(sid), dict) else {}
        if entry.get("seen") == ts:
            continue
        logs.append("auto-shrink sid=%s -> result:%s" % (sid[:8], _describe(out)))
        book[sid] = dict(entry, seen=ts)
    return logs


def _prune(now, book):
    for sid in list(book):
        e = book[sid]
        stamps = [v for v in (_num(e.get("ts")), _num(e.get("seen"))) if v is not None] \
            if isinstance(e, dict) else []
        if not stamps or now - max(stamps) > PRUNE_S:
            del book[sid]


def disabled(home):
    return (os.environ.get(ENV, "").strip().lower() in OFF_VALUES
            or os.path.exists(os.path.join(home, ".claude", FLAG_NAME)))


def run_job(now, state, panes, *, run=None, home=None, projects_dir=None, status_dir=None,
            dry_run=False, proc_dir="/proc", min_bytes=None):
    """Job 57. Returns the journal lines; a dry run changes no state."""
    from watchdog.disk_guard_escalation import running_under_pytest
    if running_under_pytest() and (run is None or home is None):
        return [REFUSED]
    import watchdog
    run = run or watchdog._default_run
    home = home or os.path.expanduser("~")
    projects_dir = projects_dir or os.path.join(home, ".claude", "projects")
    min_bytes = default_min_bytes() if min_bytes is None else min_bytes
    book = dict(state.get(STATE_KEY) or {}) if dry_run else state.setdefault(STATE_KEY, {})
    logs = _journal_outcomes(now, book, home)
    _prune(now, book)
    off, seen, restarted = disabled(home), {p for p, _cwd in panes or ()}, set()
    for c in candidates(home, projects_dir, min_bytes, proc_dir):
        head = "auto-shrink %s sid=%s %dMiB" % (c["pane"], c["sid"][:8], c["st"].st_size // MIB)
        try:
            why, cwd = ("skip:pane-restarted", None) if c["pane"] in restarted else _decide(
                c, now, book, state, seen, run, home, status_dir, proc_dir)
        except Exception as e:  # noqa: BLE001 -- one candidate's error skips only it
            why, cwd = "skip:error %s" % type(e).__name__, None
        if why:
            logs.append("%s -> %s" % (head, why))
        elif off or dry_run:
            logs.append("%s -> would restart -- %s" % (head, "disabled" if off else "dry-run"))
        else:
            book[c["sid"]] = dict(book.get(c["sid"]) or {}, ts=now)
            restarted.add(c["pane"])
            ok = watchdog.relaunch_pane(c["pane"], run, cwd=cwd, launcher=restart_command(
                c["sid"], c["pid"], c["start"], c["tpath"]))
            logs.append("%s -> %s" % (head, "restart (cwd %s)" % cwd if ok else "restart FAILED"))
    return logs
