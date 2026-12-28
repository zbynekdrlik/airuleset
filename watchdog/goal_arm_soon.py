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

WAIT_S = 1800               # as long as the request itself lives
EVERY_S = 2
STARTS = 2                  # after each end of a turn; the first may join a sweep already past its goal job
PAUSE_S = 5
UNIT = "airuleset-goal-arm-%s"
REPO = Path(__file__).resolve().parent.parent


def _systemctl(*argv):
    try:
        return subprocess.run(["systemctl", "--user", *argv], capture_output=True, text=True, timeout=130).returncode == 0
    except (OSError, subprocess.SubprocessError) as e:
        print("goal-arm --wake: systemctl %s: %s" % (argv[0], type(e).__name__))
        return False


def start(sid, launch=None, systemctl=_systemctl):
    """Start the unit for `sid`. False = nothing will wake the watchdog, and stderr says why."""
    from watchdog import user_unit
    from watchdog.disk_guard_escalation import running_under_pytest
    if launch is None:
        if running_under_pytest():          # a test must never wake the real watchdog
            return False
        launch = user_unit.launch
    if not systemctl("is-active", "--quiet", "api-watchdog.timer"):
        sys.stderr.write("\ngoal-arm: the watchdog is off on this account, paste the /goal line by hand\n")
        return False
    ok, why = launch(UNIT % sid[:8], str(REPO),
                     [sys.executable, str(REPO / "airuleset.py"), "goal-arm", "--wake", sid], WAIT_S + 120)
    if not ok:
        sys.stderr.write("\ngoal-arm: the quick delivery did not start (%s), the watchdog's next sweep delivers\n" % why)
    return ok


def wake(sid, *, path=None, projects_dir=None, now_fn=time.time, sleep_fn=time.sleep, systemctl=_systemctl):
    """The unit's body. Returns how it ended, for the journal. A turn can end while a background
    agent still runs; the sweep then types nothing, and the next end of a turn wakes it again."""
    from watchdog import goal, goal_arm_confirm, goal_turn_liveness
    end, starts, woken = now_fn() + WAIT_S, 0, 0
    while now_fn() < end:
        entry = goal.load_goal_requests(path).get(sid)
        if not isinstance(entry, dict):
            return "gone after %d sweeps" % woken
        if entry.get("dl_fails"):
            return "typed without success, the timer goes on"       # it has three attempts, minutes apart
        tpath = goal_arm_confirm._own_transcript(projects_dir, entry.get("cwd", ""), sid)
        if not goal_turn_liveness.turn_ended(tpath):
            starts = 0
        elif starts < STARTS:
            starts, woken = starts + 1, woken + 1
            systemctl("start", "api-watchdog.service")      # returns when that sweep is over
            if starts < STARTS:
                continue
            sleep_fn(PAUSE_S)
        sleep_fn(EVERY_S)
    return "the request has run out"
