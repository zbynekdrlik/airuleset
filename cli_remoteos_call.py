"""``remoteos-call`` on every box where a project of ours works (#1500).

The remoteos-mcp command that copies a file to or from a fleet machine and runs a
command there (``remoteos-call <machine> put|get|Shell``). Without it a session
base64-encodes the file through its own context: slow, costly, and the owner saw
"the file cannot be uploaded" (21.12.2026).

ONE root-owned install per box, never a copy per account (#1201): a venv at the
pinned ``COMMIT`` in ``/opt/remoteos-call/<sha12>`` and one link in
``/usr/local/bin``. A push root leg (``airuleset.py push`` step 5, NON-FATAL +
LOUD like its siblings) applies it on the ``DISK_GUARD_ROOT_HOSTS`` boxes that hold a
``SERVICE_ACCOUNTS`` account or a registered project still in the shared ``newlevel``
(dev2, #1187); a run that finds the version installs nothing.
The link moves only to a version that answers ``--version`` (a damaged one is built
again), so a failed install leaves the old one working. The previous version stays
(a running copy may still load from it), older ones go. The script arrives on stdin,
so it runs as one function with stdin closed: a child that reads stdin must not eat
the rest of it (#1348). New version: raise ``COMMIT``.

    python3 cli_remoteos_call.py apply [--host subdev]
"""
import os
import re
import shlex
import subprocess
import sys

REPO_URL = "https://github.com/zbynekdrlik/remoteos-mcp"
COMMIT = "7f31f4269469a0b14543e9751ae2756411550672"    # main, 0.7.0.dev98 (27.12.2026): a get in checked blocks, which passes during another project's booking
INSTALL_TIMEOUT_S = 600     # pip fetches ~160 MB of dependencies on a first install

_SCRIPT = r"""set -euo pipefail
main() {
umask 022
cd /
BASE=__ROOT__/opt/remoteos-call
DIR="$BASE/__SHORT__"
LINK=__ROOT__/usr/local/bin/remoteos-call
if [ -e "$LINK" ] && [ ! -L "$LINK" ]; then
  echo "ERROR: $LINK is not managed by airuleset, nothing changed" >&2; exit 1
fi
OLD=$(readlink "$LINK" 2>/dev/null || true)
case "$OLD" in
  ""|"$BASE"/*) ;;
  *) echo "ERROR: $LINK -> $OLD is not managed by airuleset, nothing changed" >&2; exit 1 ;;
esac
mkdir -p "$BASE"
exec 9<"$BASE"
flock -w __WAIT__ 9 || { echo "ERROR: another install holds $BASE" >&2; exit 1; }
OLD=$(readlink "$LINK" 2>/dev/null || true)
if [ ! -e "$DIR/.complete" ] || ! "$DIR/bin/remoteos-call" --version >/dev/null 2>&1; then
  rm -f -- "$DIR/.complete"; rm -rf -- "$DIR"      # half-made, or damaged since
  python3 -m venv "$DIR"
  "$DIR/bin/pip" install --quiet --no-cache-dir --disable-pip-version-check \
    "remoteos-mcp @ git+__URL__@__COMMIT__"
  "$DIR/bin/remoteos-call" --version >/dev/null
  touch "$DIR/.complete"
fi
if [ "$OLD" != "$DIR/bin/remoteos-call" ]; then
  ln -sfn "$DIR/bin/remoteos-call" "$LINK.new"
  mv -T "$LINK.new" "$LINK"
  for d in "$BASE"/*/; do
    d=${d%/}
    [[ "${d##*/}" =~ ^[0-9a-f]{12}$ ]] || continue      # not one of ours
    case "$d" in "$DIR"|"${OLD%/bin/remoteos-call}") ;; *) rm -f -- "$d/.complete"; rm -rf -- "$d" ;; esac
  done
fi
"$LINK" --version
}
main </dev/null
"""


def render_script(root="", commit=COMMIT):
    """The root script; ``root`` prefixes every path (tests)."""
    if not re.fullmatch(r"[0-9a-f]{40}", commit):
        raise ValueError("remoteos-call is pinned to a full commit sha, not %r" % (commit,))
    return (_SCRIPT.replace("__ROOT__", shlex.quote(root) if root else "")
            .replace("__SHORT__", commit[:12]).replace("__COMMIT__", commit)
            .replace("__URL__", REPO_URL).replace("__WAIT__", str(INSTALL_TIMEOUT_S - 60)))


def target_hosts():
    """Sorted fleet names of the root-leg boxes where a project of ours works."""
    import airuleset  # L-E: via the facade
    import cli_account_bootstrap as bootstrap
    import cli_onboard
    used = {bootstrap.account_spec(a)["host"] for a in bootstrap.SERVICE_ACCOUNTS}
    used |= {e.get("host") for e in cli_onboard.load_registry() if e.get("account") == "newlevel"}
    return sorted(used & {h.get("name") for h in airuleset.DISK_GUARD_ROOT_HOSTS})


def provision_root(hosts=None, run=None, only=None):
    """Apply the leg. Returns ``[(name, reason)]`` failures, never raises."""
    if run is None and "PYTEST_CURRENT_TEST" in os.environ:
        print("  remoteos-call-root: skipped under pytest (no real ssh)")
        return []
    run = run or subprocess.run
    if hosts is None:
        import airuleset  # L-E: via the facade
        hosts = airuleset.DISK_GUARD_ROOT_HOSTS
    by_name = {h.get("name"): h for h in hosts}
    names = target_hosts()
    if only:
        names = [n for n in names if n == only]
        if not names:
            print("  ⚠ REMOTEOS-CALL-ROOT FAILED: %s holds no project of ours" % only, file=sys.stderr)
            return [(only, "not a target")]
    failed = []

    def fail(name, reason, text):
        print("  ⚠ REMOTEOS-CALL-ROOT FAILED (%s): %s" % (name, text), file=sys.stderr)
        failed.append((name, reason))
    for name in names:
        h = by_name.get(name) or {}
        if not h.get("identity") or not h.get("host"):
            fail(name, "no-identity", "no host / pinned ssh identity")
            continue
        argv = ["ssh", "-i", os.path.expanduser(h["identity"]), "-o", "BatchMode=yes",
                "-o", "StrictHostKeyChecking=accept-new", "-o", "ConnectTimeout=15",
                "%s@%s" % (h.get("admin_user", "root"), h["host"]),
                ("sudo -n " if h.get("sudo") else "") + "bash -s"]
        try:
            r = run(argv, input=render_script(), capture_output=True, text=True,
                    timeout=INSTALL_TIMEOUT_S)
        except Exception as e:  # noqa: BLE001 — best-effort, never break push
            fail(name, repr(e), repr(e))
            continue
        out = ((r.stdout or "") + (r.stderr or "")).strip()
        if r.returncode != 0:
            fail(name, "rc=%s" % r.returncode, "rc=%s: %s" % (r.returncode, out[-400:]))
        elif "remoteos-call, version" not in out:
            fail(name, "no version", "rc=0 but no version answered: %s" % out[-400:])
        else:
            print("  remoteos-call-root: %s %s" % (name, out.replace("\n", " | ")))
    return failed


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(description="remoteos-call on the project boxes (#1500)")
    ap.add_argument("action", choices=["apply", "render"])
    ap.add_argument("--host")
    a = ap.parse_args(argv)
    if a.action == "render":
        sys.stdout.write(render_script())
        return 0
    return 1 if provision_root(only=a.host) else 0


if __name__ == "__main__":
    sys.exit(main())
