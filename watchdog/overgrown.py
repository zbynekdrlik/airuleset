"""Open an overgrown window again between two pieces of work (#1434, the owner's yes of 29.12.2026).

Claude Code only appends to the file of a conversation, and its window gets slow with it. The
launcher shrinks a big file before it opens it (`cli_session_shrink --start`), but a window that
works through a backlog never starts again by itself. This job ends one whose file is over
MIN_BYTES while it is at rest and hands it to `start_again`, which types `claude` in its pane; the
goal comes back with the launcher, and a window that waited for something is told to go on.

At rest is read from Claude Code's own records, never guessed from the screen: the session record
has said `idle` or `shell` for REST_S, the last turn ended with a Stop, and nothing ran in the
background then but `airuleset.py stream-wait`, the one waiter of a goal that has nothing to do
(`session_status`: `running`). No reminder is due soon, no person used the window lately, the prompt
is empty, and the owner did not stop it. Whatever cannot be read counts as work.

The order matters: `start_again` knows the session, and the state is saved, before the process gets
its SIGTERM. A process that is still there a minute later is killed. One window a sweep, a window
once in LATCH_S, and none that the launcher would not make smaller. A window that works without a
break for ASK_S is asked for one, at most once a day, where the message KIND is switched on. Off:
`~/.claude/` + FLAG.
What it would do now: `python3 watchdog/overgrown.py`.
"""
import json
import os
import shutil
import signal
import sys
import time
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from cli_session_live import proc_fields, same_process  # noqa: E402
from watchdog import start_again  # noqa: E402

KEY = "overgrown"
FLAG = "watchdog-disable-overgrown"
MIN_BYTES = 200 * 10**6
REST_S = 5 * 60
LATCH_S = 24 * 3600
ASK_S = 12 * 3600            # so long over the limit without a rest
ASK_AGAIN_S = 3600           # it could not be asked
KIND = "rest"                # of the message; off until `airuleset.py nudges on --kind rest`
KEEP_S = 7 * 86400
SAY_S = 3600                 # the same reason of a window, at most this often
EXIT_S = 15                  # Claude Code ends within a second or two
KILL_S = 55                  # the next sweep
LOST_S = start_again.GIVE_UP_S + 300
ROOM = 10**9                 # beside the size of the file, on the disk and in memory
MIN_BUDGET_S = 30
# Claude Code brings a reminder back with its conversation, also after a compaction and a shrink, but not one that was
# due while the window was closed, nor a `/loop` that sets its own pace, at most an hour ahead (tried on 2.1.358).
REMINDER_S = 70 * 60
SCAN_BYTES = (2**20, 2**25)   # from the end of the file
OPTIONS = {"--dangerously-skip-permissions", "-c", "--continue", "-r", "--resume", "--model",
           "--allowedTools", "--channels", "--"}      # what the launcher starts a window with
SHELLS = ("bash", "zsh", "sh")
WORKS, BEHIND = "it works", "something runs in the background, or that is not known"
ASK = ("The file of this conversation has %d MB, and a window that big gets slow. airuleset closes the window and opens it "
       "again with a smaller file once it rests for five minutes; the conversation and its goal stay. Please start nothing "
       "new and let the work that runs in the background end. Stop only what never ends by itself, such as a server or a "
       "watch, and start it again afterwards. Write down what comes next, on the ticket if there is one. Then run "
       "`python3 ~/devel/airuleset/airuleset.py stream-wait --rest` in the background and end your turn.")


def _kill(pid, sig):
    if "PYTEST_CURRENT_TEST" in os.environ:
        raise RuntimeError("no process is ended from a test")
    os.kill(pid, sig)


def _free(path):
    return shutil.disk_usage(path).free


def _memory(pid):
    """What a new process may use once ``pid`` is gone."""
    pages = int((proc_fields(pid) or ["0"] * 22)[21])
    with open("/proc/meminfo", encoding="ascii") as f:
        have = next(int(line.split()[1]) for line in f if line.startswith("MemAvailable"))
    return have * 1024 + pages * os.sysconf("SC_PAGE_SIZE")


def _argv(pid):
    try:
        return Path("/proc/%d/cmdline" % int(pid)).read_text(errors="replace").rstrip("\0").split("\0")[1:]
    except OSError:
        return None


def _json(path):
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _last_turn(tpath):
    """(when the newest row of a turn was written, the model of the newest answer), None = not found.
    A compaction at rest writes its command and its summary after the turn: no work."""
    from watchdog.transcripts import _jsonl_entry_epoch
    when = None
    for span in SCAN_BYTES:
        with open(tpath, "rb") as f:
            f.seek(max(0, os.fstat(f.fileno()).st_size - span))
            rows = f.read().split(b"\n")
        when = None
        for raw in reversed(rows):
            if b'"user"' not in raw and b'"assistant"' not in raw:
                continue
            try:
                row = json.loads(raw)
            except ValueError:
                continue                 # cut at the start of the piece
            kind = row.get("type") if isinstance(row, dict) else None
            if kind not in ("user", "assistant") or row.get("isSidechain") or row.get("isCompactSummary"):
                continue
            said = (row.get("message") or {}).get("content")
            if kind == "user" and isinstance(said, str) and said.lstrip().startswith(("<command-", "<local-command-")):
                continue
            when = when or _jsonl_entry_epoch(raw)
            used = (row.get("message") or {}).get("model") if kind == "assistant" else None
            if isinstance(used, str) and not used.startswith("<"):
                return when, used
    return when, None


def _rests(claude, sid, pid, now):
    record = _json(claude / "sessions" / ("%d.json" % pid))
    since = record.get("statusUpdatedAt")
    return (record.get("sessionId") == sid and record.get("status") in ("idle", "shell")
            and isinstance(since, (int, float)) and now - since / 1000 >= REST_S)


def _beat(claude, sid, now):
    """What the Stop hook noted when the last turn ended."""
    from watchdog import session_status
    return session_status.read_status(sid=sid, base_dir=claude / "session-status", now=now, on_warn=lambda _m: None)


def _reminder(data, now):
    """Could a restart lose a reminder of the window?"""
    due = data.get("cron_next")
    return data.get("crons") != 0 and not (isinstance(due, (int, float)) and due - now > REMINDER_S)


def _background(claude, sid, tpath, when, now):
    """Is anything but the waiter at work behind the prompt? The record knows what ran when the last
    turn ended; a helper started without a turn (`/fork`) has written after it."""
    from watchdog.transcripts import subagent_active
    beat = _beat(claude, sid, now)
    data = beat.data or {}
    running = data.get("running")
    if data.get("kind") != "main" or data.get("last_turn") != "stop" or not isinstance(running, list):
        return True
    return (any(kind != "wait" for kind in running) or when is None or when > now - beat.age_s + 2
            or subagent_active(tpath, now, beat.age_s - 2))


def _other_start(pid, used):
    """The launcher would not bring back the same: other options, another model, another service."""
    argv = _argv(pid)
    if not argv or "--dangerously-skip-permissions" not in argv or argv[:-1].count("--model") != 1:
        return True
    model = argv[argv.index("--model") + 1].split("[")[0]
    if any(a.startswith("-") and a.split("=")[0] not in OPTIONS for a in argv) or not (used or "").startswith(model):
        return True
    try:
        return b"\0ANTHROPIC_BASE_URL=" in b"\0" + Path("/proc/%d/environ" % pid).read_bytes()
    except OSError:
        return False


def _in_folder(claude, cwd):
    """The Claudes that run in it, in a terminal of ours or not."""
    records = [_json(p) for p in (claude / "sessions").glob("*.json")]
    return sum(r.get("cwd") == cwd and same_process(r.get("pid"), r.get("procStart")) for r in records)


def _opens(tpath):
    """`claude` in this folder opens this conversation: the newest that is a window's. One with
    the note of a shrink is: `cli_session_shrink._newest_window` puts its first row right."""
    from cli_session_shrink import GOAL_NOTE, shown_entrypoint
    noted = {note.name[:-len(GOAL_NOTE)] for note in tpath.parent.glob("*" + GOAL_NOTE)}
    files = sorted((p for p in tpath.parent.glob("*.jsonl") if p.is_file()), key=lambda p: p.stat().st_mtime, reverse=True)
    return next((p for p in files if p.name in noted or not (shown_entrypoint(str(p)) or (0, ""))[1].startswith("sdk")), None) == tpath


def _not_smaller(claude, sid, rec, tpath, size, entry):
    """The launcher left the file as it is the last time, or would refuse it now
    (`cli_session_shrink._start`). "" or the reason. The look into the file may read all of it, so a
    good answer counts as long as this Claude runs, and a bad one until the file changes."""
    import cli_session_shrink as css
    tried = _json(claude / "airuleset-session-shrink.json").get(sid)
    if isinstance(tried, int) and size < tried + css.REGROWN_BYTES:
        return "it did not the last time"
    seen, stuck = entry.get("unfit") or [0, ""]
    if entry.get("fits") == rec["process"]:
        return ""
    if seen != size or not stuck:
        try:
            css.fit(str(tpath))
            stuck = "its goal from the last shrink is not back yet" if css.owed_goal(str(tpath)) else ""
        except css.Refused as e:
            stuck = str(e).split(": ", 1)[-1][:120]
        entry.update({"unfit": [size, stuck]} if stuck else {"fits": rec["process"]})
    return stuck


def _pane(pane, cwd, run):
    """The prompt is free, and under Claude stands a shell in the folder of the conversation:
    a session that moved into a worktree would come back elsewhere. "" or the reason."""
    import watchdog
    screen = watchdog.capture_pane(pane, run)
    if (watchdog.pane_in_mode(pane, run) or not watchdog.pane_at_idle_prompt(screen)
            or watchdog.STASH_MARKER in screen):
        return "its prompt is not free"
    top = (run(["tmux", "display-message", "-p", "-t", pane, "#{pane_pid}"]) or "").strip()
    if _command(top) not in SHELLS or _folder(top) != cwd:
        return "no shell stands under it in that folder"
    return ""


def _folder(pid):
    try:
        return os.path.realpath("/proc/%d/cwd" % int(pid))
    except (OSError, ValueError):
        return ""


def _command(pid):
    try:
        return Path("/proc/%d/comm" % int(pid)).read_text().strip()
    except (OSError, ValueError):
        return ""


def _why_not(sid, rec, tpath, size, entry, state, projects_dir, now, run):
    """"" when the window is at rest and a new start helps, else the reason. Cheap checks first."""
    claude, pid = Path(projects_dir).parent, int(rec["process"].split(":")[0])
    if not _rests(claude, sid, pid, now):
        return WORKS
    if now - entry.get("ts", 0) < LATCH_S:
        return "it was opened again less than a day ago"
    if _background(claude, sid, tpath, _last_turn(tpath)[0], now):
        return BEHIND
    if _reminder(_beat(claude, sid, now).data or {}, now):
        return "a reminder of it is due soon, or when is not known"
    return _no_start(sid, rec, tpath, size, entry, state, projects_dir, now, run)


def _no_start(sid, rec, tpath, size, entry, state, projects_dir, now, run):
    """"" when the window could be ended and opened again, but for its work. Else the reason."""
    import watchdog
    from watchdog import goal, owner_stop, thrash
    claude, pid, used = Path(projects_dir).parent, int(rec["process"].split(":")[0]), _last_turn(tpath)[1]
    if _in_folder(claude, rec["cwd"]) != 1 or not _opens(tpath):
        return "`claude` in its folder could open another conversation"
    if _other_start(pid, used):
        return "the launcher would start it differently"
    if owner_stop.sid_latch(projects_dir, rec["cwd"], sid, state):
        return "the owner stopped it"
    if thrash.held(str(tpath)) or watchdog.transcript_last_error(str(tpath)):
        return "it stands at an error"
    if _free(tpath.parent) < size + ROOM or _memory(pid) < size + ROOM:
        return "no room to shrink it"
    if goal._recovery_recent_human(sid, rec["cwd"], str(tpath), now, pid=rec["pane"], run=run):
        return "a person uses it"
    stuck = _not_smaller(claude, sid, rec, tpath, size, entry)
    if stuck:
        return "a new start would not make it smaller: " + stuck
    return _pane(rec["pane"], rec["cwd"], run)


def _ask(sid, rec, tpath, size, entry, state, projects_dir, now, run, sleep_fn, save):
    """A window that never rests by itself is asked for a rest, between two turns and through the gates
    of every message to an idle window. One whose reminder is due soon an hour from now is not: it
    would rest in vain. The disk knows of the ask before it is typed. The journal lines."""
    import watchdog
    from watchdog import idle_pane
    claude, lines = Path(projects_dir).parent, []
    data = _beat(claude, sid, now).data or {}
    if (now < entry["ask_at"] or not watchdog.nudges_enabled(KIND) or not isinstance(data.get("running"), list)
            or _reminder(data, now + 3600)):
        return lines
    gates, deliver, mark = idle_pane.production_deps(now, state, KIND, run=run, sleep_fn=sleep_fn, budget_left=None, journal=lines)
    gates["find_transcript"] = lambda *_: str(tpath)

    def free():
        record = _json(claude / "sessions" / (rec["process"].split(":")[0] + ".json"))
        return record.get("status") in ("idle", "shell") and idle_pane.pane_ready(
            rec["pane"], rec["cwd"], KIND, projects_dir=projects_dir, handled=None, state=state, now=now, **gates)[0]
    if not free():
        return lines
    entry["ask_at"] = now + ASK_AGAIN_S
    if _no_start(sid, rec, tpath, size, entry, state, projects_dir, now, run):
        return lines
    entry.update(ask_at=now + LATCH_S, asked=now)
    if (not save() or not free()
            or idle_pane.outcome_kind(deliver(rec["pane"], str(tpath), ASK % (size // 10**6))) == "not-typed"):
        entry["ask_at"] = now + ASK_AGAIN_S
        del entry["asked"]
        return lines
    mark(state, sid, KIND, now)
    return lines + ["overgrown %s %s: asked for a rest" % (rec["cwd"], _mb(size))]


def _mb(size):
    return "%.1f MB" % (size / 1e6)


def _results(book, live, todo, projects_dir, now):
    """What became of the windows this job ended."""
    lines = []
    for sid, entry in list(book.items()):
        if "process" not in entry or "after" in entry or sid in todo:
            if sid not in live and now - max([entry.get("ts", 0), *entry.get("said", {}).values()]) > KEEP_S:
                del book[sid]
            continue
        rec = live.get(sid)
        if rec and rec["process"] != entry["process"]:
            entry["after"] = start_again._transcript(sid, rec, projects_dir).stat().st_size
            lines.append("overgrown %s: %s before, %s after" % (rec["cwd"], _mb(entry["size"]), _mb(entry["after"])))
        elif not rec and now - entry["ts"] > LOST_S:
            entry["after"] = None
            lines.append("overgrown ⚠ %s did not come back" % entry["cwd"])
    return lines


def _leftovers(book, live, todo, now):
    """Windows of an earlier sweep that still run: told to end, or that sweep was cut off before."""
    lines = []
    for sid, item in list(todo.items()):
        old = live.get(sid)
        if item["why"] != "size" or not old or old["process"] != item["process"]:
            continue
        if not item.get("signalled"):
            del todo[sid]
            book.pop(sid, None)
            lines.append("overgrown %s: the sweep was cut off before it was told to end, it goes on" % old["cwd"])
        elif now - item["since"] >= KILL_S and same_process(*old["process"].split(":")):
            _kill(int(old["process"].split(":")[0]), signal.SIGKILL)
            lines.append("overgrown %s: did not end by itself, killed" % old["cwd"])
    return lines


def _hand_over(sid, rec, size, entry, state, tpath, now, sleep_fn, save, again):
    """`start_again` has the session, and the disk knows it, before the process is told to end."""
    mem = state[start_again.KEY]
    todo = mem["todo"]
    todo[sid] = dict(rec, why="size", since=now, asked=now - entry.get("asked", 0) < LATCH_S)
    before = dict(entry)
    entry.update(ts=now, size=size, process=rec["process"], cwd=rec["cwd"])
    for old in ("after", "ask_at", "asked"):
        entry.pop(old, None)
    pid, start = rec["process"].split(":")
    why = "" if save() else "the state cannot be saved"
    why = why or again() or ("" if _rests(tpath.parents[2], sid, int(pid), now) else "it works")
    if why:                              # a turn began meanwhile
        del todo[sid]
        entry.clear()
        entry.update(before)
        save()
        return "overgrown %s %s stays: %s" % (rec["cwd"], _mb(size), why)
    _kill(int(pid), signal.SIGTERM)
    todo[sid]["signalled"] = True
    save()
    for _ in range(EXIT_S * 2):
        if not same_process(int(pid), start):
            break
        sleep_fn(0.5)
    else:
        return "overgrown %s %s: told to end, still there" % (rec["cwd"], _mb(size))
    mem["live"].pop(sid, None)
    ended(todo[sid], tpath, now)
    save()
    return "overgrown %s %s: at rest, ended and opened again" % (rec["cwd"], _mb(size))


def ended(item, tpath, now):
    """Claude Code writes its last rows as it ends: only what is newer was somebody else's."""
    item["since"] = max(now, tpath.stat().st_mtime if tpath.exists() else 0)


def run_job(state, projects_dir, now, run, sleep_fn, save, dry_run=False):
    """After `start_again.observe`, before `start_again.job`. Returns the journal lines."""
    mem = state.get(start_again.KEY) or {}          # empty when no window is open
    live, todo, sleep_fn = mem.get("live") or {}, mem.setdefault("todo", {}), sleep_fn or time.sleep
    book = {s: dict(e) for s, e in (state.get(KEY) or {}).items() if isinstance(e, dict)}
    lines = _results(book, live, todo, projects_dir, now) + ([] if dry_run else _leftovers(book, live, todo, now))
    if (Path(projects_dir).parent / FLAG).exists():
        return lines
    for sid, rec in list(live.items()):
        tpath = start_again._transcript(sid, rec, projects_dir)
        size = tpath.stat().st_size if tpath.exists() else 0
        if size < MIN_BYTES or sid in todo:
            for old in ("ask_at", "asked"):
                book.get(sid, {}).pop(old, None)
            continue
        entry = book.setdefault(sid, {})
        if not dry_run:
            state[KEY] = book

        def check(entry):
            return _why_not(sid, rec, tpath, size, entry, state, projects_dir, now, run)
        asked = []
        try:
            entry.setdefault("ask_at", max(now + ASK_S, entry.get("ts", 0) + LATCH_S))
            why = check(entry)
            if why in (WORKS, BEHIND) and not dry_run:
                asked = _ask(sid, rec, tpath, size, entry, state, projects_dir, now, run, sleep_fn, save)
        except (OSError, ValueError, KeyError, TypeError, AttributeError, IndexError) as e:
            why = "it cannot be read: %r" % (e,)      # counts as work, and the others go on
        if not why and todo:
            why = "another window is being opened"
        if why or dry_run:
            why = why or "at rest"
            if now - entry.setdefault("said", {}).get(why, 0) >= SAY_S or dry_run:
                entry["said"][why] = now
                lines.append("overgrown %s %s: %s" % (rec["cwd"], _mb(size), why))
            lines += asked
            if asked:
                break                    # one a sweep, here too
            continue
        looked = {"fits": entry.get("fits")}
        lines.append(_hand_over(sid, rec, size, entry, state, tpath, now, sleep_fn, save, lambda: check(looked)))
        break                            # one a sweep
    if not dry_run and (book or KEY in state):
        state[KEY] = book
    return lines


def main():
    """What the job would say about this account's windows now; it ends nothing."""
    import watchdog
    claude = Path.home() / ".claude"
    live = start_again.sessions(claude / "sessions")[0]
    state = {start_again.KEY: {"live": live, "todo": {}}, KEY: _json(watchdog.STATE_PATH).get(KEY) or {}}
    print("\n".join(run_job(state, claude / "projects", time.time(), watchdog._default_run, None, lambda: False, True))
          or "no window over %s" % _mb(MIN_BYTES))


if __name__ == "__main__":
    main()
