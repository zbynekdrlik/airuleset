"""The two reach checks of ``accounts verify`` (#1501): what a session needs from
OTHER projects and machines, proven as the account.

pz-server@subdev passed all 18 checks while it could not file a ticket on a linked
project and had no way to copy a file to its own machine (owner, 21.12.2026).

  peer-issues  the #1199 write probe on every repo ``cli_peer_channel.peer_repos``
               gives the account. HTTP 422 = authorised, nothing created; the
               pulls control of ``project-gh-token verify`` stands for all of them;
  fleet-call   ``remoteos-call`` (#1500) resolves outside the home, and where the
               project has an MCP config it lists the machines, so the gateway
               accepts the account's token.

``cli_account_verify`` appends ``render_probe`` to its own and calls both checks.
Stdlib only.
"""
import shlex

_PROBE = r"""echo @@peerissues
for r in __REPOS__; do
  o=$(gh api -X POST "repos/$r/issues" -f body=airuleset-verify-probe 2>&1 >/dev/null || true)
  echo "status=$r $(sed -n 's/.*(HTTP \([0-9]*\)).*/\1/p' <<<"$o" | head -1)"
done
echo @@fleetcall
echo "which=$(command -v remoteos-call)"
echo "version=$(remoteos-call --version 2>/dev/null)"
if [ -r "$HOME"/__PROJECT__/.mcp.json ]; then
  echo config=yes
  o=$(cd "$HOME"/__PROJECT__ && remoteos-call --list 2>&1); c=$?
  echo "rc=$c"
  if [ "$c" = 0 ]; then echo "machines=$(grep -c . <<<"$o")"; else echo "error=$(head -1 <<<"$o")"; fi
else
  echo config=no
fi
"""


def linked_repos(account):
    import cli_peer_channel
    return cli_peer_channel.peer_repos(account)


def render_probe(repos, project):
    """The bash of both sections, for ``project`` (a path under the home)."""
    return (_PROBE.replace("__REPOS__", " ".join(shlex.quote(r) for r in repos))
            .replace("__PROJECT__", shlex.quote(project)))


def check_peer_issues(account, s):
    repos = linked_repos(account)
    if not repos:
        return True, "no linked repo"
    got = {}
    for row in (s.get("peerissues") or {}).get("status") or []:
        repo, _, status = row.partition(" ")
        got[repo] = status.strip()
    bad = ["%s (%s)" % (r, "HTTP " + got[r] if got.get(r) else "no token or no answer")
           for r in repos if got.get(r) != "422"]
    if bad:
        return False, ("cannot file a ticket on %s: see `airuleset.py accounts status` "
                       "on the controller" % ", ".join(bad))
    return True, "issues write proven on %d linked repos" % len(repos)


def check_fleet_call(spec, s, home):
    import cli_remoteos_call
    if spec.get("host") not in cli_remoteos_call.target_hosts():
        return True, "n/a (no fleet work on this box)"
    sec = s.get("fleetcall") or {}

    def one(key):
        return (sec.get(key) or [""])[0].strip()
    which = one("which")
    if not which:
        return False, "remoteos-call is not installed on the box (cli_remoteos_call.py apply, #1500)"
    own = spec.get("repo") == cli_remoteos_call.REPO_URL.partition("github.com/")[2]
    if which.startswith(home.rstrip("/") + "/") and not own:   # remoteos-mcp builds the command
        return False, "%s is a copy in the home; the box has one shared install (#1500)" % which
    if one("config") != "yes":
        return True, "%s; no MCP config in the project" % one("version")
    if one("rc") != "0":
        return False, "remoteos-call --list failed (rc=%s): %s" % (one("rc"), one("error")[:200])
    return True, "%s; %s machines answer to the account's config" % (one("version"), one("machines"))
