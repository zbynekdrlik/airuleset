"""Job 59 (#1578) — the credit all AI keys share is read once a day, the places of the keys once a week.

The credit of the OpenRouter account ran out on 26.12.2026 without a warning and every AI
function stopped. The job runs only where the management key lies (the controller). When the
credit does not last another week like the last one, ONE ticket says so, for airuleset and not
for the owner: he pays only after a review of what the money went on (#1658, his decision of
1.1.2027), and nothing tops itself up. The ticket follows the daily reading and closes after a
top-up. Soniox has the same and a ticket of its own. The
owner's page of all costs (``cli_ai_costs.py``, daily) and the weekly search (``cli_ai_keys.py
where --ticket``) take minutes, so each runs as its own transient unit; once a day a look at the
page's age notices a unit that fails every time. One step a sweep.
"""
import datetime as dt
import os
import sys
from pathlib import Path

import cli_ai_costs
import cli_ai_keys

STATE_KEY = "ai_credit"
TITLE = "The OpenRouter credit runs out"
SONIOX_TITLE = "The Soniox credit runs out"
LATE_TITLE = "The page of the AI costs is not made any more"
DAY_S = 86400
SEARCH_S = 7 * DAY_S     # after the last search that reached its ticket; one that did not is tried again a day later
RETRY_S = 3600           # after a failed step
MIN_BUDGET_S = 45        # two requests of at most 15 s and a gh call
SEARCH_MAX_S = 3600      # all boxes at once, each at most 30 minutes
REPO = Path(__file__).resolve().parent.parent


def _launch(unit, *argv):
    from watchdog import user_unit
    from watchdog.disk_guard_escalation import running_under_pytest
    if running_under_pytest():
        return False, "not started under test"
    return user_unit.launch(unit, str(REPO), [sys.executable, *argv], SEARCH_MAX_S)


def _credit(now, ask, gh, dry_run):
    _bought, left = cli_ai_keys.credit(ask)
    rows = cli_ai_keys.spend(ask, ["api_key_id"], 7, dt.datetime.fromtimestamp(now, dt.timezone.utc))
    return _tell("OpenRouter", TITLE, "https://openrouter.ai/settings/credits", left, sum(r["total_usage"] for r in rows), gh, dry_run)


def _soniox(now, org, gh, dry_run):
    left, week, refilled = cli_ai_keys.soniox_credit(org, dt.datetime.fromtimestamp(now, dt.timezone.utc))
    return _tell("Soniox", SONIOX_TITLE, "https://console.soniox.com, Organization, Billing", left, week, gh, dry_run, refilled)


def _tell(service, title, place, left, week, gh, dry_run, refilled=False):
    text = None if refilled else cli_ai_keys.warning(left, week, service)
    line = "ai-credit: %s %.2f USD left, %.2f USD in the last week, " % (service, left, week)
    if dry_run:
        return line + "would say: %s" % text
    body = text and (text[0].upper() + text[1:] + ". All projects with a key of %s share it.\n\n"
                     "A review comes before any question to the owner (#1658): `python3 cli_ai_costs.py text` shows what the money went on. What cost the "
                     "most since the last review, why, and what can be cheaper goes to the projects and into `~/.claude/ai-costs-review.json`, which his "
                     "page shows. Only then is he asked, once, with that review, for one top-up on %s. Never for an automatic one.\n\n"
                     "This text follows the daily reading and the ticket closes by itself." % (service, place))
    return line + cli_ai_keys.ticket(gh, title, body)


def _late(now, made_at, gh, dry_run):
    days = (now - made_at) / DAY_S
    if dry_run:
        return "ai-credit: the page of the costs is %.1f days old" % days
    body = None if days <= 2 else ("%s. `cli_ai_costs.py` fails or is killed, and with it the tickets for a project that spends too much. The reason is in "
                                   "`journalctl --user -u airuleset-ai-costs`." % ("It is %d days old" % days if made_at else "It was never made"))
    return "ai-credit: page of the costs: " + cli_ai_keys.ticket(gh, LATE_TITLE, body)


def _age_of(name):
    try:
        return os.path.getmtime(os.path.expanduser(name))
    except OSError:
        return 0


def _there(name):
    return os.path.exists(os.path.expanduser(name))


def run_job(now, state, persist=lambda: None, ask=None, gh=None, launch=None, present=None, searched=None, dry_run=False, org=None, soniox=None, written=None):
    """Log lines of the step that was due. A failed one is raised (the registry logs it) and tried again in an hour."""
    if present is None:
        present = _there(cli_ai_keys.KEY_FILE)
    if soniox is None:
        soniox = _there(cli_ai_keys.SONIOX_ORG_FILE)
    due = dict(state.get(STATE_KEY) or {})
    # what a unit of its own does counts from its result: that it was started says nothing
    written = _age_of(cli_ai_costs.PAGE) if written is None else written
    made = {"page": written + DAY_S, "places": (_age_of(cli_ai_keys.FOUND) if searched is None else searched) + SEARCH_S}
    here = {"credit": present, "soniox": soniox, "page": present and soniox, "late": present and soniox, "places": present}
    step = next((s for s, there in here.items() if there and now >= max(due.get(s, 0), made.get(s, 0))), None)
    if not step:
        return []
    if not dry_run:             # saved before the step: a sweep that is killed in it does not repeat it every minute
        state[STATE_KEY] = due
        due[step] = now + RETRY_S
        if step == "page":
            due.setdefault("late", now + DAY_S)
        persist()
    if step in ("credit", "soniox", "late"):
        from watchdog import disk_guard_exhausted
        gh, done = gh or disk_guard_exhausted.default_gh, True
        said = (_credit(now, ask or cli_ai_keys.router, gh, dry_run) if step == "credit" else
                _soniox(now, org or cli_ai_keys.soniox_org, gh, dry_run) if step == "soniox" else _late(now, written, gh, dry_run))
    else:
        what, *argv = {"page": ("the owner's page of the costs", "airuleset-ai-costs", str(REPO / "cli_ai_costs.py")),
                       "places": ("search for misplaced keys", "airuleset-ai-keys-where", str(REPO / "cli_ai_keys.py"), "where", "--ticket")}[step]
        if dry_run:
            return ["ai-credit: would start: " + what]
        done, why = (launch or _launch)(*argv)
        said = "ai-credit: %s: %s" % (what, why)
    if done and step != "page":
        due[step] = now + DAY_S
    return [said]
