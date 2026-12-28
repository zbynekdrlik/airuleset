"""#1610 — the goal lands right after the answer of `/autopilot` ends.

`goal-arm --self` runs inside the turn that prints the `/goal` line, so it can only record
the request, and the watchdog's sweep types it. The next sweep comes one to two minutes
later on a loaded box, while the owner looks at an idle window. So the command also starts
one transient user unit, which waits for the end of the turn and then starts the sweep at
once. It types nothing itself: the sweep stays the only writer, with its gates and its
memory of what it typed, and systemd never runs two sweeps at a time.
"""
import subprocess
import sys
import time
from pathlib import Path

WAIT_S = 600                # the answer that prints the line can be a long one
EVERY_S = 2
STARTS = 2                  # the first may join a sweep that is already past its goal job
PAUSE_S = 5
UNIT = "airuleset-goal-arm-%s"
REPO = Path(__file__).resolve().parent.parent


def start(sid, cwd, launch=None):
    """Start the unit for `sid`. False = it did not start, the timer's next sweep delivers."""
    from watchdog import user_unit
    from watchdog.disk_guard_escalation import running_under_pytest
    if launch is None:
        if running_under_pytest():          # a test must never wake the real watchdog
            return False
        launch = user_unit.launch
    ok, why = launch(UNIT % sid[:8], str(REPO),
                     [sys.executable, str(REPO / "airuleset.py"), "goal-arm", "--wake", sid], WAIT_S + 120)
    if not ok:
        sys.stderr.write("goal-arm: the quick delivery did not start (%s), the watchdog's next sweep delivers\n" % why)
    return ok


def _systemctl(*argv):
    return subprocess.run(["systemctl", "--user", *argv], capture_output=True, text=True, timeout=130).returncode == 0


def wake(sid, *, path=None, projects_dir=None, now_fn=time.time, sleep_fn=time.sleep, systemctl=_systemctl):
    """The unit's body. Returns how it ended, for the journal."""
    import watchdog
    from watchdog import goal, goal_arm_confirm, goal_turn_liveness
    if not systemctl("is-active", "--quiet", "api-watchdog.timer"):
        return "the watchdog is off on this account"
    end, starts = now_fn() + WAIT_S, 0
    while now_fn() < end:
        entry = goal.load_goal_requests(path).get(sid)
        if not isinstance(entry, dict):
            return "delivered" if starts else "no request"
        tpath = goal_arm_confirm._own_transcript(projects_dir or watchdog.PROJECTS_DIR, entry.get("cwd", ""), sid)
        if goal_turn_liveness.turn_ended(tpath):
            if starts == STARTS:
                return "left to the timer"
            starts += 1
            systemctl("start", "api-watchdog.service")      # returns when that sweep is over
            sleep_fn(PAUSE_S if starts == STARTS else 0)
        else:
            sleep_fn(EVERY_S)
    return "the turn did not end"
