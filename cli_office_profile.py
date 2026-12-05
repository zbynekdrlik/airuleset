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
    """The declared role file (repo-relative) of ``user``, else None. A broken
    declaration table RAISES: falling back to "no role" would hand a work
    account the developer profile, the leak #1432 closes."""
    import cli_account_bootstrap as bootstrap
    role = (bootstrap.SERVICE_ACCOUNTS.get(user) or {}).get("role")
    return role if isinstance(role, str) else None


def _current_user():
    import pwd
    return pwd.getpwuid(os.getuid()).pw_name


def _home():
    """The account's passwd home — never ``$HOME`` (identity comes from pwd)."""
    import pwd
    return pwd.getpwuid(os.getuid()).pw_dir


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
    holds the role; False = no role (a managed leftover is removed), a refused
    declaration, or a foreign file was kept."""
    user = user or _current_user()
    import cli_account_bootstrap as bootstrap
    import cli_account_policy as policy
    if user not in bootstrap.SERVICE_ACCOUNTS:
        return False
    spec = bootstrap.account_spec(user)
    project_dir = spec.get("project_dir")
    if not project_dir:
        return False
    target = Path(home or _home()) / project_dir / "CLAUDE.md"
    role = role_for(user)
    if not role:
        if target.is_file() and MARKER in target.read_text(encoding="utf-8", errors="replace"):
            target.unlink()
            print("  role: removed %s (no role declared any more)" % target)
        return False
    errs = policy.validate_role(spec)
    if errs:
        print("  role: %s refused — %s" % (user, "; ".join(errs)), file=sys.stderr)
        return False
    want = MARKER + "\n\n" + (REPO_DIR / role).read_text(encoding="utf-8")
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
    _atomic_write(target, want)
    print("  role: wrote %s from %s" % (target, role))
    return True


def _atomic_write(target, text):
    import tempfile
    fd, tmp = tempfile.mkstemp(dir=str(target.parent), prefix=".CLAUDE.md.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp, 0o644)
        os.replace(tmp, target)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def maybe_install_role():
    """``install_role`` for ``airuleset.py install``: never raises."""
    try:
        return install_role()
    except Exception as e:  # noqa: BLE001 — install must go on, but loudly
        print("  role install error (non-fatal): %s" % e, file=sys.stderr)
        return False


def synced_plugins_off(settings, user=None, home=None):
    """#1432 (owner 5.12.: "100 skills loaded" on sn-david): for a role account,
    every claude.ai-synced plugin (`~/.claude/plugins/synced/<org>/<name>/`, sales,
    legal, marketing ...) gets `"<name>@synced": false` in `enabledPlugins`, at every
    install, so a plugin synced later goes off too. Pure on `settings` (a copy is
    returned); never raises: on any failure the settings go on unchanged."""
    try:
        user = user or _current_user()
        if not role_for(user):
            return settings
        base = Path(home or _home()) / ".claude" / "plugins" / "synced"
        names = sorted({p.name for org in (base.iterdir() if base.is_dir() else ())
                        if org.is_dir() for p in org.iterdir() if p.is_dir()})
        if not names:
            return settings
        enabled = dict(settings.get("enabledPlugins") or {})
        for n in names:
            enabled[n + "@synced"] = False
        print("    settings.json: %d claude.ai-synced plugin(s) off for work account %s (#1432)"
              % (len(names), user))
        return dict(settings, enabledPlugins=enabled)
    except Exception as e:  # noqa: BLE001 — never abort the settings reconcile
        print("    synced-plugins: not switched (non-fatal): %s: %s" % (type(e).__name__, e),
              file=sys.stderr)
        return settings
