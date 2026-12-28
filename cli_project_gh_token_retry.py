#!/usr/bin/env python3
"""#1452: re-mint a project account's GitHub token within minutes of a failure.

The main `project-gh-token.timer` mints every account every 30 min and a token
lives 60 min, so two failed ticks already outlive the token (songplayer@dev1,
7.12.2026: its memory slice was throttled ~85 min, three ssh deliveries timed
out, gh returned 401). This retry unit runs every 5 min and mints ONLY the
accounts that are due: no state yet, a failed last mint, or a token expiring
within ``DUE_MARGIN_S``. A healthy fleet costs a state-file read per account
and no GitHub call. Pending/paused accounts are never contacted (#1267).
"""
import calendar
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import cli_project_gh_token as pgt  # noqa: E402

DUE_MARGIN_S = 25 * 60     # under the main timer's 30-min cadence: no double mint
SERVICE_UNIT = "project-gh-token-retry.service"
TIMER_UNIT = "project-gh-token-retry.timer"

_SERVICE = """\
# airuleset project-gh-token retry — systemd --user service (managed by
# airuleset, #1452). Mints only the project accounts whose last mint failed or
# whose token expires soon. Controller only. Re-run `airuleset.py install`.

[Unit]
Description=airuleset project-gh-token retry — re-mint failed or expiring project tokens
Documentation=https://github.com/zbynekdrlik/airuleset/issues/1452

[Service]
Type=oneshot
SyslogIdentifier=project-gh-token-retry
ExecStart=/usr/bin/env python3 {repo_dir}/cli_project_gh_token_retry.py
TimeoutStartSec=240
"""

_TIMER = """\
# airuleset project-gh-token retry — systemd --user timer (managed by
# airuleset, #1452). Every 5 min; a no-op while every token is fresh.

[Unit]
Description=Retry failed or expiring project-account GitHub tokens every 5 minutes

[Timer]
OnBootSec=3min
OnUnitActiveSec=5min
AccuracySec=30s
Persistent=false
Unit={service}

[Install]
WantedBy=timers.target
"""


def units(repo_dir):
    """The (name, text) unit pair `setup_timer` installs beside the main one."""
    return ((SERVICE_UNIT, _SERVICE.format(repo_dir=repo_dir)),
            (TIMER_UNIT, _TIMER.format(service=SERVICE_UNIT)))


def _is_pending(account):
    import cli_account_bootstrap as bootstrap
    return bootstrap.is_pending(account)


def _expires_epoch(value):
    try:
        return calendar.timegm(time.strptime(value, "%Y-%m-%dT%H:%M:%SZ"))
    except (TypeError, ValueError):
        return None


def is_due(state, now):
    """True when the account needs a mint now. A missing, failed or
    unreadable record is due: retrying costs one mint, missing it costs
    the account its token."""
    if not isinstance(state, dict) or state.get("ok") is not True:
        return True
    starts = state.get("starts") if isinstance(state.get("starts"), dict) else {}      # #1608
    if any(not st.get("ok") for st in starts.values()):
        return True
    ends = [_expires_epoch(st.get("expires_at")) for st in (state, *starts.values())]
    return any(exp is None or exp - now < DUE_MARGIN_S for exp in ends)


def due_accounts(accounts, *, now, directory=None):
    return [a for a in accounts
            if not _is_pending(a) and is_due(pgt.read_state(a, directory), now)]


def run(*, now=None, directory=None, mint=None):
    now = int(time.time()) if now is None else int(now)
    mint = mint or pgt.mint_account
    due = due_accounts(pgt.github_app_accounts(), now=now, directory=directory)
    if not due:
        print("project-gh-token retry: every token is fresh, nothing to mint")
        return 0
    print("project-gh-token retry: due: %s" % ", ".join(due))
    rc = 0
    for acct in due:
        if mint(acct, now=now, state_dir=directory) != 0:
            rc = 1
    return rc


def main():
    import airuleset
    airuleset._watchdog_path_fix()   # a systemd PATH lacks ~/.local/bin (#1178 c)
    if os.environ.get("PYTEST_CURRENT_TEST"):
        print("project-gh-token retry: refused under pytest (real mints)", file=sys.stderr)
        return 2
    return run()


if __name__ == "__main__":
    sys.exit(main())
