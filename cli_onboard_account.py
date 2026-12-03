"""cli_onboard_account.py — onboard-project steps for a project ACCOUNT host (#1425).

`onboard-project <path> --host <account>@<box>` reaches the project dir as the
account (#1184). Three things differ from a host-login onboarding:

  * the private repo is created HERE, with the owner's gh: the account has no
    gh login over a non-login ssh, and its App bot cannot create an owner repo.
    The account only gets `origin` and pushes with its own App token;
  * the onboarding commits use the owner's noreply identity when the repo has
    none (a fresh account carries no git identity, the commit failed);
  * the registry row records the BOX (`dev1`), never the ssh target name.
"""
import cli_git_identity
from cli_onboard_exec import _gh, _git

GITHUB_OWNER = cli_git_identity.OWNER_GH_LOGIN


def account_box(host, account):
    """The box an account lives on when `host` is that account's REMOTE_HOSTS
    name, else `host` unchanged (a host-login onboarding)."""
    import cli_account_bootstrap as boot
    if not account or account not in boot.SERVICE_ACCOUNTS:
        return host
    remote = boot.account_remote(account) or {}
    if host and host == remote.get("name"):
        return boot.account_spec(account)["host"]
    return host


def is_account_host(host, account):
    return bool(host) and account_box(host, account) != host


def commit_identity_args(path, host=None, run=None):
    """`-c user.name/-c user.email` for the owner's noreply identity when the
    repo has no effective identity of its own; [] otherwise."""
    if _git(path, ["config", "user.email"], host=host, run=run).returncode == 0:
        return []
    name, email = cli_git_identity.owner_identity()
    return ["-c", "user.name=%s" % name, "-c", "user.email=%s" % email]


def create_account_remote(path, name, host, run=None):
    """Create the private repo with this box's gh, give the account `origin`,
    then push from the account. Returns `(status, detail)`."""
    target = "%s/%s" % (GITHUB_OWNER, name)
    r = _gh(["repo", "create", target, "--private"], run=run)
    if r.returncode != 0:
        return "skipped", "gh repo create %s: %s" % (target, (r.stderr or "").strip())
    url = "https://github.com/%s.git" % target
    a = _git(path, ["remote", "add", "origin", url], host=host, run=run)
    if a.returncode != 0:
        return "skipped", "created %s; origin not set: %s" % (target, (a.stderr or "").strip())
    p = _git(path, ["push", "-u", "origin", "--all"], host=host, run=run)
    if p.returncode != 0:
        return ("applied-unpushed",
                "created %s, origin set; push pending (declare the repo on the account "
                "and re-mint its token): %s" % (target, (p.stderr or "").strip()))
    return "applied", "created %s, origin set, pushed from the account" % target
