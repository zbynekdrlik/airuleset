"""Job 43 (#1585) — once a month, and when the managed model changes, ``cli_usage.py --ticket`` looks which parts of airuleset nobody uses.

Only on the controller, which holds the keys to the accounts. The look takes minutes, so it runs as its own transient
unit. Its predecessor failed every day for three months and only its own log knew: a review that is due and has not
reached its ticket for three days is a ticket itself.
"""
import sys
from pathlib import Path

import cli_usage

STATE_KEY = "usage_review"
DAY_S = 86400
EVERY_S = 30 * DAY_S
SILENT_S = 3 * DAY_S
MAX_S = 2 * 3600
MIN_BUDGET_S = 45
FAILED = "The monthly look at what airuleset ships does not finish"
REPO = Path(__file__).resolve().parent.parent


def _launch(*argv):
    from watchdog import user_unit
    from watchdog.disk_guard_escalation import running_under_pytest
    if running_under_pytest():
        return False, "not started under test"
    return user_unit.launch("airuleset-usage-review", str(REPO), [sys.executable, *argv], MAX_S)


def run_job(now, state, persist=lambda: None, here=None, last=None, gh=None, launch=None, dry_run=False):
    """Log lines of a sweep in which something was due. ``state``: {"since": when the review became due, "next": the next try}."""
    if here is None:
        import cli_controller_tunnel
        here = cli_controller_tunnel.is_controller_account()
    if not here or now < (state.get(STATE_KEY) or {}).get("next", 0):
        return []
    last = cli_usage.last_review() if last is None else last
    from cli_ai_keys import ticket
    from watchdog import disk_guard_exhausted
    gh, waited = gh or disk_guard_exhausted.default_gh, state.get(STATE_KEY)
    if last.get("model") == cli_usage.managed_model() and now < last.get("when", 0) + EVERY_S:
        if not waited or dry_run:
            return []
        waited["next"] = now + DAY_S
        persist()
        said = ["usage-review: done, " + ticket(gh, FAILED, None)]
        del state[STATE_KEY]        # after the ticket: one that did not close is tried again the next day
        persist()
        return said
    if dry_run:
        return ["usage-review: would look which parts of airuleset nobody uses"]
    due = state[STATE_KEY] = {"since": (waited or {}).get("since", now), "next": now + DAY_S}
    if persist() is False:      # before the step, so that a killed sweep does not repeat it every minute; unsaved, it would
        return ["usage-review: the state cannot be saved, not started"]
    said = ["usage-review: %s" % (launch or _launch)(str(REPO / "cli_usage.py"), "--ticket")[1]]
    if now - due["since"] >= SILENT_S:
        said.append("usage-review: " + ticket(gh, FAILED, "It has been due for %d days and has not reached its ticket (#1585). `journalctl --user -u airuleset-usage-review` "
                                              "on the controller shows why; this ticket closes by itself after the next one that does." % ((now - due["since"]) // DAY_S)))
    return said
