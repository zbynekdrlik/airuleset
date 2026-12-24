"""airuleset: the host-wide part of the shared build tools, renewed by every release (#1551).

``cli_project_toolchain`` renders the tools into the root bootstrap of ONE account. What belongs
to the box and not to an account (the nightly Rust timer, the Windows linker of #1552) changed on
a box only when some account happened to be bootstrapped there. This root leg of ``push`` runs
those parts on each box whose projects build with them: idempotent, and it starts no download
unless the linker is old.
"""
import os
import subprocess
import sys

import cli_project_toolchain as tc

TIMEOUT_S = 180


def render_host_script(rust_root=tc.RUST_ROOT):
    """The root script. In braces, so bash has read all of it before the first command runs."""
    return ("set -euo pipefail\n{\n[ -x %s/cargo/bin/rustup ] || { echo 'no shared Rust on this box'; exit 0; }\n"
            % rust_root
            + tc._subshell("GNU ld for windows-gnu (#1552)", tc._mingw_ld_lines())
            + tc._subshell("nightly /opt/rust stable update (#1328)",
                           tc._rust_update_lines(rust_root, tc.RUST_LOCK, tc.UNIT_DIR, tc.SBIN_DIR))
            + "} < /dev/null\n")


def _targets(hosts):
    """``[(name, argv)]``: this box and every root-leg box with a project account that uses the tools."""
    import cli_account_bootstrap as bootstrap
    used = {spec.get("host", "controller") for spec in bootstrap.SERVICE_ACCOUNTS.values()
            if spec.get("toolchain") is not False}
    out = [("controller", ["sudo", "-n", "bash", "-s"])] if "controller" in used else []
    for h in hosts:
        if h["name"] in used:
            out.append((h["name"], [
                "ssh", "-i", os.path.expanduser(h["identity"]), "-o", "BatchMode=yes",
                "-o", "StrictHostKeyChecking=accept-new", "-o", "ConnectTimeout=15",
                "%s@%s" % (h["admin_user"], h["host"]), ("sudo -n " if h.get("sudo") else "") + "bash -s"]))
    return out


def provision_root(hosts=None, run=None):
    """Apply the leg. Returns ``[(name, reason)]`` failures, never raises."""
    if run is None and "PYTEST_CURRENT_TEST" in os.environ:
        print("  toolchain-root: skipped under pytest (no real box)")
        return []
    run = run or subprocess.run
    if hosts is None:
        import airuleset  # L-E: via the facade
        hosts = airuleset.DISK_GUARD_ROOT_HOSTS
    failed, script = [], render_host_script()
    for name, argv in _targets(hosts):
        try:
            r = run(argv, input=script, capture_output=True, text=True, timeout=TIMEOUT_S)
            out = ((r.stdout or "") + (r.stderr or "")).strip()
            reason = "rc=%s: %s" % (r.returncode, out[-400:]) if r.returncode else ""
        except Exception as e:  # noqa: BLE001 — best-effort, never break push
            out, reason = "", repr(e)
        if reason:
            print("  ⚠ TOOLCHAIN-ROOT FAILED (%s): %s" % (name, reason), file=sys.stderr)
            failed.append((name, reason))
        else:
            print("  toolchain-root: %s %s" % (name, " | ".join(line.strip() for line in out.splitlines())))
    return failed
