"""#1432 — non-developer WORK accounts (a person working in a business system,
not writing code): the office profile, the office skills and the managed role.

An account declares ``role: "roles/<acct>.md"`` in
``cli_account_bootstrap.SERVICE_ACCOUNTS``. For such an account ``install``:

- builds ``~/.claude/CLAUDE.md`` from ``profiles/office.profile`` instead of the
  universal developer profile (``profile_entries``);
- links only ``OFFICE_SKILLS`` (``filter_skills``);
- writes the role to ``~/<project_dir>/CLAUDE.md`` with ``MARKER``
  (``install_role``). A CLAUDE.md without the marker is someone's own file and
  is never overwritten.

Every other account is byte-unchanged. Owner 4.12.2026 (sn-david answered
"Zatiaľ nemám žiadnu úlohu ... Kód: písať"): "ty si airuleset a mas sa starat
aby claudes maly pravidla".
"""
import os
import sys
from pathlib import Path

REPO_DIR = Path(__file__).resolve().parent
OFFICE_PROFILE = REPO_DIR / "profiles" / "office.profile"
OFFICE_SKILLS = ("user-questions-slovak", "deliver-files-as-urls", "view-image-urls")
MARKER = "<!-- airuleset-managed role (#1432): edit roles/<account>.md in airuleset, never here -->"


def role_for(user):
    """The declared role file (repo-relative) of ``user``, else None."""
    try:
        import cli_account_bootstrap as bootstrap
        raw = bootstrap.SERVICE_ACCOUNTS.get(user) or {}
    except Exception:  # noqa: BLE001 — no declaration table = no role
        return None
    role = raw.get("role")
    return role if isinstance(role, str) else None


def _current_user():
    import pwd
    return pwd.getpwuid(os.getuid()).pw_name


def profile_entries(user, universal):
    """The profile entries ``install`` renders ``~/.claude/CLAUDE.md`` from."""
    from cli_config import parse_profile
    return parse_profile(OFFICE_PROFILE if role_for(user or _current_user()) else universal)


def filter_skills(user, names):
    """``names`` narrowed to the office skills for a role account."""
    if not role_for(user):
        return names
    return [n for n in names if n in OFFICE_SKILLS]


def install_role(user=None, home=None):
    """Write the role to ``<home>/<project_dir>/CLAUDE.md``. True = the file now
    holds the role; False = no role declared, or a foreign file was kept."""
    user = user or _current_user()
    role = role_for(user)
    if not role:
        return False
    import cli_account_bootstrap as bootstrap
    project_dir = bootstrap.account_spec(user).get("project_dir")
    if not project_dir:
        print("  role: %s declares a role but no project_dir — skipped" % user, file=sys.stderr)
        return False
    body = (REPO_DIR / role).read_text(encoding="utf-8")
    want = MARKER + "\n\n" + body
    target = Path(home or os.path.expanduser("~")) / project_dir / "CLAUDE.md"
    if target.exists():
        have = target.read_text(encoding="utf-8", errors="replace")
        if MARKER not in have:
            print("  role: %s has its own CLAUDE.md (no airuleset marker) — kept, "
                  "role NOT installed" % target, file=sys.stderr)
            return False
        if have == want:
            print("  role: %s unchanged" % target)
            return True
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(".CLAUDE.md.tmp-1432")
    tmp.write_text(want, encoding="utf-8")
    os.replace(tmp, target)
    print("  role: wrote %s from %s" % (target, role))
    return True


def maybe_install_role():
    """``install_role`` for ``airuleset.py install``: never raises."""
    try:
        return install_role()
    except Exception as e:  # noqa: BLE001 — install must go on, but loudly
        print("  role install error (non-fatal): %s" % e, file=sys.stderr)
        return False
