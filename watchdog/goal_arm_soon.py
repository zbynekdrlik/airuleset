"""#1610 — the goal lands right after the answer of `/autopilot` ends.

`goal-arm --self` runs inside the turn that prints the `/goal` line, so it can only record
the request. The watchdog's sweep delivers it, on a loaded box one to two minutes later, and
the owner looks at an idle window meanwhile. So the command also starts one transient user
unit: it looks every EVERY_S seconds whether the turn is over and then delivers through the
unchanged `goal.deliver_goal`, with all its gates.

Two writers never type at once: the request carries `hold_until`, `goal.goal_sweep` leaves it
alone until then, and `pane_typist` keeps the sweep's other keys out of the pane meanwhile. The unit takes the hold off when it ends, however it ends; when
it dies without that, the hold runs out and the sweep takes over. It stops after the first
key it typed without success: counting, giving up and telling the owner stay with the sweep.
"""
import os
import sys
import time
from pathlib import Path

WAIT_S = 150                # the answer that prints the line is over long before
EVERY_S = 2
HOLD_S = WAIT_S + 30
UNIT = "airuleset-goal-arm-%s"
REPO = Path(__file__).resolve().parent.parent
# `deliver_goal` said so before it typed a key: look again
WAITING = frozenset(("skip:busy-transcript", "skip:busy", "skip:no-input-line", "skip:undeterminable",
                     "skip:in-mode", "skip:dialog-open", "skip:no-pane"))


def hold(sid, until, path=None):
    """Keep the sweep away from this request until `until` (None = no longer)."""
    from watchdog import goal
    reqs = goal.load_goal_requests(path)
    entry = reqs.get(sid)
    if not isinstance(entry, dict):
        return False
    entry.pop("hold_until", None)
    if until is not None:
        entry["hold_until"] = until
    return goal._save_goal_requests(reqs, path)


def held(entry, now):
    """True while the unit has this request; a value out of reason holds nothing."""
    until = entry.get("hold_until")
    return isinstance(until, (int, float)) and not isinstance(until, bool) and now < until <= now + HOLD_S


def start(sid, cwd, launch=None, now=None, path=None):
    """Start the unit for `sid`. False = it did not start, the sweep delivers."""
    from watchdog import user_unit
    from watchdog.disk_guard_escalation import running_under_pytest
    if launch is None:
        if running_under_pytest():          # a test must never type into a real window
            return False
        launch = user_unit.launch
    hold(sid, (time.time() if now is None else now) + HOLD_S, path=path)
    ok, why = launch(UNIT % sid[:8], cwd or os.path.expanduser("~"),
                     [sys.executable, str(REPO / "airuleset.py"), "goal-arm", "--deliver", sid], HOLD_S)
    if not ok:
        hold(sid, None, path=path)
        sys.stderr.write("goal-arm: the fast delivery did not start (%s), the watchdog delivers\n" % why)
    return ok


def deliver(sid, *, path=None, now_fn=time.time, sleep_fn=time.sleep, deliver_fn=None):
    """The unit's body: the last word of `deliver_goal`, or "gone" without a request."""
    from watchdog import goal, pane_typist
    deliver_fn = deliver_fn or goal.deliver_goal
    end, word = now_fn() + WAIT_S, "skip:busy-transcript"
    pane_typist.begin()
    try:
        while word in WAITING and now_fn() < end:
            sleep_fn(EVERY_S)
            entry = goal.load_goal_requests(path).get(sid)
            if not isinstance(entry, dict):
                return "gone"
            word = deliver_fn(sid, entry.get("cwd", ""), entry.get("text", ""), entry.get("authority", ""),
                              now=now_fn(), request_ts=entry.get("ts"), origin=entry.get("origin", ""), sleep_fn=sleep_fn)
        if word in goal._GOAL_TERMINAL_WORDS:
            goal.clear_goal_request(sid, path=path)
        elif word in goal._GOAL_KEYSTROKE_SKIPS:
            goal._bump_goal_delivery_fail(sid, word, path=path)
        elif word == "skip:verify-failed-live":
            goal._bump_goal_delivery_fail(sid, word, path=path, field="dl_live_fails")
        return word
    finally:
        pane_typist.end()
        hold(sid, None, path=path)
