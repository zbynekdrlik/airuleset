"""The token with which the CI of one project starts a workflow of another one (#1608).

A release of restreamer or mediabox waits for the rig's release test, which is a workflow
of dcontroller. The `GITHUB_TOKEN` of a run reads the runs and artifacts of another public
repository, but starts nothing there. So the controller mints one for each repository an
account declares under ``starts_runs_in``: scoped to that repository, Actions: write and
nothing else, an hour long, every 30 minutes (``project-gh-token.timer``). Nobody makes a
personal token for it (the owner, 31.10.2026, #1241).

It is the secret ``START_<REPOSITORY>_TOKEN`` of the ENVIRONMENT ``start-runs`` in the caller's
repository. GitHub reads a repository secret when the run is queued, so a job that starts two
hours later would get a dead one; an environment's secrets are read when the job starts. The
caller's job says ``environment: start-runs``, starts the run as its first step, and reads the
run and its artifact with ``github.token``. Only ``main`` gets into the environment: Actions:
write also approves the runs of a stranger's pull request, and dcontroller's runner stands on
dev1. A tag would let an unmerged commit in. What stays is that whoever pushes to the caller's
``main`` can read it, for an hour.

Stdlib only; ``cli_project_gh_token`` is imported lazily, so its functions stay patchable there.
"""
import json
import re
import subprocess
import sys
import time

START_PERMISSIONS = {"actions": "write", "metadata": "read"}
ENVIRONMENT = "start-runs"
ALLOWED = {("main", "branch")}      # the refs whose jobs may enter it
GH_TIMEOUT_S = 30


def secret_name(target):
    """``zbynekdrlik/dcontroller`` -> ``START_DCONTROLLER_TOKEN``."""
    return "START_%s_TOKEN" % re.sub(r"[^A-Z0-9]", "_", target.split("/", 1)[1].upper())


def secret_names(target):
    """Its own name, then the ones from before a rename (#1623): a caller's workflow reads the old
    one until it is changed."""
    from cli_project_gh_token_peers import former_repos
    return list(dict.fromkeys(secret_name(r) for r in [target, *former_repos(target)]))


def _gh_api(run, args, body=None):
    """``gh api`` with the controller's own login: ``(answer, not found)``; any other failure raises."""
    import cli_project_ci_sync as ci_sync
    path = next(a for a in args if a.startswith("repos/"))
    try:
        r = run(["gh", "api", *args], input=None if body is None else json.dumps(body).encode(),
                capture_output=True, timeout=GH_TIMEOUT_S)
    except (OSError, subprocess.SubprocessError) as e:
        raise ci_sync.SyncError("gh api %s could not run (%s)" % (path, type(e).__name__)) from None
    if r.returncode != 0:
        err = (r.stderr or b"").decode("utf-8", "replace").strip()
        if body is None and "HTTP 404" in err:
            return {}, True
        raise ci_sync.SyncError("gh api %s failed (%s)" % (path, err[-160:]))
    return json.loads(r.stdout or b"{}"), False


def ensure_environment(repo, run):
    """The environment with exactly the doors of ``ALLOWED``; a missing or half-made one is
    finished before a secret goes in, one with another door gets none. One read when it is there."""
    import cli_project_ci_sync as ci_sync
    base = "repos/%s/environments/%s" % (repo, ENVIRONMENT)
    answer, missing = _gh_api(run, [base + "/deployment-branch-policies"])
    have = {(p.get("name"), p.get("type")) for p in answer.get("branch_policies") or []}
    if have - ALLOWED:
        raise ci_sync.SyncError("environment %s of %s also lets in %s" % (
            ENVIRONMENT, repo, ", ".join("%s %s" % (kind, name) for name, kind in sorted(have - ALLOWED, key=str))))
    if have == ALLOWED:
        return
    if missing or not have:
        _gh_api(run, ["-X", "PUT", base, "--input", "-"],
                {"deployment_branch_policy": {"protected_branches": False, "custom_branch_policies": True}})
    for name, kind in sorted(ALLOWED - have):
        _gh_api(run, ["-X", "POST", base + "/deployment-branch-policies", "--input", "-"], {"name": name, "type": kind})


def status_line(account, directory=None, now=None):
    """``starts runs in: N OK; FAILED: <repo> (<why>)`` for ``accounts status``, "" without a row."""
    import cli_project_gh_token as pgt
    starts = (pgt.read_state(account, directory) or {}).get("starts") or {}
    today = pgt._iso(int(time.time()) if now is None else now)
    failed = ["%s (%s)" % (r, st.get("error", "expired")) for r, st in sorted(starts.items())
              if not st.get("ok") or st.get("expires_at", "") < today]
    line = "starts runs in: %d OK" % (len(starts) - len(failed)) + ("; FAILED: %s" % ", ".join(failed) if failed else "")
    return line if starts else ""


def mint_start_tokens(account, repo, installation, jwt, now, *, targets=(), urlopen=None, run=None):
    """Mint and set one environment secret of ``repo`` per target. Returns ``(rc, records)``; the records
    hold no token. One failure is loud (rc 1) and never stops the others."""
    import cli_project_ci_sync as ci_sync
    import cli_project_gh_token as pgt
    rc, records, run = 0, {}, run or subprocess.run
    for target in targets:
        names = secret_names(target)
        name = " and ".join(names)
        try:
            minted = pgt.mint_token(installation, target, jwt, permissions=START_PERMISSIONS, urlopen=urlopen)
            ensure_environment(repo, run)
            for one in names:
                ci_sync.set_secret(repo, one, minted["token"].encode(), run, env=ENVIRONMENT)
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
