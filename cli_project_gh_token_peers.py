"""The tokens a project account gets for OTHER repositories (split from
``cli_project_gh_token`` at its size limit, #1546):

  * ``mint_issues_token``: issues-only, for airuleset (#1199) and for each linked
    peer's repository (#1270);
  * ``mint_peer_tokens``: one per linked peer, and one per ``release_reads`` row of
    the declaration (#1546: a private library the account installs), which also
    carries ``contents: read``, so ``gh release download -R <repo>`` works. GitHub
    has no permission for releases alone: such an account can read the source too.

Never write access to the contents of another project. Stdlib only;
``cli_project_gh_token`` is imported lazily, so its functions stay patchable there.
"""
import sys

RELEASE_READ = {"contents": "read"}


def former_repos(repo):
    """The names ``repo`` had before a rename, as its project declares them (#1187)."""
    import cli_account_bootstrap as bootstrap
    return [f for raw in bootstrap.SERVICE_ACCOUNTS.values()
            if str(raw.get("repo")).lower() == repo.lower() for f in raw.get("former_repos", ())]


def mint_issues_token(account, repo, installation, jwt, remote, now, *,
                      target=None, releases=False, urlopen=None, run=None):
    """#1199: mint + deliver an issues-only token for ``target`` (airuleset, or
    #1270 a linked peer's repo) from the SAME installation. Returns ``(rc,
    record)``; the record is token-free. ``target`` missing from the
    installation (HTTP 404/422, or a project repo under another owner) is ONE
    loud SKIP line with rc 0: it is an owner action, never a failure of the
    project token. Any other failure is loud and rc 1. ``releases`` (#1546) adds
    ``contents: read``."""
    import cli_project_gh_token as pgt
    target = target or pgt.AIRULESET_REPO
    permissions = {**pgt.AIRULESET_PERMISSIONS, **(RELEASE_READ if releases else {})}
    kind = "releases and issues" if releases else "issues"
    owner = target.split("/", 1)[0]
    label = target.split("/", 1)[1]
    settings = pgt.INSTALLATION_SETTINGS_URL % installation
    if repo.split("/", 1)[0].lower() != owner:
        why = ("%s is not in the App installation (the project repo %s is "
               "under another owner)" % (target, repo))
        status = None
    else:
        try:
            minted = pgt.mint_token(installation, target, jwt, permissions=permissions,
                                    urlopen=urlopen)
            pgt.deliver(remote, target, minted["token"],
                        minted["expires_at"], run=run, primary=False)
        except pgt.MintError as e:
            if e.status not in (404, 422):
                print("project-gh-token: %s: FAILED %s %s token — %s"
                      % (account, label, kind, e), file=sys.stderr)
                return 1, {"ok": False, "at": pgt._iso(now), "error": str(e)}
            status = e.status
            why = ("%s is not in the App installation, or the App lacks Issues: "
                   "Read & write%s (%s)" % (target, " or Contents: Read" if releases else "", e))
        else:
            print("project-gh-token: %s: %s %s token delivered to %s, "
                  "expires %s" % (account, label, kind, remote["name"], minted["expires_at"]))
            return 0, {"ok": True, "expires_at": minted["expires_at"],
                       "minted_at": pgt._iso(now)}
    why += (" — OWNER ACTION at %s: add %s under Repository access, and "
            "grant the App Issues: Read & write if it asks" % (settings, label))
    print("project-gh-token: %s: SKIPPED the %s %s token — %s (#1199)"
          % (account, label, kind, why), file=sys.stderr)
    return 0, {"ok": False, "skipped": True, "at": pgt._iso(now), "error": why,
               "status": status}


def mint_peer_tokens(account, repo, installation, jwt, remote, now, *, exclude=(),
                     release_reads=(), urlopen=None, run=None):
    """#1270: an issues-only token per linked peer repo, so a session can file a
    ticket on the project it talks to. One failure never stops the others.
    ``exclude`` = the repos its own token covers: a peer file would shadow it.
    ``release_reads`` (#1546) = the repos whose releases it reads, linked or not."""
    import cli_peer_channel
    import cli_project_gh_token as pgt
    rc, records = 0, {}
    try:
        targets = cli_peer_channel.peer_repos(account)
    except (OSError, ValueError) as e:
        print("project-gh-token: %s: FAILED peer repos — %s" % (account, type(e).__name__),
              file=sys.stderr)
        rc, targets = 1, []            # the libraries below need no link
    targets = list(targets) + [r for r in release_reads if r not in targets]
    for target in (t for t in targets if t not in exclude):
        try:
            one, records[target] = pgt.mint_issues_token(
                account, repo, installation, jwt, remote, now,
                target=target, releases=target in release_reads, urlopen=urlopen, run=run)
        except Exception as e:  # noqa: BLE001 — the project token is already live
            print("project-gh-token: %s: FAILED %s token — unexpected %s"
                  % (account, target, type(e).__name__), file=sys.stderr)
            one, records[target] = 1, {"ok": False, "at": pgt._iso(now),
                                       "error": "unexpected %s" % type(e).__name__}
        rc = rc or one
    return rc, records
