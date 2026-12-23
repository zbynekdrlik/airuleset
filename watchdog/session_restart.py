"""Start again the Claude sessions that a restart of the box or a crash ended (#1536).

The owner used to do it by hand for every project after each restart. What must never happen is that a
session he left starts again, and a pane at a bare shell looks the same in both cases. So this job goes by
facts, not by the pane. Claude Code keeps ``~/.claude/sessions/<pid>.json`` while a session runs and removes it on
``/exit``, SIGTERM and SIGHUP; after a crash or a SIGKILL it stays (tried 23.12.2026, 2.1.356).

- ``observe`` (every sweep, before the owner-stop latch looks at bare panes) keeps the record of the sessions
  that run, with the boot id. Another boot id: the record is what ran before the restart. Same boot, the
  session is gone and its file stayed: a crash. Gone with its file: the owner closed it. While the box shuts
  down the record is not touched, because the sessions end one after another then.
- ``job`` takes one step a sweep for each of them: type ``claude`` into its own pane or a new one, answer the
  question about a summary with the full session, and tell it to go on when it had work: it was busy, ran a
  command in the background, had an armed goal, or the owner paused it for the restart.

It gives up after GIVE_UP_S, and at the third crash within an hour.
"""
import collections
import json
import os
import re
import time
from pathlib import Path

from cli_session_live import same_process

KEY = "session_restart"
GIVE_UP_S = 15 * 60
CRASHES = 3
CRASHES_S = 3600
SPREAD_S = 180               # 24 sessions that start at once held up dev1 for minutes
AFTER_BOOT_S = 45
_RESTART_RX = re.compile(r"re[sš]tart|reboot", re.I)
_FULL_RX = re.compile(r"(\d)\. Resume full session")


def boot_id():
    return Path("/proc/sys/kernel/random/boot_id").read_text().strip()


def uptime():
    return float(Path("/proc/uptime").read_text().split()[0])


def spread():
    return os.getuid() * 10 % SPREAD_S


def sessions(folder):
    """({sid: record} of the running sessions in a terminal, {sid} whose process ended without removing its file)."""
    live, dead = {}, set()
    for path in folder.glob("*.json"):
        try:
            d = json.loads(path.read_text(encoding="utf-8"))
            if d["kind"] != "interactive":
                continue
            name, _, rest = d["tmux"].partition(":")
            rec = {"cwd": d["cwd"], "session": name, "pane": "%" + rest.rsplit("%", 1)[1], "status": d.get("status")}
            sid, alive = d["sessionId"], same_process(d["pid"], d["procStart"])
        except (OSError, ValueError, KeyError, TypeError, AttributeError, IndexError):
            continue                    # half written, or no session in a terminal
        if alive:
            live[sid] = rec
        else:
            dead.add(sid)
    return live, dead - set(live)


def waiting(state):
    """The sessions this job starts: no owner-stop latch for them, nobody left them."""
    return set((state.get(KEY) or {}).get("todo") or {})


def observe(state, projects_dir, now, run, dry_run=False):
    """Bring the record up to date and note who has to start again. Returns the journal lines."""
    try:
        return _observe(state, projects_dir, now, run, dry_run)
    except Exception as e:              # noqa: BLE001 -- it runs before every other job of the sweep
        return ["session-restart ⚠ the record was not kept: %r" % (e,)]


def _observe(state, projects_dir, now, run, dry_run):
    mem = state.get(KEY) or {}
    before, todo, crashes = mem.get("live") or {}, dict(mem.get("todo") or {}), dict(mem.get("crashes") or {})
    live, dead = sessions(Path(projects_dir).parent / "sessions")
    boot, lines = boot_id(), []
    restarted = mem.get("boot") not in (None, boot)
    gone = before if restarted else {s: r for s, r in before.items() if s not in live}
    if gone and not restarted and (run(["systemctl", "is-system-running"]) or "").strip() == "stopping":
        return []
    folders = collections.Counter(r["cwd"] for r in before.values())
    for sid, rec in gone.items():
        cwd = rec["cwd"]
        if not restarted and sid not in dead:
            continue
        if folders[cwd] > 1:                      # `claude` opens the folder's newest session only
            lines.append("session-restart ⚠ %d sessions in %s ended, not started: open them by hand" % (folders[cwd], cwd))
            continue
        if not restarted:
            crashes[cwd] = [t for t in crashes.get(cwd, []) if now - t < CRASHES_S] + [now]
            if len(crashes[cwd]) >= CRASHES:
                lines.append("session-restart ⚠ %s: %d crashes within an hour, left alone" % (cwd, CRASHES))
                continue
        why = "restart" if restarted else "crash"
        todo[sid] = dict(rec, why=why, since=now)
        lines.append("session-restart %s: ended by a %s, starts again" % (cwd, why))
    if not dry_run:
        state[KEY] = {"boot": boot, "live": live, "todo": todo, "crashes": crashes}
    return lines


def job(state, projects_dir, now, run, sleep_fn, dry_run=False):
    """One step for every session that has to start again. Returns the journal lines."""
    mem, lines = state.get(KEY) or {}, []
    if dry_run:
        return ["session-restart (dry run) %s" % r["cwd"] for r in (mem.get("todo") or {}).values()]
    running = {r["cwd"]: (sid, r) for sid, r in (mem.get("live") or {}).items()}
    for sid, rec in list((mem.get("todo") or {}).items()):
        if rec["why"] == "restart" and uptime() < AFTER_BOOT_S + spread():
            continue
        done = None
        if now - rec["since"] > GIVE_UP_S:
            done = "⚠ gave up after %d minutes" % (GIVE_UP_S // 60)
        elif rec["cwd"] in running:
            new_sid, new = running[rec["cwd"]]
            done = _go_on(new_sid, new, rec, state, projects_dir, now, run, sleep_fn, lines)
        elif not rec.get("typed"):
            _start(rec, run, sleep_fn, lines)
        else:                           # never typed twice: the owner may have closed it within this minute
            _summary_question(rec["pane"], run)
        if done:
            del mem["todo"][sid]
            lines.append("session-restart %s: %s" % (rec["cwd"], done))
    return lines


def _panes(run):
    out = run(["tmux", "list-panes", "-a", "-F", "#{pane_id}\t#{session_name}\t#{pane_current_command}\t#{pane_current_path}"])
    return {f[0]: f[1:] for f in (line.split("\t") for line in (out or "").splitlines()) if len(f) == 4}


def _start(rec, run, sleep_fn, lines):
    """Type ``claude`` as the owner does: in the session's own pane when a shell stands in that folder, else in a new window of its tmux session, else in a new tmux session of that name."""
    import cli_webterm
    import watchdog
    from watchdog.resurrect import _SHELL_COMMANDS, pane_is_bare_idle
    panes = _panes(run)
    mine = [p for p, (name, cmd, cwd) in panes.items()
            if name == rec["session"] and cwd == rec["cwd"] and cmd.lstrip("-") in _SHELL_COMMANDS]
    pane = next((p for p in sorted(mine, key=lambda p: p != rec["pane"]) if pane_is_bare_idle(p, run)), None)
    if pane is None and mine:
        return                          # somebody types there, perhaps this very command
    if pane is None:
        made = ["-d", "-P", "-F", "#{pane_id}", "-c", rec["cwd"]]
        if any(name == rec["session"] for name, _cmd, _cwd in panes.values()):
            argv = ["tmux", "new-window", "-t", "=%s:" % rec["session"], *made]
        else:                           # the first one starts the tmux server, which must outlive this service
            argv = [*cli_webterm._SYSTEMD_RUN_SCOPE, "tmux", "new-session", "-s", rec["session"], "-x", "176", "-y", "50", *made]
        pane = (run(argv) or "").strip()
        if not pane:
            lines.append("session-restart %s: no terminal could be opened, tried again" % rec["cwd"])
            return
        for _ in range(20):
            if pane_is_bare_idle(pane, run):
                break
            sleep_fn(0.5)
    if watchdog.keys(pane, "-l", "--", "claude", kind="continue", nudge="resume", run=run, logs=lines):
        sleep_fn(0.5)
        watchdog.keys(pane, "Enter", kind="continue", nudge="resume", run=run, logs=lines)
        rec.update(pane=pane, typed=True)
        lines.append("session-restart %s: typed `claude` in %s" % (rec["cwd"], pane))


def _summary_question(pane, run):
    """Claude asks before a long session: answer with the full session. True while the question stands."""
    import watchdog
    screen = run(["tmux", "capture-pane", "-p", "-t", pane]) or ""
    m = _FULL_RX.search(screen) if "Resume from summary" in screen else None
    if m:
        watchdog.keys(pane, m.group(1), kind="continue", nudge="resume", run=run)
    return bool(m)


def _go_on(sid, new, rec, state, projects_dir, now, run, sleep_fn, lines):
    """The reason to stop caring for this session, or None for another look in a minute."""
    import watchdog
    from watchdog import owner_stop
    if _summary_question(new["pane"], run):
        return None
    if new["status"] == "busy":
        return "works"
    tpath = Path(projects_dir) / watchdog.encode_project_dir(rec["cwd"]) / (sid + ".jsonl")
    if owner_stop.sid_latch(projects_dir, rec["cwd"], sid, state):
        return "started; the owner had stopped it, so it gets no prompt"
    if not (rec["status"] in ("busy", "shell") or _goal_armed(tpath) or _RESTART_RX.search(_last_said(tpath))):
        return "started; it had nothing to go on with"
    if not watchdog.pane_at_idle_prompt(watchdog.capture_pane(new["pane"], run)):
        return None
    text = "%s and this session was started again. Go on with your work. What ran in the background is gone: check it first." % (
        "The computer was restarted" if rec["why"] == "restart" else
        "Claude Code ended unexpectedly at %s" % time.strftime("%H:%M", time.localtime(rec["since"])))
    if watchdog.send_verified(new["pane"], text, run=run, tpath=str(tpath), sleep_fn=sleep_fn, logs=lines,
                              nudge="resume", state=state, now=now):
        return "started and told to go on"
    return None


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
