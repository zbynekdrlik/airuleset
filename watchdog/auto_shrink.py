"""#1434 — Job 57 `auto-shrink`: restart an idle session with an oversized
transcript through `airuleset.py session-shrink`, which works only on a session
that is not running.

It restarts only on the accounts in RESTART_ACCOUNTS. Everywhere else it reports
which session it would restart and why. `AIRULESET_AUTO_SHRINK=0` or the flag
file `~/.claude/watchdog-disable-auto-shrink` turns it off completely.

A candidate is a live interactive session of this account in a tmux pane
(`~/.claude/sessions/<pid>.json`) with a transcript of at least the
session-shrink floor. Each candidate gets one journal line per sweep,
`auto-shrink <pane> sid=<8> <N>MiB -> <decision>`. `_decide` holds the gates,
cheap ones first, and `_instant` reads the pane, the record, the process and the
transcript again right before the respawn. An input that cannot be read skips.
Four gates need a reason:

- goal: Claude Code's compactor keeps no goal row, so an active goal would be
  lost. Nothing here arms or writes a goal (#1324).
- background work comes from the heartbeat of the last main Stop (#486), because
  a pending `/loop` wakeup leaves the session record `idle`. A user row newer
  than that Stop means a turn ended without one, so the heartbeat is outdated.
- launcher and model: the session comes back through
  `airuleset-claude-launch.sh new --resume <sid>`, so only a session with that
  command line and that launcher's model is restarted.
- in use: the shrink refuses a session that is also open elsewhere, and its pane
  would stay empty, so the same check runs before the pane is touched.

The pane is respawned into `cli_session_restart.py`, which waits for the old
process, shrinks, writes `~/.claude/auto-shrink/<sid>.json` and resumes the same
session. The job writes `issued` there first, so a restart always leaves an
outcome. The next sweep journals it once. A session is restarted at most once
per LATCH_S, and after an outcome only when its transcript has grown by
RETRY_GROWTH. There is one restart per sweep and one shrink per box. Under
pytest the job acts only with an injected tmux runner and home (#1318).
"""
import fnmatch
import glob
import json
import os
import pwd
import re
import shlex
import shutil
import socket
import stat
import sys
from pathlib import Path

# "<user>@<hostname>" of the accounts where sessions are really restarted
RESTART_ACCOUNTS = ()
STATE_KEY = "auto_shrink"
LATCH_S = 24 * 3600            # one restart per session per day
PRUNE_S = 7 * 24 * 3600        # latch / outcome memory
RETRY_GROWTH = 1.5             # transcript growth that lifts an outcome's hold
IDLE_S = 30 * 60               # no input for this long
HB_SLACK_S = 300               # a Stop heartbeat may precede the idle flip
GRACE_S = 10                   # for the old process, when no wrapper waits for it
UNSTARTED_S = 600              # an `issued` restart this old never started
MIN_BUDGET_S = 20              # registry min_budget: a whole-transcript goal scan
USER_BLOCK = 4 * 1024 * 1024   # backward scan for the newest rows
USER_CAP = 32 * 1024 * 1024
ENV = "AIRULESET_AUTO_SHRINK"
OFF_VALUES = ("0", "off", "false", "no")
FLAG_NAME = "watchdog-disable-auto-shrink"
OUTCOME_DIR = "auto-shrink"
LAUNCHER = "airuleset-claude-launch.sh"
SKIP_PERMS = "--dangerously-skip-permissions"
# the launcher's other options: None = takes no value, "" = any value
LAUNCH_FLAGS = {"-c": None, "--continue": None, "--model": "", "-r": "", "--resume": "",
                "--allowedTools": "Grep,Glob", "--channels": "plugin:peer@airuleset"}
RESULTS = ("shrunk", "untouched", "refused", "restored", "error", "limit", "busy")
PASSING = ("limit", "busy")    # over by itself: only the latch holds the session
DONE_TASK = ("completed", "failed", "killed", "stopped", "cancelled")
MIB = 1024 * 1024
REPO = Path(__file__).resolve().parent.parent
WRAPPER = REPO / "cli_session_restart.py"
REFUSED = "auto-shrink -> refused: under test"
_SID_RX = re.compile(r"^[0-9A-Za-z-]{8,64}$")
_PANE_RX = re.compile(r"^%\d+$")
_MODEL_RX = re.compile(r"^\s*(?:(\S+)\)\s+)?_model='([^']+)'", re.M)


def default_min_bytes():
    import cli_session_shrink as css
    return css.DEFAULT_MIN_MIB * css.MIB


def account():
    return "%s@%s" % (pwd.getpwuid(os.geteuid()).pw_name, socket.gethostname())


def pane_shell(inner):
    """The respawn command: a login shell, so the session gets the exports of the
    account's profile, and an interactive one, so `inner` has its own foreground
    process group (tmux names it as the pane's command)."""
    return "bash -lic " + shlex.quote(inner + "; exec bash -l")


def restart_command(home, sid, pid, start, tpath):
    """The wrapper, its `--recover` run for a first one that died, and the
    launcher itself when the outcome shows that no wrapper ever started."""
    import cli_session_restart as rs
    run = " ".join(shlex.quote(a) for a in (
        sys.executable, str(WRAPPER), "--sid", sid, "--pid", str(pid),
        "--proc-start", str(start), "--transcript", tpath))
    return pane_shell("%s; %s --recover; grep -qs '\"%s\"' %s && sleep %d && %s" % (
        run, run, rs.ISSUED, shlex.quote(rs.outcome_path(home, sid)), GRACE_S,
        " ".join(shlex.quote(a) for a in rs.launch_argv(home, sid))))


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
            out.append({"file": os.path.join(d, n), "rec": rec, "sid": sid, "pid": pid,
                        "start": str(start),
                        "pane": pane, "tpath": found[0], "st": found[1]})
    return out


def _rows_back(tpath):
    """The transcript's rows (bytes) from the newest on, up to USER_CAP back."""
    with open(tpath, "rb") as fh:
        size = pos = fh.seek(0, os.SEEK_END)
        carry = b""
        while pos > 0 and size - pos < USER_CAP:
            step = min(USER_BLOCK, pos)
            pos -= step
            fh.seek(pos)
            lines = (fh.read(step) + carry).split(b"\n")
            carry = lines.pop(0) if pos else b""       # may start before this block
            yield from reversed(lines)


def _last_turn(tpath):
    """`(asked, model)`: the time of the newest `user` row and the model of the
    newest reply, or what `/model` said after it. None = not found or unreadable."""
    from watchdog.transcripts import _jsonl_entry_epoch
    asked, model, user = None, None, False
    for raw in _rows_back(tpath):
        if not any(k in raw for k in (b'"type":"user"', b'"type":"assistant"', b">Set model to")):
            continue
        try:
            rec = json.loads(raw)
        except ValueError:
            return None, None
        kind = rec.get("type") if isinstance(rec, dict) else None
        if kind == "user" and not user:
            asked, user = _jsonl_entry_epoch(raw), True
        elif kind == "assistant" and not model and not rec.get("isSidechain"):
            used = (rec.get("message") or {}).get("model")
            model = used if isinstance(used, str) and not used.startswith("<") else None
        elif (kind == "system" and not model
                and "<local-command-stdout>Set model to" in str(rec.get("content"))):
            model = "one picked with /model"
        if user and model:
            break
    return asked, model


def _background(c, now, status_dir, asked):
    """The background-work gate: "" or the skip reason."""
    from watchdog import session_status
    st = session_status.read_status(sid=c["sid"], base_dir=status_dir, now=now,
                                    on_warn=lambda _msg: None)
    data, flip = st.data, _num(c["rec"].get("statusUpdatedAt"))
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
    if crons:
        return "skip:crons"
    return "" if asked is not None and asked <= now - st.age_s else "skip:no-bg-signal"


def _goal(sid, tpath, state, prove=True):
    """The goal gate: "" or the skip reason. The record another job keeps is
    read first, never written. Its `mark: None` also stands for "not found
    within the seed cap", so `prove` reads the whole transcript in that case."""
    from watchdog import goal as wgoal
    from watchdog import goal_scan
    rec, size = (state.get("goal_mark") or {}).get(sid), os.path.getsize(tpath)
    cap, mark = None, None
    if (isinstance(rec, dict) and rec.get("pv") == wgoal._GOAL_MARK_PARSER_VERSION
            and isinstance(rec.get("off"), int)
            and 0 <= size - rec["off"] <= goal_scan.GOAL_MARK_SEED_CAP_BYTES):
        _off, new = goal_scan.scan_goal_markers(tpath, off=rec["off"])
        mark = new if new is not None else rec.get("mark")
        if mark is None and not prove:
            return ""
        cap = sys.maxsize
    if mark is None:
        _off, mark, seeded = goal_scan.seed_goal_marker(tpath, cap_bytes=cap)
        if seeded == "unknown-past-cap":
            return "skip:goal-unknown"
    if mark is None or (isinstance(mark, dict) and mark.get("state") == "cleared"):
        return ""
    return "skip:goal-active"


def _tmux(run, pane, fmt):
    return (run(["tmux", "display-message", "-p", "-t", pane, fmt]) or "").strip()


def _quiet(now, ts):
    """`ts` is at least IDLE_S old; unknown or in the future is not."""
    return ts is not None and now - ts >= IDLE_S


def _last_key(c, run):
    """The last client key or attach (tmux does not count `send-keys`), or None."""
    key = _tmux(run, c["pane"], "#{session_activity}")
    return int(key) if key.isdigit() else None


def _recent_input(c, now, run):
    from watchdog import goal as wgoal
    flip = _num(c["rec"].get("statusUpdatedAt"))
    seen = (c["st"].st_mtime, flip / 1000.0 if flip is not None else None, _last_key(c, run))
    if not all(_quiet(now, ts) for ts in seen):
        return True
    c["idle_min"] = int((now - max(seen)) // 60)
    return bool(wgoal._recovery_recent_human(c["sid"], c["rec"].get("cwd"), c["tpath"], now,
                                             pid=c["pane"], run=run))


def _proc_items(pid, name, proc_dir):
    """The NUL-separated items of `/proc/<pid>/<name>`, or None."""
    try:
        with open(os.path.join(proc_dir, str(pid), name), "rb") as fh:
            return fh.read().decode("utf-8", "replace").rstrip("\0").split("\0")
    except OSError:
        return None


def _foreign(pid, proc_dir):
    env = _proc_items(pid, "environ", proc_dir)      # the #1060 implementer window
    return env is None or any(e.startswith("ANTHROPIC_BASE_URL=") for e in env)


def _managed(pid, proc_dir):
    """The options of a command line the fleet launcher writes, each given once,
    or None for any other one."""
    argv = _proc_items(pid, "cmdline", proc_dir) or []
    if SKIP_PERMS not in argv:
        return None
    at = argv.index(SKIP_PERMS)
    rest, seen = argv[at + 1:], {}
    if any(a.startswith("-") and a != "-c" for a in argv[1:at]):
        return None
    while rest:
        flag, eq, value = rest.pop(0).partition("=")
        if flag not in LAUNCH_FLAGS or flag in seen:
            return None
        want = LAUNCH_FLAGS[flag]
        if want is None:
            if eq:
                return None
        elif not eq:
            if not rest:
                return None
            value = rest.pop(0)
        if want and value != want:
            return None
        seen[flag] = value
    return seen


def _launcher_model(home, cwd):
    """The model the installed launcher starts in `cwd`, or None: its `_model=`
    line, then the `case` arms for projects with their own main model."""
    try:
        with open(os.path.join(home, ".claude", LAUNCHER), encoding="utf-8") as fh:
            text = fh.read()
    except (OSError, ValueError):
        return None
    key, model = re.sub(r"[/._]", "-", cwd), None
    for pattern, name in _MODEL_RX.findall(text):
        if not pattern or fnmatch.fnmatchcase(key, pattern):
            model = name
    return model


def _other_model(home, cwd, flags, used):
    """The model gate: "" or the skip reason."""
    want = _launcher_model(home, cwd)
    if want:
        same = re.escape(want.split("[")[0]) + r"(-\d{8})?"
        if flags.get("--model", want) != want:
            used = flags["--model"]
        elif used and re.fullmatch(same, used):
            return ""
    return "skip:other-model (%s, the launcher starts %s)" % (used or "unknown", want or "unknown")


def _host(pane_pid, pid, proc_dir):
    """The pane gate on processes. The pane's own process must be `pid` or a
    parent of it, and the shells between them must have no other job (a dev
    server in the background, a stopped editor): the respawn would end it."""
    from cli_session_restart import proc_fields
    chain, groups = [pid], {}
    while chain[-1] != pane_pid:
        fields = proc_fields(chain[-1], proc_dir)
        if not fields or int(fields[1]) <= 1 or len(chain) > 32:
            return "skip:pane-mismatch"
        chain.append(int(fields[1]))
        groups[chain[-1]] = (proc_fields(chain[-1], proc_dir) or [None] * 3)[2]
    for name in os.listdir(proc_dir) if groups else ():
        fields = proc_fields(name, proc_dir) if name.isdigit() else None
        if (fields and int(name) not in chain and int(fields[1]) in groups
                and fields[0] not in ("Z", "X") and fields[2] != groups[int(fields[1])]):
            return "skip:pane-jobs"
    return ""


def _cwd(c):
    import cli_session_shrink as css
    try:
        cwd = css.recorded_cwd(c["tpath"])
    except Exception:          # noqa: BLE001 -- unreadable = unresolved (skip)
        return None
    return cwd if cwd and cwd == c["rec"].get("cwd") and os.path.isdir(cwd) else None


def _held(c, out, issued):
    """Why the last outcome still holds the session. None = there is no outcome,
    which is a hold too when a restart was `issued`."""
    if out is None:
        return "skip:held-no-outcome" if issued else ""
    result = out.get("result") if out.get("result") in RESULTS else "unknown"
    base = _num(out.get("after" if result == "shrunk" else "size"))
    if result in PASSING or (result != "unknown" and base is not None
                             and c["st"].st_size >= base * RETRY_GROWTH):
        return ""
    return "skip:held-" + result


def _pane(c, run):
    """The pane gate: a free prompt, nothing typed or stashed, no agent running."""
    import watchdog
    if _tmux(run, c["pane"], "#{pane_in_mode}") != "0":
        return "skip:in-mode"
    captured = watchdog.capture_pane(c["pane"], run)
    if not watchdog.pane_at_idle_prompt(captured):
        return "skip:draft"
    if watchdog.STASH_MARKER in captured:
        return "skip:stashed"
    return "skip:busy-waiting" if watchdog._pane_has_bg_agent(captured) else ""


def _decide(c, now, latch, held, state, seen, run, home, status_dir, proc_dir, prove):
    """`(reason, cwd)`: reason "" when every gate passes."""
    import cli_session_restart as rs
    import cli_session_shrink as css
    import watchdog
    from watchdog import owner_stop, thrash
    pane, tpath, status = c["pane"], c["tpath"], c["rec"].get("status")
    if pane not in seen:
        return "skip:pane-unseen", None
    if latch is not None and now - latch < LATCH_S:
        return "skip:latched", None
    if glob.glob(glob.escape(tpath) + ".shrink-*.failed.gz"):
        return "skip:failed-backup", None
    if held:
        return held, None
    if owner_stop.pane_latch(pane):
        return "skip:owner-stop", None
    if status != "idle":
        return "skip:status-%s" % (re.sub(r"[^a-z_-]", "", str(status or "")) or "none"), None
    if _recent_input(c, now, run):
        return "skip:recent-input", None
    asked, model = _last_turn(tpath)
    why = _background(c, now, status_dir, asked)
    if why:
        return why, None
    if _foreign(c["pid"], proc_dir):
        return "skip:foreign-launcher", None
    flags = _managed(c["pid"], proc_dir)
    if flags is None:
        return "skip:unmanaged-launcher", None
    cwd = _cwd(c)
    if not cwd:
        return "skip:cwd-unresolved", None
    if not os.access(os.path.join(home, ".claude", LAUNCHER), os.X_OK):
        return "skip:no-launcher", None
    why = _other_model(home, cwd, flags, model)
    if why:
        return why, None
    if shutil.disk_usage(os.path.dirname(tpath)).free < c["st"].st_size:
        return "skip:no-space", None         # the backup, and a restore, must fit
    if thrash.held(tpath):
        return "skip:thrash-held", None
    if watchdog.transcript_last_error(tpath):
        return "skip:api-error", None        # the compactor's own call would fail too
    why = _pane(c, run)
    if why:
        return why, None
    why = css.live_reason(tpath, home=home, proc_dir=proc_dir, min_idle_min=0, but=c["pid"])
    if why:
        return "skip:in-use (%s)" % why, None
    lock = rs.box_lock()
    if lock is None:
        return "skip:box-busy", None
    os.close(lock)                           # the wrapper takes it for the shrink
    return _goal(c["sid"], tpath, state, prove), cwd


def _instant(c, now, run, proc_dir):
    """The last look before the respawn: "" or the skip reason."""
    from cli_session_restart import same_process
    why = "" if _quiet(now, _last_key(c, run)) else "skip:recent-input"
    why = why or _pane(c, run)
    if why:
        return why
    rec, st = _read_json(c["file"]) or {}, os.lstat(c["tpath"])
    if (any(rec.get(k) != c["rec"].get(k) for k in
            ("pid", "sessionId", "procStart", "tmux", "cwd", "status", "statusUpdatedAt"))
            or not same_process(c["pid"], c["start"], proc_dir)
            or (st.st_ino, st.st_size, st.st_mtime_ns)
            != (c["st"].st_ino, c["st"].st_size, c["st"].st_mtime_ns)):
        return "skip:changed"
    host = _tmux(run, c["pane"], "#{pane_pid}")
    return _host(int(host), c["pid"], proc_dir) if host.isdigit() else "skip:pane-mismatch"


def _describe(out):
    result = out.get("result") if out.get("result") in RESULTS else "unknown"
    before, after = _num(out.get("before")), _num(out.get("after"))
    if result == "shrunk" and before is not None and after is not None:
        text = "shrunk %.1fMiB->%.1fMiB" % (before / MIB, after / MIB)
    else:
        text = ("%s %s" % (result, str(out.get("why") or "")[:300])).rstrip()
    return text + ("; NOT resumed: %s" % str(out["resume"])[:200] if out.get("resume") else "")


def _outcomes(now, home, dry_run):
    """`{sid: outcome}` of the last PRUNE_S, an unreadable one as {}. An older
    file is removed (a dry run keeps it)."""
    d, found = os.path.join(home, ".claude", OUTCOME_DIR), {}
    try:
        names = sorted(os.listdir(d))
    except FileNotFoundError:
        return found
    for n in names:
        path, sid = os.path.join(d, n), n[:-len(".json")]
        if not n.endswith(".json") or not _SID_RX.match(sid):
            continue
        out = _read_json(path) or {}
        ts = _num(out.get("ts"))
        if now - (os.lstat(path).st_mtime if ts is None else ts) <= PRUNE_S:
            found[sid] = out
        elif not dry_run:
            os.unlink(path)
    return found


def _unfinished(now, out):
    """A restart without a result: None while it may still work, else why not."""
    from cli_session_restart import ISSUED, STARTED, same_process
    if out.get("result") == ISSUED:
        return None if now - out["ts"] < UNSTARTED_S else "the wrapper never started"
    if out.get("result") == STARTED:
        alive = same_process(out.get("pid"), out.get("start"))
        return None if alive else "the wrapper died; the original may be in the newest .shrink-*.gz beside the transcript"
    return ""


def _journal(now, book, outcomes):
    """One line per outcome not journalled yet (`seen` = its ts)."""
    logs = []
    for sid, out in outcomes.items():
        ts, entry = _num(out.get("ts")), book.get(sid) if isinstance(book.get(sid), dict) else {}
        if ts is None or entry.get("seen") == ts:
            continue
        why = _unfinished(now, out)
        if why is None:
            continue
        logs.append("auto-shrink sid=%s -> result:%s" % (
            sid[:8], "unfinished %s" % why if why else _describe(out)))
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


def _save(persist):
    """Save the latch; the journal's note when that failed."""
    try:
        return "" if persist is None or persist() is not False else " (latch not saved)"
    except Exception as e:     # noqa: BLE001 -- the latch in memory still holds
        return " (latch not saved: %s)" % e


def run_job(now, state, panes, *, run=None, home=None, projects_dir=None, status_dir=None,
            dry_run=False, proc_dir="/proc", min_bytes=None, persist=None):
    """Job 57. Returns the journal lines; a dry run changes nothing. `persist`
    saves the state: a sweep killed after the respawn must not lose the latch."""
    from watchdog.disk_guard_escalation import running_under_pytest
    if running_under_pytest() and (run is None or home is None):
        return [REFUSED]
    import watchdog
    run = run or watchdog._default_run
    home = home or os.path.expanduser("~")
    if disabled(home):
        return []
    import cli_session_restart as rs
    projects_dir = projects_dir or os.path.join(home, ".claude", "projects")
    min_bytes = default_min_bytes() if min_bytes is None else min_bytes
    book = dict(state.get(STATE_KEY) or {}) if dry_run else state.setdefault(STATE_KEY, {})
    outcomes = _outcomes(now, home, dry_run)
    logs = _journal(now, book, outcomes)
    _prune(now, book)
    seen, restarted = {p for p, _cwd in panes or ()}, set()
    mode = "dry-run" if dry_run else "" if account() in RESTART_ACCOUNTS else "report-only"
    for c in candidates(home, projects_dir, min_bytes, proc_dir):
        sid, pane, note, cwd = c["sid"], c["pane"], "", None
        head = "auto-shrink %s sid=%s %dMiB" % (pane, sid[:8], c["st"].st_size // MIB)
        entry = book.get(sid) if isinstance(book.get(sid), dict) else {}
        issued = _num(entry.get("ts"))
        try:
            why, cwd = ("skip:pane-restarted", None) if pane in restarted else _decide(
                c, now, issued, _held(c, outcomes.get(sid), issued is not None), state, seen,
                run, home, status_dir, proc_dir, not mode and not restarted)
            why = why or ("skip:one-per-sweep" if restarted else "")
            if not why and not mode:
                book[sid] = dict(entry, ts=now)
                note = _save(persist)
            why = why or _instant(c, now, run, proc_dir)
            if not why and not mode:
                rs.write_outcome(home, sid, {"result": rs.ISSUED, "size": c["st"].st_size})
        except Exception as e:  # noqa: BLE001 -- one candidate's error skips only it
            why = "skip:error %s" % type(e).__name__
        if why:
            if entry:
                book[sid] = entry                   # no restart, no latch
            else:
                book.pop(sid, None)
            logs.append("%s -> %s" % (head, why))
        elif mode:
            logs.append("%s -> would restart -- %s: idle %d min, cwd %s" % (
                head, mode, c["idle_min"], cwd))
        else:
            restarted.add(pane)
            ok = watchdog.relaunch_pane(pane, run, cwd=cwd, launcher=restart_command(
                home, sid, c["pid"], c["start"], c["tpath"]))
            logs.append("%s -> %s%s" % (
                head, "restart (cwd %s)" % cwd if ok else "restart FAILED", note))
    return logs
