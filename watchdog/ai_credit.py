"""Job 59 (#1578) — the credit all AI keys share is read once a day, the places of the keys once a week.

The credit of the OpenRouter account ran out on 26.12.2026 without a warning and every AI
function stopped. The job runs only where the management key lies (the controller). When the
credit does not last another week like the last one, ONE ticket labelled ``needs-owner-action``
says so: the owner sees it as ``U`` in the footer and the session asks him. The ticket follows
the daily reading and closes after a top-up. The weekly search takes minutes, so it runs as its
own transient unit (``cli_ai_keys.py where --ticket``). One step a sweep.
"""
import datetime as dt
import os
import sys
from pathlib import Path

import cli_ai_keys

STATE_KEY = "ai_credit"
TITLE = "The OpenRouter credit runs out"
DAY_S = 86400
SEARCH_S = 7 * DAY_S     # after the last search that reached its ticket; one that did not is tried again a day later
RETRY_S = 3600           # after a failed step
MIN_BUDGET_S = 45        # two requests of at most 15 s and a gh call
SEARCH_MAX_S = 3600      # all boxes at once, each at most 30 minutes
REPO = Path(__file__).resolve().parent.parent


def _launch(*argv):
    from watchdog import user_unit
    from watchdog.disk_guard_escalation import running_under_pytest
    if running_under_pytest():
        return False, "not started under test"
    return user_unit.launch("airuleset-ai-keys-where", str(REPO), [sys.executable, *argv], SEARCH_MAX_S)


def _credit(now, ask, gh, dry_run):
    _bought, left = cli_ai_keys.credit(ask)
    rows = cli_ai_keys.spend(ask, ["api_key_id"], 7, dt.datetime.fromtimestamp(now, dt.timezone.utc))
    week = sum(r["total_usage"] for r in rows)
    text = cli_ai_keys.warning(left, week)
    line = "ai-credit: %.2f USD left, %.2f USD in the last week, " % (left, week)
    if dry_run:
        return line + "would say: %s" % text
    body = text and (text[0].upper() + text[1:] + ". All projects with an OpenRouter key share it. The owner tops it up on "
                     "https://openrouter.ai/settings/credits; this text follows the daily reading and the ticket closes by itself.")
    return line + cli_ai_keys.ticket(gh, TITLE, body, "needs-owner-action")


def _searched():
    try:
        return os.path.getmtime(os.path.expanduser(cli_ai_keys.FOUND))
    except OSError:
        return 0


def run_job(now, state, persist=lambda: None, ask=None, gh=None, launch=None, present=None, searched=None, dry_run=False):
    """Log lines of the step that was due. A failed one is raised (the registry logs it) and tried again in an hour."""
    if present is None:
        present = os.path.exists(os.path.expanduser(cli_ai_keys.KEY_FILE))
    due = dict(state.get(STATE_KEY) or {})
    search_at = max(due.get("places", 0), (_searched() if searched is None else searched) + SEARCH_S)
    step = "credit" if now >= due.get("credit", 0) else "places" if now >= search_at else None
    if not present or not step:
        return []
    if not dry_run:             # saved before the step: a sweep that is killed in it does not repeat it every minute
        state[STATE_KEY] = due
        due[step] = now + RETRY_S
        persist()
    if step == "credit":
        from watchdog import disk_guard_exhausted
        said, done = _credit(now, ask or cli_ai_keys.router, gh or disk_guard_exhausted.default_gh, dry_run), True
    elif dry_run:
        return ["ai-credit: would search for misplaced keys"]
    else:
        done, why = (launch or _launch)(str(REPO / "cli_ai_keys.py"), "where", "--ticket")
        said = "ai-credit: search for misplaced keys: %s" % why
    if done:
        due[step] = now + DAY_S
    return [said]
