"""#1431 Part B: the remoteos gateway key writes newlevel's own MCP configs.

newlevel is not a ``SERVICE_ACCOUNTS`` declaration, so its forced-command writer
(#1348) cannot ride a project bootstrap. ``cli_account_policy.NEWLEVEL_REMOTE_WRITERS``
names the paths per host; this leaf validates them with the same
``validate_remote_writers``, renders step 3d-rw for account ``newlevel`` with
``cli_account_remote_writer.render_step`` and adds the restricted key line to
``~newlevel/.ssh/authorized_keys``:

* every line that carries a writer key's blob but is not the exact restricted
  line is dropped (an unrestricted copy would win: sshd uses the FIRST match);
* every other line is kept byte for byte, in place;
* the new file is installed ``0600 newlevel`` next to the old one and renamed
  over it (atomic); an unchanged file is not rewritten; a symlinked ``.ssh`` or
  file is refused (root would read or write through it).

The 3d-rw keep-list holds every declared writer account of the host plus
``newlevel`` (``cli_account_remote_writer.keep_accounts``), on this leg and in
every project bootstrap, so neither deletes the other's ``remote-writers`` file.

``provision_root`` is the third root leg of ``airuleset.py push`` step 5, on the
``DISK_GUARD_ROOT_HOSTS`` workstations (admin ``newlevel``, ``sudo -n bash -s``,
script on stdin). NON-FATAL + LOUD like the disk-guard and peer-channel legs.
Stdlib only.
"""
import os
import shlex
import subprocess
import sys

import cli_account_policy as policy
import cli_account_remote_writer as rw

ACCOUNT = "newlevel"
SSH_DIR = "/home/newlevel/.ssh"


def writer_spec(host):
    """The declaration-shaped spec of newlevel on ``host`` (KeyError: not in the table)."""
    return {"remote_writers": policy.NEWLEVEL_REMOTE_WRITERS[host]}


def keep_accounts(host):
    """3d-rw keep-list of this leg: every declared writer account of ``host`` + newlevel."""
    import cli_account_bootstrap as bootstrap
    return rw.keep_accounts(host, [a for a in bootstrap.SERVICE_ACCOUNTS
                                   if bootstrap.account_spec(a)["host"] == host
                                   and bootstrap.account_spec(a).get("remote_writers")])


def _render_authorized_keys(lines, root):
    q = shlex.quote
    blob_of = {ln: next(t for t in ln.split() if t.startswith("AAAA")) for ln in lines}
    blobs = sorted(set(blob_of.values()))
    keep = "|".join(q(ln) for ln in lines)
    drop = "|".join("*%s*" % q(b) for b in blobs)
    out = ("\n# newlevel authorized_keys: the restricted writer line, no other copy (#1431)\n"
           "NL_SSH=%s\nNL_AK=\"$NL_SSH/authorized_keys\"\n"
           'if [ -L "$NL_SSH" ] || [ ! -d "$NL_SSH" ] || [ -L "$NL_AK" ]; then\n'
           '    echo "ERROR: $NL_SSH is missing or a symlink (or authorized_keys is), nothing changed" >&2\n'
           "    exit 1\n"
           "fi\n"
           'NL_GROUP=$(id -gn %s)\n'
           "NL_NEW=$(mktemp)\n"
           "trap 'rm -f \"$NL_NEW\" \"$NL_AK.airuleset-new\"' EXIT\n"
           'if [ -f "$NL_AK" ]; then\n'
           '    while IFS= read -r L || [ -n "$L" ]; do\n'
           '        case "$L" in\n'
           "            %s) ;;\n"
           '            %s) echo "  newlevel writer: dropped another line with the writer key"; continue ;;\n'
           "        esac\n"
           "        printf '%%s\\n' \"$L\" >> \"$NL_NEW\"\n"
           '    done < "$NL_AK"\n'
           "fi\n" % (q(root + SSH_DIR), ACCOUNT, keep, drop))
    for ln in lines:
        out += ("grep -qxF -- %s \"$NL_NEW\" || printf '%%s\\n' %s >> \"$NL_NEW\"\n"
                % (q(ln), q(ln)))
    out += ('if [ -f "$NL_AK" ] && cmp -s "$NL_AK" "$NL_NEW"; then\n'
            '    chmod 600 "$NL_AK"; chown %s:"$NL_GROUP" "$NL_AK"   # StrictModes (review r1)\n'
            '    rm -f "$NL_NEW"; echo "  newlevel writer: authorized_keys unchanged"\n'
            "else\n"
            '    install -m 600 -o %s -g "$NL_GROUP" "$NL_NEW" "$NL_AK.airuleset-new"\n'
            '    mv -f "$NL_AK.airuleset-new" "$NL_AK"\n'
            '    rm -f "$NL_NEW"; echo "  newlevel writer: authorized_keys updated"\n'
            "fi\n" % (ACCOUNT, ACCOUNT))
    for b in blobs:   # read-back: exactly the restricted line(s) carry the blob
        want = sum(1 for ln in lines if blob_of[ln] == b)
        out += ('if [ "$(grep -cF -- %s "$NL_AK")" != "%d" ]; then\n'
                '    echo "ERROR: authorized_keys does not hold exactly the restricted writer line" >&2; exit 1\n'
                "fi\n" % (q(b), want))
    return out


def render_script(host, root=""):
    """The whole root script for ``host``. ``root`` prefixes TARGET paths only (tests)."""
    spec = writer_spec(host)
    errs = policy.validate_remote_writers(spec)
    if errs:
        raise ValueError("NEWLEVEL_REMOTE_WRITERS[%s]: %s" % (host, "; ".join(errs)))
    return ("set -euo pipefail\ncd /\nACCOUNT=%s\n" % ACCOUNT
            + rw.render_step(ACCOUNT, spec, keep_accounts(host), root=root)
            + _render_authorized_keys(rw.key_lines(ACCOUNT, spec), root)
            + 'echo "newlevel writer: ok"\n')


def provision_root(hosts=None, run=None):
    """Apply the leg on every ``NEWLEVEL_REMOTE_WRITERS`` host through its
    ``DISK_GUARD_ROOT_HOSTS`` entry (admin newlevel, sudo). Other hosts: no-op.
    Returns ``[(name, reason)]`` failures, never raises."""
    if run is None and "PYTEST_CURRENT_TEST" in os.environ:
        print("  newlevel-writer-root: skipped under pytest (no real ssh)")
        return []
    run = run or subprocess.run
    if hosts is None:
        import airuleset  # L-E: via the facade
        hosts = airuleset.DISK_GUARD_ROOT_HOSTS
    by_name = {h.get("name"): h for h in hosts}
    failed = []
    for name in sorted(policy.NEWLEVEL_REMOTE_WRITERS):
        h = by_name.get(name) or {}
        if h.get("admin_user") != ACCOUNT or not h.get("sudo") or not h.get("identity") \
                or not h.get("host"):
            print("  ⚠ NEWLEVEL-WRITER-ROOT FAILED (%s): no DISK_GUARD_ROOT_HOSTS entry with "
                  "admin newlevel + sudo + pinned identity" % name, file=sys.stderr)
            failed.append((name, "no-host"))
            continue
        argv = ["ssh", "-i", os.path.expanduser(h["identity"]), "-o", "BatchMode=yes",
                "-o", "StrictHostKeyChecking=accept-new", "-o", "ConnectTimeout=15",
                "%s@%s" % (ACCOUNT, h["host"]), "sudo -n bash -s"]
        try:
            script = render_script(name)
            r = run(argv, input=script, capture_output=True, text=True, timeout=120)
        except Exception as e:  # noqa: BLE001 — best-effort, never break push
            print("  ⚠ NEWLEVEL-WRITER-ROOT FAILED (%s): %r" % (name, e), file=sys.stderr)
            failed.append((name, repr(e)))
            continue
        out = ((r.stdout or "") + (r.stderr or "")).strip()
        if r.returncode != 0:
            print("  ⚠ NEWLEVEL-WRITER-ROOT FAILED (%s) rc=%s: %s"
                  % (name, r.returncode, out[:400]), file=sys.stderr)
            failed.append((name, "rc=%s" % r.returncode))
        else:
            print("  newlevel-writer-root: %s %s" % (name, out.replace("\n", " | ")))
    return failed
