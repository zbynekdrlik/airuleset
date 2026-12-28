"""The token with which the CI of one project starts a workflow of another one (#1608).

A release of restreamer or mediabox waits for the rig's release test, which is a workflow
of dcontroller. The `GITHUB_TOKEN` of a run reads the runs and artifacts of another public
repository, but starts nothing there. So the controller mints one for each repository an
account declares under ``starts_runs_in``: scoped to that repository, Actions: write and
nothing else, an hour long, every 30 minutes (``project-gh-token.timer``), and keeps it as
the secret ``START_<REPOSITORY>_TOKEN`` of the caller's own repository. Nobody makes a
personal token for it (the owner, 31.10.2026, #1241).

It has at least half an hour left when a job begins: the caller uses it for the start alone,
as the first step, and reads the run and its artifact with ``github.token``. Stdlib only;
``cli_project_gh_token`` is imported lazily, so its functions stay patchable there.
"""
import re
import subprocess
import sys

START_PERMISSIONS = {"actions": "write", "metadata": "read"}


def secret_name(target):
    """``zbynekdrlik/dcontroller`` -> ``START_DCONTROLLER_TOKEN``."""
    return "START_%s_TOKEN" % re.sub(r"[^A-Z0-9]", "_", target.split("/", 1)[1].upper())


def mint_start_tokens(account, repo, installation, jwt, now, *, targets=(), urlopen=None, run=None):
    """Mint and set one secret of ``repo`` per target. Returns ``(rc, records)``; the records
    hold no token. One failure is loud (rc 1) and never stops the others."""
    import cli_project_ci_sync as ci_sync
    import cli_project_gh_token as pgt
    rc, records = 0, {}
    for target in targets:
        name = secret_name(target)
        try:
            minted = pgt.mint_token(installation, target, jwt, permissions=START_PERMISSIONS, urlopen=urlopen)
            ci_sync.set_secret(repo, name, minted["token"].encode(), run or subprocess.run)
        except Exception as e:  # noqa: BLE001 — the project token is already live
            # the text of these two never carries a token, any other may
            why = str(e) if isinstance(e, (pgt.MintError, ci_sync.SyncError)) else "unexpected %s" % type(e).__name__
            print("project-gh-token: %s: FAILED %s — %s" % (account, name, why), file=sys.stderr)
            rc, records[target] = 1, {"ok": False, "name": name, "at": pgt._iso(now), "error": why}
        else:
            print("project-gh-token: %s: %s set on %s, starts runs in %s, expires %s"
                  % (account, name, repo, target, minted["expires_at"]))
            records[target] = {"ok": True, "name": name, "expires_at": minted["expires_at"], "minted_at": pgt._iso(now)}
    return rc, records
