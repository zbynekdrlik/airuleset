"""Disk-guard ROOT rung for stale project scratch in ``/tmp`` (#1456).

Since #1184 every project on a workstation runs as its own unix account, so
its scratch in sticky ``/tmp`` (devbridge's three ``cargo-mutants-*.tmp``
copies, 102G on dev1 8.12.2026) is foreign to ``newlevel``: the per-user disk
guard (watchdog Job 40) cannot unlink it, and the workstations run the #841
root leg with ``drain: False`` (owner ROZHODNUTÉ 14.10.2026 on #1223 — the
#895 drain's rung (d) deletes a ``*.tgz`` anywhere under /home). This leaf is
the NARROW mechanism instead of that drain. One root script, a sandboxed
oneshot service and an hourly timer, installed by `cli_disk_guard_root`'s
apply only on hosts flagged ``tmp_scratch: True``. A top-level ``/tmp`` entry
is removed only when ALL of these hold, else a ``SKIP-*`` line is journalled:

  1. SHAPE: a directory (never a symlink) directly in ``/tmp`` whose name
     matches a ``SCRATCH_SHAPES`` glob, on the same device as ``/tmp``, with
     no control character in its name (no forged journal lines).
  2. OWNER: its owner is a declared project account on THAT host
     (`cli_account_bootstrap.SERVICE_ACCOUNTS`, rendered in at push time) —
     never root, never newlevel, never an unknown uid.
  3. NO HOLDER: no process has its cwd, root, exe, an open fd or a maps
     (mmap) entry inside it. One pass over /proc per run, fed through
     ``xargs`` (no argv limit). FAIL-CLOSED: a /proc with no pid, a scan
     producer that failed for another reason than a vanished pid (xargs rc
     not 0/123), or a scan that saw no link or no maps line skips the whole
     run (the fail-safe of `cli_target_purge._target_in_live_use`, whose
     semantics this mirrors; the Python helper itself cannot run in a root
     unit without executing code from a user-writable checkout).
  4. IDLE: no entry in its tree (itself included) was modified within
     ``IDLE_HOURS``; a ``find`` error counts as not provably idle.

The removal runs AS THE OWNER (``setpriv`` to its uid/gid, no PAM), so a
symlink or rename race can delete only what that account could delete
itself, and the unit is sandboxed (``ProtectHome=read-only``,
``ProtectSystem=strict``, writable only ``/tmp`` and ``/run/airuleset``).
Never /home, never a ``*.tgz``, never ``~/uploads`` or owner data (#1380).
Journalled with the #895 drain's own ``_log`` line into the same log
(`cli_disk_guard_common.JOURNAL_FN`), and echoed to stdout so the systemd
journal keeps it across reboots. ``AIRULESET_DGTMP_DRY=1`` = log-only.

Known gaps (accepted, unlikely for cargo-mutants): a thread that left the
process's fs context (``unshare(CLONE_FS)``) shows its cwd only under
``/proc/<pid>/task/*/cwd``, and a process in another mount namespace (a
container bind mount) shows its own path, not ``/tmp/...``; the idle bound
still covers both while they write.
"""
import shlex

from cli_disk_guard_common import JOURNAL_FN, render_oneshot_service, render_timer

SCRIPT_PATH = "/usr/local/lib/airuleset/disk-guard-root-tmp-scratch.sh"
SERVICE_PATH = "/etc/systemd/system/airuleset-disk-guard-root-tmp-scratch.service"
TIMER_PATH = "/etc/systemd/system/airuleset-disk-guard-root-tmp-scratch.timer"
TIMER_UNIT = "airuleset-disk-guard-root-tmp-scratch.timer"

# The roots the script reads. Tests move both under a scratch dir by
# replacing these exact assignment lines.
TMP_ROOT = "/tmp"
PROC_ROOT = "/proc"

# (reason tag, glob) — the ONLY shapes the rung may remove. Regenerable
# build scratch only; a new shape is one row here, never per-project code.
SCRATCH_SHAPES = (
    ("cargo-mutants", "cargo-mutants-*.tmp"),
)
# Liveness bound: a cargo-mutants run rewrites its copy for every mutant, so
# 6 h without any write in the tree (and no process inside) is a dead run.
IDLE_HOURS = 6

# The systemd sandbox of the service: the script may write only /tmp and its
# log dir (`-`: a missing /run/airuleset never fails the unit).
SANDBOX = ("ProtectSystem=strict", "ProtectHome=read-only",
           "ReadWritePaths=/tmp -/run/airuleset", "NoNewPrivileges=yes")


def accounts_on_host(host_name, accounts=None):
    """Sorted declared project accounts whose ``host`` is ``host_name``."""
    if accounts is None:
        import cli_account_bootstrap as bootstrap
        accounts = bootstrap.SERVICE_ACCOUNTS
    return sorted(a for a, spec in accounts.items()
                  if (spec or {}).get("host") == host_name)


# The holder scan. Links come out as `L <target>`, maps lines as they are; awk
# keeps the top-level /tmp name each one points into (`H <name>`), counts both
# kinds and passes the producers' `@@rc` lines through.
_SCAN = r'''_scan_fold() { awk -v r="$tmp_root/" '
  /^@@rc / { print; next }
  { if (substr($0, 1, 2) == "L ") nl++; else nm++ }
  { i = index($0, " " r); if (!i) next
    rest = substr($0, i + 1 + length(r)); n = index(rest, "/")
    print "H " (n ? substr(rest, 1, n - 1) : rest) }
  END { print "@@L " nl + 0; print "@@M " nm + 0 }'; }
links=(); maps=()
for p in "${pids[@]}"; do links+=("$p/cwd" "$p/root" "$p/exe" "$p/fd"); maps+=("$p/maps"); done
scan=$( { printf '%s\0' "${links[@]}" | xargs -0 -r sh -c \
          'exec find "$@" -maxdepth 1 -type l -printf "L %l\n"' _ 2>/dev/null
          echo "@@rc links $?"
          printf '%s\0' "${maps[@]}" | xargs -0 -r cat 2>/dev/null
          echo "@@rc maps $?"; } | _scan_fold | sort -u )
_field() { sed -n "s/^$1 //p" <<<"$scan"; }
lrc=$(_field "@@rc links"); mrc=$(_field "@@rc maps"); nl=$(_field @@L); nm=$(_field @@M)
held=$(_field H)
case "$lrc:$mrc" in
    0:0|0:123|123:0|123:123) ;;
    *) nl=0 ;;
esac
if [ "${nl:-0}" -eq 0 ] || [ "${nm:-0}" -eq 0 ]; then
    _note "TMP-SCRATCH SKIP-ALL holder scan incomplete (links rc=$lrc n=$nl, maps rc=$mrc n=$nm)"
    exit 0
fi
'''

# Per candidate: cheap checks first (the held lookup before the idle walk of a
# possibly 100G tree), the rm as the owner, a read-back that it is gone.
_CANDIDATES = r'''dev_tmp=$(stat -c %d "$tmp_root")
for c in "${cands[@]}"; do
    tag=${c%%=*}; d=${c#*=}; name=${d##*/}
    case "$name" in *[[:cntrl:]]*) printf -v q '%q' "$d"; _note "SKIP-NAME $q ($tag)"; continue ;; esac
    if [ -L "$d" ] || [ ! -d "$d" ]; then _note "SKIP-SYMLINK $d ($tag)"; continue; fi
    if [ "$(stat -c %d "$d")" != "$dev_tmp" ]; then _note "SKIP-MOUNT $d ($tag)"; continue; fi
    owner=$(stat -c %U "$d")
    if ! _owner_ok "$owner"; then _note "SKIP-OWNER $d ($tag owner=$owner)"; continue; fi
    if grep -Fxq -- "$name" < <(printf '%s\n' "$held"); then
        _note "SKIP-BUSY $d ($tag owner=$owner — a live process holds it)"; continue
    fi
    recent=$(find "$d" -mmin "-$idle_min" -print -quit 2>/dev/null); rc=$?
    if [ -n "$recent" ] || [ "$rc" -ne 0 ]; then
        _note "SKIP-RECENT $d ($tag owner=$owner rc=$rc)"; continue
    fi
    bytes=$(du -sb --one-file-system "$d" 2>/dev/null | cut -f1)
    why="$tag owner=$owner idle>=${idle_min}min bytes=${bytes:-?}"
    if [ -n "$dry" ]; then _note "WOULD-DELETE $d ($why)"; continue; fi
    ids=$(stat -c '%u %g' "$d")
    err=$(setpriv --reuid="${ids% *}" --regid="${ids#* }" --init-groups -- \
          rm -rf --one-file-system -- "$d" 2>&1 >/dev/null)   # all of it: a reader that ends early would end rm too
    IFS= read -r err <<<"${err:0:4000}" || true
    if [ ! -e "$d" ]; then
        _note "DELETED $d ($why)"
    else
        _note "FAIL $d ($why: ${err:-still present})"
    fi
done
'''


def render_script(accounts, log_path, run_dir):
    """The root rung script. ``accounts`` = the declared owners it may clean
    up after; an empty list makes every candidate a ``SKIP-OWNER``."""
    owners = " ".join(shlex.quote(a) for a in accounts)
    globs = " ".join("%s=%s" % (tag, shlex.quote(g)) for tag, g in SCRATCH_SHAPES)
    head = (
        "#!/bin/bash\n"
        "# Managed by airuleset (#1456) — root rung: stale project scratch in /tmp.\n"
        "# Removes ONLY a declared shape, owned by a declared account, held by no\n"
        "# process and idle; the rm runs as the owner. Never /home, never *.tgz.\n"
        "set -uo pipefail\n"
        "log=%s\n"
        "dry=${AIRULESET_DGTMP_DRY:-}\n"
        "tmp_root=%s\n"
        "proc=%s\n"
        "owners=(%s)\n"
        "shapes=(%s)\n"
        "idle_min=%d\n"
        % (shlex.quote(log_path), shlex.quote(TMP_ROOT), shlex.quote(PROC_ROOT),
           owners, globs, IDLE_HOURS * 60)
    )
    setup = (
        '_note() { _log "$*"; echo "$*"; }\n'
        '_owner_ok() { local o; for o in "${owners[@]}"; do '
        '[ "$o" = "$1" ] && return 0; done; return 1; }\n'
        "mkdir -p %s 2>/dev/null || true\n"
        'touch "$log" 2>/dev/null || true\n'
        "cands=()\n"
        'for shape in "${shapes[@]}"; do\n'
        "    tag=${shape%%%%=*}; glob=${shape#*=}\n"
        "    while IFS= read -r -d '' d; do cands+=(\"$tag=$d\"); done "
        '< <(find "$tmp_root" -mindepth 1 -maxdepth 1 -type d -name "$glob" -print0 2>/dev/null)\n'
        "done\n"
        'if [ ${#cands[@]} -eq 0 ]; then echo "TMP-SCRATCH no candidate in $tmp_root"; exit 0; fi\n'
        '_note "TMP-SCRATCH start: ${#cands[@]} candidate(s), idle >= ${idle_min} min, '
        'owners: ${owners[*]}"\n'
        'pids=( "$proc"/[0-9]* )\n'
        'if [ ! -d "${pids[0]}" ]; then\n'
        '    _note "TMP-SCRATCH SKIP-ALL no pid readable under $proc — holders unknown"\n'
        "    exit 0\n"
        "fi\n"
        % shlex.quote(run_dir)
    )
    return (head + JOURNAL_FN + setup + _SCAN + _CANDIDATES
            + '_note "TMP-SCRATCH COMPLETE"\n')


def render_service():
    return render_oneshot_service(
        ("Managed by airuleset (#1456) — root rung: stale project scratch in /tmp.",),
        "airuleset disk-guard root /tmp scratch rung (#1456)", SCRIPT_PATH,
        extra=("Nice=19", "IOSchedulingClass=idle") + SANDBOX)


def render_timer_unit():
    return render_timer(
        ("Managed by airuleset (#1456) — hourly /tmp scratch rung timer.",),
        "airuleset disk-guard root /tmp scratch rung timer (#1456)",
        ("OnBootSec=20min", "OnUnitActiveSec=1h"),
        "airuleset-disk-guard-root-tmp-scratch.service")


def guard_files(accounts, log_path, run_dir):
    """The (path, content, mode) triples the root apply installs."""
    return [(SCRIPT_PATH, render_script(accounts, log_path, run_dir), "0755"),
            (SERVICE_PATH, render_service(), "0644"),
            (TIMER_PATH, render_timer_unit(), "0644")]


def build_enable_step():
    return ("systemctl enable --now %s "
            '|| echo "  ⚠ disk-guard-root: tmp-scratch timer enable failed (non-fatal)"'
            % TIMER_UNIT)


def build_readback():
    return ("if ! systemctl is-enabled %s >/dev/null 2>&1; then\n"
            '    echo "  ⚠ DISK-GUARD-ROOT VERIFY FAIL: tmp-scratch timer not enabled" >&2; fail=1\n'
            "fi" % TIMER_UNIT)
