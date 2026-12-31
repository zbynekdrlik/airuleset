"""Start again the Claude sessions that a restart of the box or a crash ended (#1536).

The owner used to do it by hand for every project after each restart. It never ends a session: a job that did
(#947, to free memory) was removed on his order of 10.9.2026. Nor may a session he left start again, and a pane at
a bare shell looks the same in both cases. So this job goes by facts, not by the pane. Claude Code keeps
``~/.claude/sessions/<pid>.json`` while a session runs and removes it on ``/exit``, SIGTERM and SIGHUP; after a
crash or a SIGKILL it stays (tried 23.12.2026, 2.1.356).

- ``observe`` (every sweep, before the owner-stop latch looks at bare panes) keeps the record of the sessions
  that run, with the boot id. Another boot id: the record is what ran before the restart. Same boot, the
  session is gone and its file stayed: a crash. Gone with its file: the owner closed it. While the box shuts
  down the record is not touched, because the sessions end one after another then.
- ``job`` takes one step a sweep for each of them: type ``claude`` into its own pane or a new one, answer the
  question about a summary with the full session, and tell it to go on when it had work: it was busy, ran a
  command in the background, had an armed goal, or the owner paused it for the restart.

It types ``claude`` once, and the state is saved right after, so a sweep that is cut off never leads to a second
one. It gives up after GIVE_UP_S, and at the third crash within an hour.
"""
import collections
import json
import os
import re
import time
from pathlib import Path

from cli_session_live import same_process
from cli_webterm_profiles import WINDOW_VIEWS

KEY = "start_again"
GIVE_UP_S = 15 * 60
AGAIN_S = 5 * 60
CRASHES = 3
CRASHES_S = 3600
SPREAD_S = 180               # 24 sessions that start at once held up dev1 for minutes
_RESTART_RX = re.compile(r"re[sš]tart|reboot", re.I)
_CHOSEN_RX = re.compile(r"❯ \d\. Resume (from summary|full session)")      # as in Claude Code 2.1.357
_CAUSE_RX = re.compile(r"^(Segmentation fault|Bus error|Illegal instruction|Aborted|Killed|Trace/breakpoint trap)\b", re.M)
_FULL_RX = re.compile(r"(\d)\. Resume full session")


def boot_id():
    return Path("/proc/sys/kernel/random/boot_id").read_text().strip()


def boot_time():
    return int(re.search(r"^btime (\d+)", Path("/proc/stat").read_text(), re.M).group(1))


def spread():
    return os.getuid() * 10 % SPREAD_S


def closing(run):
    """The box shuts down. The command fails then, and `_default_run` keeps nothing of a failed one."""
    return (run(["sh", "-c", "systemctl is-system-running || true"]) or "").strip() == "stopping"


def sessions(folder):
    """({sid: record} of the running sessions in a terminal, {process} that ended without removing its file)."""
    live, dead = {}, set()
    for path in folder.glob("*.json"):
        try:
            d = json.loads(path.read_text(encoding="utf-8"))
            if d["kind"] != "interactive" or d.get("entrypoint", "cli") != "cli":
                continue
            name, _, rest = d["tmux"].partition(":")
            rec = {"cwd": d["cwd"], "session": WINDOW_VIEWS.get(name, name), "pane": "%" + rest.rsplit("%", 1)[1],
                   "status": d.get("status"), "process": "%s:%s" % (d["pid"], d["procStart"])}
            sid, alive = d["sessionId"], same_process(d["pid"], d["procStart"])
        except (OSError, ValueError, KeyError, TypeError, AttributeError, IndexError):
            continue                    # half written, or no session in a terminal
        if alive:
            live[sid] = rec
        else:
            dead.add(rec["process"])
    return live, dead


def _cause(pane, run):
    """The words the shell printed right above its prompt about the end of Claude, for the journal."""
    screen = (run(["tmux", "capture-pane", "-p", "-t", pane]) or "").rstrip().splitlines()
    said = _CAUSE_RX.findall("\n".join(screen[-5:]))
    return " (%s)" % said[-1] if said else ""


def _left(folder, after):
    """The sessions somebody ended by a command since ``after``, from Claude Code's own history: just before the
    box went down, or after a crash and a start by hand, all between two sweeps."""
    from watchdog import owner_stop
    out = set()
    try:
        with open(folder / "history.jsonl", "rb") as f:
            f.seek(max(0, os.fstat(f.fileno()).st_size - 65536))
            lines = f.read().splitlines()
    except OSError:
        return out
    for line in lines:
        try:
            d = json.loads(line)
            if d["display"].strip().lstrip("/") in owner_stop._STOP_COMMANDS and d["timestamp"] / 1000 > after:
                out.add(d["sessionId"])
        except (ValueError, KeyError, TypeError, AttributeError):
            continue                    # the first line is cut, and other records have other fields
    return out


def waiting(state):
    """The sessions this job starts: no owner-stop latch for them, nobody left them."""
    return set((state.get(KEY) or {}).get("todo") or {})


def observe(state, projects_dir, now, run, save, dry_run=False):
    """Bring the record up to date and note who has to start again. Returns the journal lines."""
    try:
        return _observe(state, projects_dir, now, run, save, dry_run)
    except Exception as e:              # noqa: BLE001 -- it runs before every other job of the sweep
        return ["start-again ⚠ the record was not kept: %r" % (e,)]


def _observe(state, projects_dir, now, run, save, dry_run):
    from watchdog import overgrown
    mem = state.get(KEY) or {}
    before, todo, crashes = mem.get("live") or {}, dict(mem.get("todo") or {}), dict(mem.get("crashes") or {})
    live, dead = sessions(Path(projects_dir).parent / "sessions")
    boot, lines = boot_id(), []
    restarted = mem.get("boot") not in (None, boot)
    if restarted:                       # also those that had not come back yet when it restarted again
        gone, todo = {**before, **{s: {k: r[k] for k in ("cwd", "session", "pane", "status")} for s, r in todo.items()}}, {}
    else:                               # another conversation in the same process is no end
        processes = {r["process"] for r in live.values()}
        gone = {s: r for s, r in before.items() if s not in live and r["process"] not in processes}
    if gone and not restarted and closing(run):
        return []
    left = _left(Path(projects_dir).parent, mem.get("at", now)) if gone else ()
    lost = {s: r for s, r in gone.items() if s not in left and (restarted or r.get("process") in dead)}
    folders = collections.Counter(r["cwd"] for r in [*gone.values(), *({} if restarted else live).values()])
    for sid, rec in gone.items():
        cwd = rec["cwd"]
        if sid not in left and todo.get(sid, {}).get("why") == "size" and todo[sid]["process"] == rec.get("process"):
            overgrown.ended(todo[sid], _transcript(sid, rec, projects_dir), now)      # #1434: told to end, and it did
            continue
        if sid not in lost:             # the owner closed it, so nothing is owed there
            todo = {s: r for s, r in todo.items() if r["cwd"] != cwd}
            continue
        if folders[cwd] > 1:
            lines.append("start-again ⚠ %s had %d sessions, not started: open them by hand" % (cwd, folders[cwd]))
            continue                    # `claude` opens the folder's newest session only
        if not restarted:
            crashes[cwd] = [t for t in crashes.get(cwd, []) if now - t < CRASHES_S] + [now]
            if len(crashes[cwd]) >= CRASHES:
                lines.append("start-again ⚠ %s: %d crashes within an hour, left alone" % (cwd, CRASHES))
                continue
        why = "restart" if restarted else "crash"
        todo[sid] = dict(rec, why=why, since=now)
        cause = "" if restarted else _cause(rec["pane"], run)
        lines.append("start-again %s: ended by a %s%s, starts again" % (cwd, why, cause))
    if not dry_run:
        crashes = {c: ts for c, ts in crashes.items() if now - ts[-1] < CRASHES_S}
        state[KEY] = {"boot": boot, "at": now, "live": live, "todo": todo, "crashes": crashes}
        if not (live or todo or crashes):
            del state[KEY]              # no session here, nothing to remember
        if gone:
            save()
    return lines


def job(state, projects_dir, now, run, sleep_fn, save, dry_run=False):
    """One step for every session that has to start again, and one start a sweep. Returns the journal lines."""
    import watchdog
    from watchdog.resurrect import pane_is_bare_idle
    mem, lines = state.get(KEY) or {}, []
    if dry_run:
        return ["start-again (dry run) %s" % r["cwd"] for r in (mem.get("todo") or {}).values()]
    live, started, sleep_fn = mem.get("live") or {}, False, sleep_fn or time.sleep      # the timer hands over none
    for sid, rec in list((mem.get("todo") or {}).items()):
        done, here = None, [r for r in live.values() if r["cwd"] == rec["cwd"]]
        if rec["why"] == "size" and live.get(sid, {}).get("process") == rec["process"]:
            continue                    # #1434: it has not ended yet
        if now - rec.get("turn", now) > GIVE_UP_S:
            done = "⚠ gave up after %d minutes" % (GIVE_UP_S // 60)
        elif sid in live:
            rec.setdefault("turn", now)
            done = _go_on(sid, live[sid], rec, state, projects_dir, now, run, sleep_fn, save, lines)
        elif here and not (rec.get("typed") and here[0]["pane"] == rec["pane"]):
            done = "another session runs in that folder"
        elif not rec.get("typed"):
            if _used_since(sid, rec, projects_dir):
                done = "opened and closed again meanwhile, stays closed"
            elif not started and not (rec["why"] == "restart" and now - rec["since"] < spread()):
                rec.setdefault("turn", now)
                started = _start(rec, run, sleep_fn, save, lines)
        elif not _summary_question(rec["pane"], run) and rec["why"] == "size" and not rec.get("twice") \
                and now - rec["turn"] > AGAIN_S and not _used_since(sid, rec, projects_dir) \
                and sid not in _left(Path(projects_dir).parent, rec["since"]):
            if _typed_only(rec["pane"], run):       # #1434: the sweep was cut off before Enter, or before `claude`
                rec["twice"] = True
                watchdog.keys(rec["pane"], "Enter", kind="open-session", run=run)
            elif pane_is_bare_idle(rec["pane"], run):
                rec.update(typed=False, twice=True)
        # else never typed twice: the owner may have closed it within this minute
        if done:
            del mem["todo"][sid]
            lines.append("start-again %s: %s" % (rec["cwd"], done))
    return lines


def _typed_only(pane, run):
    """The word stands at the prompt and nothing runs."""
    screen = (run(["tmux", "capture-pane", "-p", "-t", pane]) or "").rstrip().splitlines()
    pid = (run(["tmux", "display-message", "-p", "-t", pane, "#{pane_pid}"]) or "").strip()
    return bool(screen) and re.search(r"[$#%❯>]\s+claude$", screen[-1]) is not None and _children(pid) == ""


def _children(pid):
    try:
        return Path("/proc/%d/task/%d/children" % (int(pid), int(pid))).read_text().strip()
    except (OSError, ValueError):
        return None                     # not known: no key is pressed


def _transcript(sid, rec, projects_dir):
    import watchdog
    return Path(projects_dir) / watchdog.encode_project_dir(rec["cwd"]) / (sid + ".jsonl")


def transcript_in(pane, state, projects_dir):
    """The transcript of the conversation `pane` shows, by Claude Code's own record: it follows a `/clear`, and it is
    right when two windows share a folder. The file need not be there yet. None = the pane has no record."""
    found = []
    for sid, rec in (((state or {}).get(KEY) or {}).get("live") or {}).items():
        if rec["pane"] == pane:
            path = _transcript(sid, rec, projects_dir)      # the session may have moved to a worktree, its file not
            found.append(path if path.exists() else next(Path(projects_dir).glob("*/%s.jsonl" % sid), path))
    return max(found, key=lambda p: p.stat().st_mtime if p.exists() else 0, default=None)


def _used_since(sid, rec, projects_dir):
    """The owner opened the session after it had ended and left it again, between two sweeps."""
    path = _transcript(sid, rec, projects_dir)
    return path.exists() and path.stat().st_mtime > (boot_time() if rec["why"] == "restart" else rec["since"])


def _panes(run):
    """Without the sessions that only show a window of another one: that window is listed there too."""
    out = run(["tmux", "list-panes", "-a", "-F", "#{pane_id}\t#{session_name}\t#{pane_current_command}\t#{pane_current_path}"])
    return [f for f in (line.split("\t") for line in (out or "").splitlines()) if len(f) == 4 and f[1] not in WINDOW_VIEWS]


def _start(rec, run, sleep_fn, save, lines, line="claude"):
    """Type ``claude`` (or the ``line`` of another program) as the owner does: in the session's own pane when a shell stands in that folder, else in a
    new window of its tmux session, else in a new tmux session of that name. True when it was typed."""
    import cli_webterm
    import watchdog
    from watchdog.resurrect import _SHELL_COMMANDS, pane_is_bare_idle
    if not os.path.isdir(rec["cwd"]):
        return False                    # tmux would open the home instead; perhaps it is mounted later
    panes = _panes(run)
    there = {p: cmd.lstrip("-") for p, name, cmd, cwd in panes
             if (name == rec["session"] or p == rec["pane"]) and cwd == rec["cwd"]}
    if there.get(rec["pane"]) in ("node", "bun") or {"claude", "agy"} & set(there.values()):
        return False                    # just started there, its record comes with the next sweep
    shells = sorted(p for p, cmd in there.items() if cmd in _SHELL_COMMANDS)
    mine = [rec["pane"]] if rec["pane"] in shells else shells       # who types in its own is waited for
    pane = next((p for p in mine if pane_is_bare_idle(p, run) and not watchdog.pane_in_mode(p, run)), None)
    if pane is None and mine:
        return False                    # somebody types or scrolls there, perhaps this very command
    if pane is None:
        made = ["-d", "-P", "-F", "#{pane_id}", "-c", rec["cwd"]]
        if any(name == rec["session"] for _p, name, _cmd, _cwd in panes):
            argv = ["tmux", "new-window", "-t", "=%s:" % rec["session"], *made]
        else:                           # the first one starts the tmux server, which must outlive this service
            argv = [*cli_webterm._SYSTEMD_RUN_SCOPE, "tmux", "new-session", "-s", rec["session"], "-x", "176", "-y", "50", *made]
        pane = (run(argv) or "").strip()
        if not pane:
            lines.append("start-again %s: no terminal could be opened, tried again" % rec["cwd"])
            return False
        rec["pane"] = pane              # the next try finds this one
        for _ in range(20):
            if pane_is_bare_idle(pane, run):
                break
            sleep_fn(0.5)
        else:
            return False
    rec.update(pane=pane, typed=True)
    if not save():
        rec["typed"] = False
        lines.append("start-again ⚠ %s: the state cannot be saved, so nothing is typed" % rec["cwd"])
        return False
    watchdog._type_literal(pane, run, line, sleep_fn, kind="open-session")
    sleep_fn(0.5)
    watchdog.keys(pane, "Enter", kind="open-session", run=run)
    lines.append("start-again %s: typed `%s` in %s" % (rec["cwd"], line if line == "claude" else "agy", pane))
    return True


def _summary_question(pane, run):
    """Claude asks before a long session: answer with the full session. True while the question stands.
    ``open-session`` passes the owner-stop latch: the owner wants every session open that ran, also one he had stopped;
    the latch keeps all other keystrokes out of it."""
    import watchdog
    screen = run(["tmux", "capture-pane", "-p", "-t", pane]) or ""
    marked = [line for line in screen.splitlines() if "❯" in line]      # the last one is the input box, or the choice
    m = _FULL_RX.search(screen[screen.rindex("Resume from summary"):]) if marked and _CHOSEN_RX.search(
        marked[-1]) and "Resume from summary" in screen else None
    if m:
        watchdog.keys(pane, m.group(1), kind="open-session", run=run)
    return bool(m)


def _go_on(sid, new, rec, state, projects_dir, now, run, sleep_fn, save, lines):
    """The reason to stop caring for this session, or None for another look in a minute."""
    import watchdog
    from watchdog import owner_stop
    if _summary_question(new["pane"], run):
        return None
    if new["status"] == "busy":
        return "works"
    tpath = _transcript(sid, rec, projects_dir)
    if owner_stop.sid_latch(projects_dir, rec["cwd"], sid, state):
        return "started; the owner had stopped it, so it gets no prompt"
    if not (rec["status"] in ("busy", "shell") or rec.get("asked") or _goal_armed(tpath)
            or rec["why"] == "restart" and _paused_for_it(_last_said(tpath))):
        return "started; it had nothing to go on with"
    if not watchdog.pane_at_idle_prompt(watchdog.capture_pane(new["pane"], run)):
        return None
    if rec.get("told"):                 # the sweep that told it was cut off
        return "started and told to go on"
    rec["told"] = True
    if not save():
        rec["told"] = False
        return None
    text = "%s and this session was started again. Go on with your work. What ran in the background is gone: check it first." % (
        "The computer was restarted" if rec["why"] == "restart" else
        "The file of this conversation had grown over 200 MB, so the window was closed at rest" if rec["why"] == "size" else
        "Claude Code ended unexpectedly at %s" % time.strftime("%H:%M", time.localtime(rec["since"])))
    out = {}
    if watchdog.send_verified(new["pane"], text, run=run, tpath=str(tpath), sleep_fn=sleep_fn, logs=lines, out=out,
                              nudge="resume", state=state, now=now) or out.get("delivered_unconfirmed"):
        return "started and told to go on"
    rec["told"] = False
    return None


def _paused_for_it(said):
    """"potrebujem restartovat tento pc, pauzni sa": a pause that the restart ends."""
    from watchdog.owner_stop import STOP_WORD_RX
    return bool(_RESTART_RX.search(said) and STOP_WORD_RX.search(said))


def _goal_armed(tpath):
    import watchdog
    _offset, mark = watchdog.scan_goal_markers(str(tpath))
    return bool(mark) and mark.get("state") == "set"


def _last_said(tpath):
    """The last thing a person typed into the session."""
    import watchdog
    from watchdog.questions import _is_genuine_human_prompt
    for entry in reversed(watchdog.owner_stop._tail(tpath)):
        if _is_genuine_human_prompt(entry):
            return watchdog.owner_stop._text(entry)
    return ""
