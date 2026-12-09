"""`account-bootstrap --apply <acct>`: run a project account's root bootstrap on its host (#1432).

The bootstrap is a root script (`cli_account_bootstrap.render_root_bootstrap`).
On a sudo workstation (dev1, dev2) the supervisor used to pipe `--render` into
`sudo bash` as `newlevel`. subdev has no sudo account: root is reached only
over the fleet's ONE pinned root route, the `cli_fleet.DISK_GUARD_ROOT_HOSTS`
row (root + the operator key there; `newlevel` + `sudo -n` on a workstation),
the same route the push's disk-guard leg uses. A hand-typed `ssh root@subdev`
with that key is refused by `hooks/block-subdev-ssh-misuse.sh` (root there must
use the gk-side key), so this command is the sanctioned path.

The script is rendered (and validated) BEFORE any ssh, so a refused
declaration contacts no box. It is the remote command itself (`bash -c
<quoted>`, like the disk-guard leg; ~42 KB quoted with the #1348 remote
writer, test-locked under the 128 KiB argument limit) and stdin is closed: with `bash -s` a step that reads stdin (`runuser
-l`, apt under `npx … --with-deps`) would eat the rest of the script and bash
could exit 0 with the read-back never run. A host with no root route (the
controller, whose accounts bootstrap locally) is refused with the
`--render | sudo bash` recipe.
Stdlib only; the `cli_fleet` table is read lazily.
"""
import os
import shlex
import subprocess
import sys

APPLY_TIMEOUT_S = 3600   # step 12 may install the shared rust + Playwright toolchain


def root_route(host, hosts=None):
    """The root-apply row for the fleet box ``host``, or None."""
    if hosts is None:
        import cli_fleet
        hosts = cli_fleet.DISK_GUARD_ROOT_HOSTS
    return next((h for h in hosts if h.get("name") == host), None)


def _ssh_argv(route, script):
    remote = ("sudo -n " if route.get("sudo") else "") + "bash -c " + shlex.quote(script)
    return ["ssh", "-i", os.path.expanduser(route["identity"]),
            "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes",
            "-o", "StrictHostKeyChecking=accept-new", "-o", "ConnectTimeout=15",
            "%s@%s" % (route.get("admin_user", "root"), route["host"]), remote]


def apply_bootstrap(account, *, run=None, hosts=None):
    """Render ``account``'s root bootstrap and run it on its declared host.
    Returns the remote rc (0 = applied); every refusal is rc != 0 with no ssh."""
    if run is None:
        if "PYTEST_CURRENT_TEST" in os.environ:
            raise RuntimeError("account-bootstrap --apply: inject `run` under a test "
                               "(the default ssh would reach a real box)")
        run = subprocess.run
    import cli_account_bootstrap as bootstrap
    try:
        script = bootstrap.render_root_bootstrap(account)
    except ValueError as e:
        print("ERROR: %s" % e, file=sys.stderr)
        return 1
    host = bootstrap.account_spec(account)["host"]
    route = root_route(host, hosts)
    if route is None or not route.get("identity") or not route.get("host"):
        print("account-bootstrap --apply: no pinned root route for %r (cli_fleet."
              "DISK_GUARD_ROOT_HOSTS). Run it on the host itself: python3 "
              "airuleset.py account-bootstrap --render %s | sudo bash" % (host, account),
              file=sys.stderr)
        return 2
    if bootstrap.account_remote(account) is None:   # #1466: never create a planned account
        print("account-bootstrap --apply: %s is declared but has no cli_fleet.REMOTE_HOSTS "
              "entry on %s: add it (pending: True) first, then bootstrap (#1267 order). "
              "Refusing, nothing ran." % (account, host), file=sys.stderr)
        return 2
    argv = _ssh_argv(route, script)
    print("account-bootstrap --apply: %s on %s via %s" % (account, host, argv[-2]))
    try:
        r = run(argv, stdin=subprocess.DEVNULL, text=True, timeout=APPLY_TIMEOUT_S)
    except (OSError, subprocess.SubprocessError) as e:
        print("account-bootstrap --apply: FAILED (%s on %s): %r" % (account, host, e),
              file=sys.stderr)
        return 1
    if r.returncode != 0:
        print("account-bootstrap --apply: FAILED (%s on %s) rc=%s — read the script "
              "output above" % (account, host, r.returncode), file=sys.stderr)
        return r.returncode
    print("account-bootstrap --apply: %s applied on %s (rc 0). Next: the steps the "
          "script printed, as the account." % (account, host))
    return 0


def cmd_account_bootstrap(args):
    """CLI entry: ``--render <acct>`` prints the script, ``--apply <acct>`` runs it."""
    import cli_account_bootstrap as bootstrap
    apply = getattr(args, "apply", None)
    if apply and getattr(args, "render", None):
        print("account-bootstrap: give --render OR --apply, not both", file=sys.stderr)
        return 1
    if apply:
        return apply_bootstrap(apply)
    return bootstrap.cmd_account_bootstrap(args)
