"""Job 58 (#1578) — the credit all AI keys share is read once a day, the places of the keys once a week.

The credit of the OpenRouter account ran out on 26.12.2026 without a warning and every AI
function stopped. The job runs only where the management key lies (the controller). When the
credit lasts less than a week at the rate of the last seven days, it files ONE ticket labelled
``needs-owner-action``: the owner sees it as ``U`` in the footer and the session asks him. The
weekly search takes minutes, so it runs as its own transient unit (``cli_ai_keys.py where``).
"""
import datetime as dt
import os
import sys
from pathlib import Path

import cli_ai_keys

STATE_KEY = "ai_credit"
TITLE = "The OpenRouter credit runs out"
DAY_S = 86400
RETRY_S = 3600           # after a failed reading
MIN_BUDGET_S = 65        # two requests of at most 30 s
SEARCH_MAX_S = 7200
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
    line = "ai-credit: %.2f USD left, %.2f USD in the last week" % (left, week)
    if not text:
        return line
    if dry_run:
        return line + ", would file: " + text
    body = "\n".join([text[0].upper() + text[1:] + ". All projects with an OpenRouter key share it.", "", "| Key | last 7 days, USD |", "|---|---|"]
                     + ["| %s | %.2f |" % (r["api_key_id"], r["total_usage"]) for r in rows]
                     + ["", "- [ ] The owner tops it up on https://openrouter.ai/settings/credits, or a key gets a lower limit"])
    return line + ", " + cli_ai_keys.file_once(gh, TITLE, body, "needs-owner-action")


def run_job(now, state, ask=None, gh=None, launch=None, present=None, dry_run=False):
    """Log lines of what was due. A failed step is raised (the registry logs it) and tried again in an hour."""
    if present is None:
        present = os.path.exists(os.path.expanduser(cli_ai_keys.KEY_FILE))
    if not present:
        return []
    if gh is None:
        from watchdog.disk_guard_exhausted import default_gh as gh
    due, logs = state.setdefault(STATE_KEY, {}), []
    if now >= due.get("credit", 0):
        due["credit"] = now + RETRY_S
        logs.append(_credit(now, ask or cli_ai_keys.router, gh, dry_run))
        due["credit"] = now + DAY_S
    if now >= due.get("places", 0) and not dry_run:
        started, why = (launch or _launch)(str(REPO / "cli_ai_keys.py"), "where", "--ticket")
        due["places"] = now + (7 * DAY_S if started else RETRY_S)
        logs.append("ai-credit: search for misplaced keys: %s" % why)
    return logs
