"""The window of agy (#1631): the backlog loop goes on where agy lets go of it, and a session comes back after a
restart of the box or a crash, as `start_again.py` does it for Claude Code.

The facts are in ``here-<conversation>.jsonl``, which `agy/hook_adapter.py` writes at every model call and every Stop.
Three things end a loop that has work left: agy takes ten answers "go on" of a Stop hook in a row and no more (measured
29.12.2026, 1.6.5), a model call failed for longer than the hook tried, and the quota is used up. The owner's Escape,
`/autopilot stop` and a loop at rest are no such end. While a line brings no work, the wait before the next one doubles,
and after TRIES the loop rests. A session that ended in the same boot without a note of `agy/start.sh` about a crash
was closed by the owner.
"""
import shlex
import time
from pathlib import Path

import cli_agy
from agy import loop
from cli_session_live import same_process
from cli_switch import STATE, at_work, program, read
from watchdog import start_again

KEY = "agy_window"
STILL_S, AFTER_ERROR_S, HUMAN_S, SCROLLED_S, TRIES = 60, 600, 120, 1800, 8


def files(home):
    return sorted((Path(home) / STATE).glob("here-*.jsonl"))


def _loop_stands(here, folder, now):
    path = folder / here.get("loop", "none")
    return path.exists() and not read(path).get("rests") and not at_work(here, now) and here.get("idle") \
        and here.get("end") != "USER_CANCELED" and (here.get("busy") or here.get("end") != "NO_TOOL_CALL")


def _takes_words(pane, now, run):
    """agy is in front, its input box is empty and nobody types or reads further up."""
    import watchdog
    if (run(["tmux", "display-message", "-p", "-t", pane, "#{pane_current_command}"]) or "").strip() != "agy":
        return False
    scrolled = watchdog.pane_in_mode(pane, run)
    if watchdog._tmux_client_recent_input(pane, run, now, veto_s=SCROLLED_S if scrolled else HUMAN_S)[0]:
        return False
    if scrolled:                        # left so; a typed line would go to tmux
        run(["tmux", "copy-mode", "-q", "-t", pane])
    screen = [ln.strip() for ln in (run(["tmux", "capture-pane", "-p", "-t", pane]) or "").splitlines() if ln.strip()][-5:]
    return any(row == ">" and below.startswith("─") for row, below in zip(screen, screen[1:]))


def _go_on(here, mem, folder, now, run, sleep_fn, quota):
    """Type the one line into agy's empty input box. Returns the journal lines."""
    import watchdog
    failed = here.get("end") == "ERROR"
    if here.get("call") != mem.get("call"):         # it worked since the last line
        mem.update(call=here.get("call"), told=0)
    if now - max(here["at"], mem.get("typed", 0)) < (AFTER_ERROR_S if failed else STILL_S) * 2 ** mem.get("told", 0):
        return []
    if now < mem.get("until", 0) and here["at"] == mem.get("failed") or not _takes_words(here["pane"], now, run):
        return []
    if mem.get("told", 0) >= TRIES:
        path = folder / here["loop"]
        loop.keep(path, {**loop.kept(path), "rests": True})
        mem["told"] = 0
        return ["agy-window ⚠ %s: told %d times to go on and no work came, the loop rests" % (here["cwd"], TRIES)]
    until = quota(here.get("model") or "") if failed else 0
    if until > now:
        mem.update(until=until, failed=here["at"])
        return ["agy-window %s: the quota is used up, goes on at its reset" % here["cwd"]]
    mem.update(typed=now, told=mem.get("told", 0) + 1)
    watchdog._type_literal(here["pane"], run, loop.GO_ON, sleep_fn, kind="open-session")
    sleep_fn(0.5)
    watchdog.keys(here["pane"], "Enter", kind="open-session", run=run)
    return ["agy-window %s: the loop stood still (%s), told to go on" % (here["cwd"], here.get("end") or "no reason")]


def _crashed(here, folder):
    """`agy/start.sh` left a note for this process (an older one is of a process that had the same number)."""
    note = folder / ("crash-%d.jsonl" % here["pid"])
    return note.exists() and note.stat().st_mtime > here["at"] - 1


def _open_again(path, here, mems, now, run, sleep_fn, save):
    """Start agy with its conversation; True when it was typed."""
    mem, lines = mems[path.name], []
    model = " --model " + shlex.quote(here["model"]) if here.get("model") else ""        # else the default one, the dearest
    line = cli_agy.LINE + " --dangerously-skip-permissions" + model + " --conversation " + shlex.quote(here["conversation"])
    if here.get("busy") or not here.get("idle") or _loop_stands(here, path.parent, now):
        line += " -i " + shlex.quote("%s and this session was started again. Go on with your work. What ran in the background is "
                                     "gone: check it first." % ("The computer was restarted" if mem["why"] == "restart" else "agy crashed"))
    rec = {"cwd": here["cwd"], "pane": here["pane"], "session": mem.get("session") or "agy"}

    def keep():                         # before the line is typed, so that it is never typed twice
        mems[path.name] = {"crashes": mem.get("crashes", [])}
        if not save():
            mems[path.name] = mem
            return False
        # one at rest runs no hook until the owner writes: `_one` finds its process
        loop.keep(path, {**here, "pane": rec["pane"], "pid": 0, "start": "", "boot": start_again.boot_id(), "busy": False,
                         "end": "NO_TOOL_CALL", "event": "Stop", "at": now})
        return True
    start_again._start(rec, run, sleep_fn, keep, lines, line)
    return lines


def _one(path, here, mems, now, run, sleep_fn, save, quota):
    mem, boot = mems[path.name], start_again.boot_id()

    def over(words):
        path.unlink(missing_ok=True)
        return ["agy-window %s: %s" % (here["cwd"], words)] if words else []
    if not here["pid"] and here["boot"] == boot:
        found = program(here["pane"], run)
        if not found or found[0] != "agy":
            return over("⚠ it did not come up") if now - here["at"] > start_again.GIVE_UP_S else []
        here.update(pid=found[1], start=found[2])
        loop.keep(path, here)
    who = [here["pid"], here["start"]]
    runs = here["boot"] == boot and same_process(*who)
    crashed = here["boot"] == boot and not runs and _crashed(here, path.parent)
    if runs or crashed:                 # crashed also when no sweep saw it run
        if mem.get("who") != who:
            mem = mems[path.name] = {"crashes": mem.get("crashes", [])}
        session = (run(["tmux", "display-message", "-p", "-t", here["pane"], "#{session_name}"]) or "").strip()
        mem.update(who=who, boot=boot, session=session or mem.get("session", ""))
    if runs:
        return _go_on(here, mem, path.parent, now, run, sleep_fn, quota) if _loop_stands(here, path.parent, now) else []
    if mem.get("who") != who:           # no sweep saw it run
        return over("")
    if start_again.closing(run):
        return []
    if "why" not in mem:
        mem.update(why="restart" if mem["boot"] != boot else "crash" if crashed else "", since=now)
        if mem["why"] == "crash":
            mem["crashes"] = [t for t in mem.get("crashes", []) if now - t < start_again.CRASHES_S] + [now]
            if len(mem["crashes"]) >= start_again.CRASHES:
                return over("⚠ %d crashes within an hour, left alone" % start_again.CRASHES)
    if not mem["why"]:
        return over("ended by the owner")
    if mem["why"] == "crash" and program(here["pane"], run):
        return over("somebody went on in that window")
    if now - mem["since"] > start_again.GIVE_UP_S:
        return over("⚠ gave up")
    if mem["why"] == "restart" and now - mem["since"] < start_again.spread():
        return []
    return _open_again(path, here, mems, now, run, sleep_fn, save)


def job(state, home, now, run, sleep_fn, save, dry_run=False, quota=cli_agy.quota_reset):
    if dry_run:
        return []
    there = {p: d for p, d in ((p, read(p)) for p in files(home)) if "pid" in d}
    last, kept, lines = {}, state.get(KEY) or {}, []

    def one(d):                         # a new conversation in the same agy takes the place of the one before
        return (d["pid"], d["start"], d["boot"]) if d["pid"] else d["conversation"]
    for d in there.values():
        last[one(d)] = max(last.get(one(d), 0), d["at"])
    mems = state[KEY] = {p.name: kept.get(p.name) or {} for p in there}
    for path, here in there.items():
        if here["at"] < last[one(here)]:
            path.unlink(missing_ok=True)
            continue
        lines += _one(path, here, mems, now, run, sleep_fn or time.sleep, save, quota)
    return lines
