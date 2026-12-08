"""Disk-guard ROOT rung for stale project scratch in ``/tmp`` (#1456).

Since #1184 every project on a workstation runs as its own unix account, so
its scratch in sticky ``/tmp`` (devbridge's three ``cargo-mutants-*.tmp``
copies, 102G on dev1 8.12.2026) is foreign to ``newlevel``: the per-user disk
guard (watchdog Job 40) cannot unlink it, and the workstations run the #841
root leg with ``drain: False`` (owner ROZHODNUTÉ 14.10.2026 on #1223 — the
#895 drain's rung (d) deletes a ``*.tgz`` anywhere under /home). This leaf is
the NARROW mechanism instead of that drain. One root script, a oneshot
service and an hourly timer, installed by `cli_disk_guard_root`'s apply only
on hosts flagged ``tmp_scratch: True``. A top-level ``/tmp`` entry is removed
only when ALL of these hold, else a ``SKIP-*`` line is journalled:

  1. SHAPE: a directory (never a symlink) directly in ``/tmp`` whose name
     matches a ``SCRATCH_SHAPES`` glob, on the same device as ``/tmp``.
  2. OWNER: its owner is a declared project account on THAT host
     (`cli_account_bootstrap.SERVICE_ACCOUNTS`, rendered in at push time) —
     never root, never newlevel, never an unknown uid.
  3. IDLE: no entry in its tree (itself included) was modified within
     ``IDLE_HOURS``; a ``find`` error counts as not provably idle.
  4. NO HOLDER: no process has its cwd, root, exe, an open fd or a maps
     (mmap) entry inside it — one pass over /proc per run. A /proc that lists
     no pid at all skips the whole run (the fail-safe of
     `cli_target_purge._target_in_live_use`, whose semantics this mirrors:
     the Python helper itself cannot run in a root unit without executing
     code from a user-writable checkout).

The removal runs AS THE OWNER (``runuser -u <owner> -- rm -rf
--one-file-system``), so a symlink or rename race can delete only what that
account could delete itself. Never /home, never a ``*.tgz``, never
``~/uploads`` or owner data (#1380): the script reads nothing outside
``/tmp`` and /proc. Journalled with the #895 drain's own ``_log`` helper
(`JOURNAL_FN`, shared) into the same log, and echoed to stdout so
the systemd journal keeps it across reboots. ``AIRULESET_DGTMP_DRY=1`` =
log-only. Pure renderers, zero couplings at import (the account declaration
is read lazily).
"""
import shlex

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


# The #895 drain's journal line, shared by every root drain script (#1456):
# the caller sets ``log``; each entry is one UTC-stamped line.
JOURNAL_FN = '_log() { echo "$(date -u +%Y-%m-%dT%H:%M:%SZ) $*" >> "$log"; }\n'


def render_oneshot_service(header, description, script, extra=()):
    """A managed oneshot unit running ``/bin/bash <script>``."""
    return ("".join("# %s\n" % h for h in header)
            + "[Unit]\nDescription=%s\n\n[Service]\nType=oneshot\n" % description
            + "".join(line + "\n" for line in extra)
            + "ExecStart=/bin/bash %s\n" % script)


def render_timer(header, description, schedule, unit):
    """A managed persistent timer triggering ``unit``."""
    return ("".join("# %s\n" % h for h in header)
            + "[Unit]\nDescription=%s\n\n[Timer]\n" % description
            + "".join(line + "\n" for line in schedule)
            + "Persistent=true\nUnit=%s\n\n[Install]\nWantedBy=timers.target\n" % unit)


def accounts_on_host(host_name, accounts=None):
    """Sorted declared project accounts whose ``host`` is ``host_name``."""
    if accounts is None:
        import cli_account_bootstrap as bootstrap
        accounts = bootstrap.SERVICE_ACCOUNTS
    return sorted(a for a, spec in accounts.items()
                  if (spec or {}).get("host") == host_name)


def render_script(accounts, log_path, run_dir):
    """The root rung script. ``accounts`` = the declared owners it may clean
    up after; an empty list makes every candidate a ``SKIP-OWNER``."""
    owners = " ".join(shlex.quote(a) for a in accounts)
    globs = " ".join("%s=%s" % (tag, shlex.quote(g)) for tag, g in SCRATCH_SHAPES)
    return (
        "#!/bin/bash\n"
        "# Managed by airuleset (#1456) — root rung: stale project scratch in /tmp.\n"
        "# Removes ONLY a declared shape, owned by a declared account, idle and\n"
        "# held by no process; the rm runs as the owner. Never /home, never *.tgz.\n"
        "set -uo pipefail\n"
        "log=%s\n"
        "dry=${AIRULESET_DGTMP_DRY:-}\n"
        "tmp_root=%s\n"
        "proc=%s\n"
        "owners=(%s)\n"
        "shapes=(%s)\n"
        "idle_min=%d\n"
        "%s"
        "_note() { _log \"$*\"; echo \"$*\"; }\n"
        "_owner_ok() { local o; for o in \"${owners[@]}\"; do "
        "[ \"$o\" = \"$1\" ] && return 0; done; return 1; }\n"
        "# The top-level /tmp names a path line points into (find %%l, maps).\n"
        "_tops() { awk -v r=\"$tmp_root/\" '{ s = \"\"\n"
        "  if (substr($0, 1, length(r)) == r) s = $0\n"
        "  else { i = index($0, \" \" r); if (i) s = substr($0, i + 1) }\n"
        "  if (s == \"\") next\n"
        "  rest = substr(s, length(r) + 1); n = index(rest, \"/\")\n"
        "  print (n ? substr(rest, 1, n - 1) : rest) }'; }\n"
        "mkdir -p %s 2>/dev/null || true\n"
        "touch \"$log\" 2>/dev/null || true\n"
        "cands=()\n"
        "for shape in \"${shapes[@]}\"; do\n"
        "    tag=${shape%%%%=*}; glob=${shape#*=}\n"
        "    while IFS= read -r -d '' d; do cands+=(\"$tag=$d\"); done "
        "< <(find \"$tmp_root\" -mindepth 1 -maxdepth 1 -type d -name \"$glob\" -print0 2>/dev/null)\n"
        "done\n"
        "if [ ${#cands[@]} -eq 0 ]; then echo \"TMP-SCRATCH no candidate in $tmp_root\"; exit 0; fi\n"
        "_note \"TMP-SCRATCH start: ${#cands[@]} candidate(s), idle >= ${idle_min} min, owners: ${owners[*]}\"\n"
        "pids=( \"$proc\"/[0-9]* )\n"
        "if [ ! -d \"${pids[0]}\" ]; then\n"
        "    _note \"TMP-SCRATCH SKIP-ALL no pid readable under $proc — holders unknown\"\n"
        "    exit 0\n"
        "fi\n"
        "links=(); maps=()\n"
        "for p in \"${pids[@]}\"; do links+=(\"$p/cwd\" \"$p/root\" \"$p/exe\" \"$p/fd\"); maps+=(\"$p/maps\"); done\n"
        "held=$( { find \"${links[@]}\" -maxdepth 1 -lname \"$tmp_root/*\" -printf '%%l\\n' 2>/dev/null\n"
        "    cat \"${maps[@]}\" 2>/dev/null; } | _tops | sort -u )\n"
        "dev_tmp=$(stat -c %%d \"$tmp_root\")\n"
        "for c in \"${cands[@]}\"; do\n"
        "    tag=${c%%%%=*}; d=${c#*=}; name=${d##*/}\n"
        "    if [ -L \"$d\" ] || [ ! -d \"$d\" ]; then _note \"SKIP-SYMLINK $d ($tag)\"; continue; fi\n"
        "    if [ \"$(stat -c %%d \"$d\")\" != \"$dev_tmp\" ]; then _note \"SKIP-MOUNT $d ($tag)\"; continue; fi\n"
        "    owner=$(stat -c %%U \"$d\")\n"
        "    if ! _owner_ok \"$owner\"; then _note \"SKIP-OWNER $d ($tag owner=$owner)\"; continue; fi\n"
        "    recent=$(find \"$d\" -mmin \"-$idle_min\" -print -quit 2>/dev/null); rc=$?\n"
        "    if [ -n \"$recent\" ] || [ \"$rc\" -ne 0 ]; then\n"
        "        _note \"SKIP-RECENT $d ($tag owner=$owner rc=$rc)\"; continue\n"
        "    fi\n"
        "    if printf '%%s\\n' \"$held\" | grep -Fxq -- \"$name\"; then\n"
        "        _note \"SKIP-BUSY $d ($tag owner=$owner — a live process holds it)\"; continue\n"
        "    fi\n"
        "    bytes=$(du -sb --one-file-system \"$d\" 2>/dev/null | cut -f1)\n"
        "    why=\"$tag owner=$owner idle>=${idle_min}min bytes=${bytes:-?}\"\n"
        "    if [ -n \"$dry\" ]; then _note \"WOULD-DELETE $d ($why)\"; continue; fi\n"
        "    if runuser -u \"$owner\" -- rm -rf --one-file-system -- \"$d\" 2>/dev/null "
        "&& [ ! -e \"$d\" ]; then\n"
        "        _note \"DELETED $d ($why)\"\n"
        "    else\n"
        "        _note \"FAIL $d ($why)\"\n"
        "    fi\n"
        "done\n"
        "_note \"TMP-SCRATCH COMPLETE\"\n"
        % (shlex.quote(log_path), shlex.quote(TMP_ROOT), shlex.quote(PROC_ROOT),
           owners, globs, IDLE_HOURS * 60,
           JOURNAL_FN, shlex.quote(run_dir))
    )


def render_service():
    return render_oneshot_service(
        ("Managed by airuleset (#1456) — root rung: stale project scratch in /tmp.",),
        "airuleset disk-guard root /tmp scratch rung (#1456)", SCRIPT_PATH,
        extra=("Nice=19", "IOSchedulingClass=idle"))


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
