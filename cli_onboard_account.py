"""cli_onboard_account.py — onboard-project steps for a project ACCOUNT host (#1425).

`onboard-project <path> --host <account>@<box>` reaches the project dir as the
account (#1184). Three things differ from a host-login onboarding:

  * the repo is created HERE, with the owner's gh: the account has no
    gh login over a non-login ssh, and its App bot cannot create an owner repo.
    The account only gets `origin` and pushes with its own App token;
  * the onboarding commits use the owner's noreply identity when the repo has
    none (a fresh account carries no git identity, the commit failed);
  * the registry row records the BOX (`dev1`), never the ssh target name.
"""
import cli_git_identity
import cli_onboard_visibility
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


def declared_repo(account, name):
    """`owner/repo` the account declares, else `owner/<name>`."""
    import cli_account_bootstrap as boot
    repo = boot.SERVICE_ACCOUNTS.get(account, {}).get("repo") if account else None
    return repo or "%s/%s" % (GITHUB_OWNER, name)


def create_account_remote(path, name, visibility, host, run=None, account=None):
    """Create the repo, public or private as the owner chose, with this box's gh
    and give the account `origin`; `step_push` pushes later. An existing repo is
    reused only when it is what the owner chose. `(status, detail)`."""
    target = declared_repo(account, name)
    r = _gh(["repo", "create", target, "--" + visibility], run=run)
    if r.returncode != 0 and "already exists" not in (r.stderr or ""):
        return "skipped", "gh repo create %s: %s" % (target, (r.stderr or "").strip())
    if r.returncode != 0:
        now, why = cli_onboard_visibility.visibility_of(target, run=run)
        if now != visibility:
            return "skipped", "%s exists and is %s, not %s: ask the owner" % (
                target, now or "unreadable (%s)" % why, visibility)
    url = "https://github.com/%s.git" % target
    a = _git(path, ["remote", "add", "origin", url], host=host, run=run)
    if a.returncode != 0:
        return "skipped", "%s; origin not set: %s" % (target, (a.stderr or "").strip())
    return "applied", "%s %s, origin set%s" % (
        "reused" if r.returncode else "created", target,
        cli_onboard_visibility.guard_outside_runs(target, visibility, run))


def step_push(path, host, run=None, dry_run=False):
    """Push every local branch `origin` lacks, as the account (its App token).
    Runs after the branch step, so a fresh `dev` goes up too, and a re-run
    retries a push that failed before."""
    heads = _git(path, ["ls-remote", "--heads", "origin"], host=host, run=run)
    local = _git(path, ["for-each-ref", "--format=%(refname:short)", "refs/heads"],
                 host=host, run=run)
    if heads.returncode != 0 or local.returncode != 0:
        return {"step": "push", "status": "skipped",
                "detail": "cannot read branches: " + (heads.stderr or local.stderr or "").strip()}
    remote = {ln.rsplit("refs/heads/", 1)[-1] for ln in heads.stdout.splitlines() if ln.strip()}
    missing = [b for b in local.stdout.split() if b not in remote]
    if not missing:
        return {"step": "push", "status": "satisfied", "detail": "origin has every branch"}
    if dry_run:
        return {"step": "push", "status": "would-apply", "detail": "would push " + ", ".join(missing)}
    p = _git(path, ["push", "-u", "origin", *missing], host=host, run=run)
    if p.returncode != 0:
        return {"step": "push", "status": "applied-unpushed",
                "detail": "push of %s failed (declare the repo on the account and re-mint "
                          "its token): %s" % (", ".join(missing), (p.stderr or "").strip())}
    return {"step": "push", "status": "applied", "detail": "pushed " + ", ".join(missing)}
