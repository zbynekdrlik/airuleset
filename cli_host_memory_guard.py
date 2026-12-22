"""Box-wide memory guard for shared workstations (#1224) — a pure leaf.

dev1 froze three times on 15.12.2026 and needed two hard resets. The legacy
``newlevel`` account (uid 1000) held 26 GB and then 60 GB of RAM + swap in
runaway ``bash`` processes of a test run. Per-account caps existed only for the
bootstrapped project accounts (``cli_account_hardening`` step 3d-mem, #1416), so
an account that was never bootstrapped (``newlevel``, and any future one) had
``MemoryMax=infinity``. The global OOM killer then picked small services and the
box thrashed instead of recovering.

This leaf closes that category, not one account:

* A TEMPLATE drop-in on ``user-.slice`` caps EVERY account, present and future.
  A project account's own 3d-mem drop-in (``user-<uid>.slice.d``) is more
  specific, so it still wins. No MemoryHigh band (#1447): between High and Max a
  slice crawls in swap for hours, while with High=infinity the memcg OOM killer
  ends the largest task at MemoryMax (measured on dev1 15.12.: a 16 GB
  allocation killed after 8 s, box load unaffected).
* ``user-0.slice`` is exempt: a root recovery session must never be capped.
* ``user.slice`` as a whole stays below RAM, so sshd and tailscaled keep memory
  even when several accounts run high at once.
* ``ssh.service`` and ``tailscaled.service`` get ``OOMScoreAdjust=-1000`` and
  ``MemoryMin``: their pages are never reclaimed, so ssh answers while users
  thrash (owner 15.12.: "ssh má bežať v pamäti").

* ``/.cargo/config.toml`` limits ONE Cargo build to the host's ``cargo_jobs``
  (#1523). Cargo reads the config of every parent folder, so this one covers
  /home and /tmp. Without it each build starts a compiler per core, and eight
  builds at once gave dev1 a load of 133 on 16 cores. A project overrides it
  with ``CARGO_BUILD_JOBS`` or its own ``.cargo/config.toml``.

Installed by ``cli_disk_guard_root`` on every host that sets ``memory_guard``.
"""

USER_TEMPLATE_PATH = "/etc/systemd/system/user-.slice.d/50-airuleset-memcap.conf"
ROOT_EXEMPT_PATH = "/etc/systemd/system/user-0.slice.d/50-airuleset-memcap.conf"
USER_SLICE_PATH = "/etc/systemd/system/user.slice.d/50-airuleset-memcap.conf"
PROTECTED_SERVICES = ("ssh", "tailscaled")
CARGO_CONFIG_PATH = "/.cargo/config.toml"

ACCOUNT_MAX_PCT = 40      # a host's `memory_guard` may name another share; same ceiling as the project accounts (#1416) and subdev (#1321)
ACCOUNT_SWAP_MAX = "2G"   # same as #1416
ALL_USERS_MAX_PCT = 90    # leaves ~10 % of RAM to system.slice (sshd, tailscale, journald)
PROTECT_MEMORY_MIN = "128M"


def protect_path(service):
    return "/etc/systemd/system/%s.service.d/50-airuleset-protect.conf" % service


def _pct(memory_guard):
    """``True`` = the default share, a number = this host's own."""
    return ACCOUNT_MAX_PCT if memory_guard is True else memory_guard


def render_user_template(memory_guard=True):
    return ("# Managed by airuleset (#1224). Caps EVERY account, so one account never\n"
            "# takes the box. A project account's own user-<uid>.slice.d drop-in wins.\n"
            "[Slice]\nMemoryHigh=infinity\nMemoryMax=%d%%\nMemorySwapMax=%s\n"
            % (_pct(memory_guard), ACCOUNT_SWAP_MAX))


def render_root_exempt():
    return ("# Managed by airuleset (#1224). The user-.slice template also matches\n"
            "# uid 0; a root recovery session is never capped.\n"
            "[Slice]\nMemoryHigh=infinity\nMemoryMax=infinity\nMemorySwapMax=infinity\n")


def render_user_slice():
    return ("# Managed by airuleset (#1224). All accounts together leave RAM to the\n"
            "# system slice (sshd, tailscale).\n"
            "[Slice]\nMemoryHigh=infinity\nMemoryMax=%d%%\n" % ALL_USERS_MAX_PCT)


def render_protect():
    return ("# Managed by airuleset (#1224). Stays reachable while accounts thrash:\n"
            "# never chosen by the OOM killer, its pages never reclaimed.\n"
            "[Service]\nOOMScoreAdjust=-1000\nMemoryMin=%s\n" % PROTECT_MEMORY_MIN)


def render_cargo_config(jobs):
    return ("# Managed by airuleset (#1523). This box is shared: one build may not take all cores.\n"
            "# A project overrides it with CARGO_BUILD_JOBS or its own .cargo/config.toml.\n"
            "[build]\njobs = %d\n" % jobs)


def guard_files(cargo_jobs=None, memory_guard=True):
    """(path, content, mode) triples for ``cli_disk_guard_root``'s installer."""
    files = [(USER_TEMPLATE_PATH, render_user_template(memory_guard), "0644"),
             (ROOT_EXEMPT_PATH, render_root_exempt(), "0644"),
             (USER_SLICE_PATH, render_user_slice(), "0644")]
    files += [(protect_path(s), render_protect(), "0644") for s in PROTECTED_SERVICES]
    if cargo_jobs:
        files.append((CARGO_CONFIG_PATH, render_cargo_config(cargo_jobs), "0644"))
    return files


def build_readback(memory_guard=True):
    """Shell read-back run after ``daemon-reload``: every live account cgroup
    (the kernel's ``memory.max``, not the unit config) is capped below
    ``ALL_USERS_MAX_PCT`` of RAM, at least one is checked, and ssh (always) and
    tailscaled (when installed) are OOM-protected, else ``fail=1``.
    ``MG_CGROOT`` overrides ``/sys/fs/cgroup`` for tests."""
    return "\n".join([
        "# memory guard read-back (#1224)",
        'mg_total=$(awk \'/^MemTotal:/ {print $2*1024}\' /proc/meminfo)',
        'mg_exp=$((mg_total * %d / 100)); mg_n=0' % _pct(memory_guard),
        'for mg_f in "${MG_CGROOT:-/sys/fs/cgroup}"/user.slice/user-*.slice/memory.max; do',
        '    mg_s=$(basename "$(dirname "$mg_f")"); [ -f "$mg_f" ] && [ "$mg_s" != user-0.slice ] '
        '|| continue',
        '    mg_v=$(cat "$mg_f"); mg_n=$((mg_n + 1))',
        '    if [ "$mg_v" = max ] || [ "$mg_v" -gt $((mg_total * %d / 100)) ]; then echo "  ⚠ '
        'DISK-GUARD-ROOT VERIFY FAIL: $mg_s has no MemoryMax (memory.max=$mg_v)" >&2; fail=1; fi'
        % ALL_USERS_MAX_PCT,
        'done',
        '[ "$mg_n" -gt 0 ] || { echo "  ⚠ DISK-GUARD-ROOT VERIFY FAIL: no account cgroup '
        'checked" >&2; fail=1; }',
        'for mg_u in %s; do' % " ".join(s + ".service" for s in PROTECTED_SERVICES),
        '    [ "$mg_u" = ssh.service ] || systemctl cat "$mg_u" >/dev/null 2>&1 || continue',
        '    [ "$(systemctl show -p OOMScoreAdjust --value "$mg_u")" = -1000 ] || '
        '{ echo "  ⚠ DISK-GUARD-ROOT VERIFY FAIL: $mg_u not OOM-protected" >&2; fail=1; }',
        'done',
        'echo "  memory-guard: accounts MemoryMax %d%% (~$((mg_exp / 1073741824)) GB), '
        'user.slice %d%%, ssh+tailscaled protected"' % (_pct(memory_guard), ALL_USERS_MAX_PCT),
    ])
