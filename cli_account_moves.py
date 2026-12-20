"""#1493 — known Claude logins never stop a session at the account-switch dialog.

A claudy switch changes the login under a RUNNING Claude Code session. Its
next send then stops at "This session belongs to another account" (Exit /
Change login / Copy and continue / Continue, and don't ask again) unless
`~/.claude.json` holds `approvedAccountMoves["login:<acct>:<org>>login:<acct>:<org>"]
= true` for that move (the key the "don't ask again" choice writes; no setting
or environment variable turns the check off). A resume of another login's
conversation does not ask (probed on 2.1.353).

Every install adds the missing moves among the logins this account already
knows: each (account, organization) in `knownAccounts` plus the current
`oauthAccount`. It never changes a key that is there (an owner's choice wins,
#1492) and writes only when something was missing. A login the account has
never seen is claudy's to approve at switch time (it alone knows the pair).
"""
import json
import os
import sys
from pathlib import Path

from cli_playwright_mcp import _atomic_write_text

KEY = "approvedAccountMoves"


def _login(acct, org):
    """`login:<acct>:<org>`, or None for an id that could break the key."""
    if not (isinstance(acct, str) and isinstance(org, str) and acct and org):
        return None
    if any(c in s for s in (acct, org) for c in ":> \t\n"):
        return None
    return "login:%s:%s" % (acct, org)


def known_logins(cfg):
    """Every login this account knows, in a stable order."""
    out = []
    known = cfg.get("knownAccounts")
    if isinstance(known, dict):
        for acct, info in known.items():
            orgs = info.get("organizations") if isinstance(info, dict) else None
            if isinstance(orgs, dict):
                out.extend(_login(acct, org) for org in orgs)
    oa = cfg.get("oauthAccount")
    if isinstance(oa, dict):
        out.append(_login(oa.get("accountUuid"), oa.get("organizationUuid")))
    seen = []
    for lg in out:
        if lg and lg not in seen:
            seen.append(lg)
    return seen


def missing_moves(cfg):
    """{move: True} for each ordered pair of known logins with no key yet."""
    if not isinstance(cfg, dict):
        return {}
    have = cfg.get(KEY, {})
    if not isinstance(have, dict):
        return {}
    logins = known_logins(cfg)
    return {"%s>%s" % (a, b): True for a in logins for b in logins
            if a != b and "%s>%s" % (a, b) not in have}


def reconcile_account_moves(path=None):
    """Add the missing moves to `path` (default `~/.claude.json`).

    Returns the number added (0 = nothing to do, no write), or None when the
    file is unreadable / not a JSON object (left untouched). An OSError on the
    write propagates; the caller reports it."""
    path = Path(path) if path else Path.home() / ".claude.json"
    if not path.exists():
        return 0
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    add = missing_moves(data)
    if not add:
        return 0
    mode = path.stat().st_mode & 0o7777
    data.setdefault(KEY, {}).update(add)
    # ensure_ascii=False: Claude Code writes literal UTF-8 (#1048 lesson).
    _atomic_write_text(path, json.dumps(data, indent=2, ensure_ascii=False) + "\n")
    path.chmod(mode)
    return len(add)


def install_step(path=None):
    """Install step 6b-4: best-effort, never raises; True when the file is fine.

    Under pytest the default path (the real ~/.claude.json) is skipped: install
    tests run cmd_install with only CLAUDE_DIR patched (#1196 pattern)."""
    if path is None and os.environ.get("PYTEST_CURRENT_TEST"):
        return True
    try:
        n = reconcile_account_moves(path)
    except Exception as e:  # noqa: BLE001 — a backstop must never break the install
        print("    WARN: account-move approvals not written (%s)" % ascii(e), file=sys.stderr)
        return False
    if n is None:
        print("    WARN: account-move approvals skipped: ~/.claude.json unreadable",
              file=sys.stderr)
        return False
    if n:
        print("    account-move approvals: %d added (#1493)" % n)
    return True
