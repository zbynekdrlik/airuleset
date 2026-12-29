"""The window of agy (#1631): the backlog loop goes on where agy lets go of it, and a session comes back after a
restart of the box or a crash, as `start_again.py` does it for Claude Code.

The facts are in ``here.json``, which `agy/hook_adapter.py` writes at every model call and every Stop. Three things
end a loop that has work left: agy takes ten answers "go on" of a Stop hook in a row and no more (measured 29.12.2026,
1.6.5), a model call failed for longer than the hook tried, and the quota is used up. The owner's Escape, `/autopilot
stop` and a loop at rest are no such end. A session that ended in the same boot without the shell naming a cause was
closed by the owner.
"""
import json
import shlex
import time
from pathlib import Path

import cli_agy
from cli_session_live import same_process
from cli_switch import HERE, at_work
from watchdog import start_again

KEY = "agy_window"
STILL_S, AFTER_ERROR_S, HUMAN_S = 60, 600, 120


def _read(path):
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):       # airuleset:script-ok no agy here yet, or it writes just now
        return {}
    return doc if isinstance(doc, dict) else {}


def _loop_stands(here, folder, now):
    path = folder / here.get("loop", "none")
    return path.exists() and not _read(path).get("rests") and not at_work(here, now) and here.get("idle") \
        and here.get("end") != "USER_CANCELED"


def _go_on(here, mem, now, run, sleep_fn, quota):
    """Type the one line into agy's empty input box. Returns the journal lines."""
    import watchdog
    from agy import loop
    failed = here.get("end") == "ERROR"
    if now - max(here["at"], mem.get("typed", 0)) < (AFTER_ERROR_S if failed else STILL_S) or now < mem.get("until", 0):
        return []
    if failed:
        until = quota(here.get("model") or "")
        if until > now:
            mem["until"] = until
            return ["agy-window %s: the quota is used up, goes on at its reset" % here["cwd"]]
    screen = [ln.strip() for ln in (run(["tmux", "capture-pane", "-p", "-t", here["pane"]]) or "").splitlines() if ln.strip()]
    if ">" not in screen[-5:] or watchdog._tmux_client_recent_input(here["pane"], run, now, veto_s=HUMAN_S)[0]:
        return []                       # a question stands there, or somebody types
    mem["typed"] = now
    watchdog._type_literal(here["pane"], run, loop.GO_ON, sleep_fn, kind="open-session")
    sleep_fn(0.5)
    watchdog.keys(here["pane"], "Enter", kind="open-session", run=run)
    return ["agy-window %s: the loop stood still (%s), told to go on" % (here["cwd"], here.get("end") or "no reason")]


def _ended(here, mem, now, run):
    """Why the session that ran at the last sweep has to come back ("" when the owner closed it)."""
    if mem["boot"] != start_again.boot_id():
        return "restart"
    if not start_again._cause(here["pane"], run):
        return ""
    mem["crashes"] = [t for t in mem.get("crashes", []) if now - t < start_again.CRASHES_S] + [now]
    return "crash" if len(mem["crashes"]) < start_again.CRASHES else ""


def job(state, home, now, run, sleep_fn, save, dry_run=False, quota=cli_agy.quota_reset):
    folder, sleep_fn = Path(home) / HERE.parent, sleep_fn or time.sleep
    here, mem, lines = _read(folder / HERE.name), dict(state.get(KEY) or {}), []
    if not here.get("pid") or dry_run:
        return []
    boot, who = start_again.boot_id(), [here["pid"], here["start"]]
    if here["boot"] == boot and same_process(here["pid"], here["start"]):
        if mem.get("who") != who:
            mem = {"crashes": mem.get("crashes", [])}
        session = (run(["tmux", "display-message", "-p", "-t", here["pane"], "#{session_name}"]) or "").strip()
        mem.update(who=who, boot=boot, session=session or mem.get("session", ""))
        if _loop_stands(here, folder, now):
            lines = _go_on(here, mem, now, run, sleep_fn, quota)
    elif mem.get("who") == who:         # it ran at the last sweep
        if start_again.closing(run):
            return []
        if "why" not in mem:
            mem.update(why=_ended(here, mem, now, run), since=now)
        waits = now - mem["since"] < start_again.spread() if mem["why"] == "restart" else False
        if not mem["why"] or now - mem["since"] > start_again.GIVE_UP_S:
            lines = ["agy-window %s: ended by the owner" % here["cwd"] if not mem["why"] else "agy-window ⚠ %s: gave up" % here["cwd"]]
            mem = {"crashes": mem.get("crashes", [])}
        elif not waits:
            line = cli_agy.START + " --dangerously-skip-permissions --conversation " + shlex.quote(here["conversation"])
            if here.get("busy") or not here.get("idle") or _loop_stands(here, folder, now):
                line += " -i " + shlex.quote("%s and this session was started again. Go on with your work. What ran in the background is "
                                             "gone: check it first." % ("The computer was restarted" if mem["why"] == "restart" else "agy crashed"))
            rec = {"cwd": here["cwd"], "pane": here["pane"], "session": mem.get("session") or "agy"}

            def keep():
                if rec.get("typed"):    # never typed twice
                    state[KEY] = {"crashes": mem.get("crashes", [])}
                return save()
            if start_again._start(rec, run, sleep_fn, keep, lines, line):
                mem = {"crashes": mem.get("crashes", [])}
    state[KEY] = mem
    return lines
