"""The reach checks of ``accounts verify`` (#1501): what a session needs from
OTHER projects and machines, proven as the account, and what it can reach too far.

pz-server@subdev passed all 18 checks while it could not file a ticket on a linked
project and had no way to copy a file to its own machine (owner, 21.12.2026).

  peer-issues  the #1199 write probe on every repo ``cli_peer_channel.peer_repos``
               gives the account. HTTP 422 = authorised, nothing created; the
               pulls control of ``project-gh-token verify`` stands for all of them.
               A declared ``release_reads`` repo (#1546) must list its releases;
  fleet-call   ``remoteos-call`` (#1500) resolves outside the home and starts. Where
               the project's MCP config names the ``fleet`` gateway it lists the
               machines: with no direct ``win-``/``linux-``/``mac-`` entry beside it
               the list can only come from the gateway, so the token is accepted;
  privileged-keys
               (#1241) a key in the store whose NAME belongs to a service that projects
               share is declared in ``secrets``. A project's own keys are not judged.

``cli_account_verify`` appends ``render_probe`` to its own and calls the checks.
Stdlib only.
"""
import re
import shlex

_PROBE = r"""echo @@peerissues
for r in __REPOS__; do
  o=$(gh api -X POST "repos/$r/issues" -f body=airuleset-verify-probe 2>&1 >/dev/null || true)
  echo "status=$r $(sed -n 's/.*(HTTP \([0-9]*\)).*/\1/p' <<<"$o" | head -1)"
done
for r in __READS__; do
  if o=$(gh api "repos/$r/releases?per_page=1" 2>&1 >/dev/null); then echo "reads=$r yes"
  else echo "reads=$r no $(sed -n 's/.*(HTTP \([0-9]*\)).*/\1/p' <<<"$o" | head -1)"; fi
done
echo @@fleetcall
echo "which=$(command -v remoteos-call)"
echo "version=$(remoteos-call --version 2>/dev/null)"
if [ -r "$HOME"/__PROJECT__/.mcp.json ]; then
  echo config=yes
  echo "servers=$(python3 -I -c 'import json, sys
print(" ".join(sorted(json.load(open(sys.argv[1])).get("mcpServers") or {})))' "$HOME"/__PROJECT__/.mcp.json 2>/dev/null)"
  e=$(mktemp); o=$(cd "$HOME"/__PROJECT__ && remoteos-call --list 2>"$e"); echo "rc=$?"
  echo "machines=$(grep -c . <<<"$o")"; echo "error=$(tail -1 "$e")"; rm -f "$e"
else
  echo config=no
fi
echo @@keys
if [ ! -e "$HOME"/.secrets ]; then echo read=yes
else find "$HOME"/.secrets/ -mindepth 1 -maxdepth 1 ! -type d -printf 'name=%f\n' 2>/dev/null && echo read=yes; fi
"""
# ``cloudflared-<x>-token`` runs one tunnel and is no key to the account
_SHARED_SERVICE_RX = re.compile(r"(?i)(cloudflare(?!d)|cf[-_](?!fleet-fetch)|hetzner|tailscale|github|gitlab)")


def linked_repos(account):
    import cli_peer_channel
    return cli_peer_channel.peer_repos(account)


def render_probe(repos, project, reads=()):
    """The bash of all sections, for ``project`` (a path under the home)."""
    return (_PROBE.replace("__REPOS__", " ".join(shlex.quote(r) for r in repos))
            .replace("__READS__", " ".join(shlex.quote(r) for r in reads))
            .replace("__PROJECT__", shlex.quote(project)))


def check_peer_issues(account, s, reads=()):
    rows = dict(row.partition(" ")[::2] for row in (s.get("peerissues") or {}).get("reads") or [])
    shut = ["%s (%s)" % (r, "HTTP " + rows[r].split()[1] if len(rows.get(r, "").split()) == 2 else "no answer")
            for r in reads if rows.get(r) != "yes"]
    if shut:
        return False, ("cannot read the releases of %s (release_reads): see `airuleset.py accounts "
                       "status` on the controller" % ", ".join(shut))
    lib = "; reads the releases of %s" % ", ".join(reads) if reads else ""
    repos = linked_repos(account)
    if not repos:
        return True, "no linked repo" + lib
    got = {}
    for row in (s.get("peerissues") or {}).get("status") or []:
        repo, _, status = row.partition(" ")
        got[repo] = status.strip()
    bad = ["%s (%s)" % (r, "HTTP " + got[r] if got.get(r) else "no token or no answer")
           for r in repos if got.get(r) != "422"]
    if bad:
        return False, ("cannot file a ticket on %s: see `airuleset.py accounts status` "
                       "on the controller" % ", ".join(bad))
    return True, "issues write proven on %d linked repos%s" % (len(repos), lib)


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
    if not one("version"):
        return False, "%s does not start: apply cli_remoteos_call.py (#1500)" % which
    if one("config") != "yes":
        if spec.get("remote_writers"):
            return False, "the declared MCP config is missing or unreadable (remote_writers)"
        return True, "%s; no MCP config in the project" % one("version")
    servers = one("servers").split()
    if servers and "fleet" not in servers:
        return True, "%s; the MCP config names no fleet, no gateway asked" % one("version")
    if one("rc") != "0":
        return False, "remoteos-call --list failed (rc=%s): %s" % (one("rc"), one("error")[:200])
    if not own and any(n.startswith(("win-", "linux-", "mac-")) for n in servers):
        return False, "direct machine entries beside the fleet gateway: fleet only (#1423)"
    if one("machines") in ("", "0"):
        return False, "the gateway offers this account no machine"
    return True, "%s; %s machines answer to the account's config" % (one("version"), one("machines"))


def check_privileged_keys(spec, s):
    sec = s.get("keys") or {}
    if sec.get("read") != ["yes"]:
        return False, "the secret store was not read"
    held = sorted(n for n in sec.get("name", []) if _SHARED_SERVICE_RX.match(n))
    new = [n for n in held if n not in (spec.get("secrets") or [])]
    if new:
        return False, ("not declared: %s; a rare change is requested from airuleset instead, a key "
                       "in regular use is declared in SERVICE_ACCOUNTS (#1241)" % ", ".join(new))
    return True, "holds %s (declared)" % ", ".join(held) if held else "none"
