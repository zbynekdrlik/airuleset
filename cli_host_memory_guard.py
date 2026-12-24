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
* ``ssh.service`` and ``tailscaled.service`` get ``MemoryMin``: their pages are
  never reclaimed, so ssh answers while users thrash (owner 15.12.: "ssh má bežať
  v pamäti"). tailscaled also gets ``OOMScoreAdjust=-1000``; ssh must NOT (#1533):
  sshd puts its own listener at -1000 and gives every login the value it was
  started with, so with a value on the unit nothing in an account could be ended
  at its limit, and Claude itself crashed.
* An account's service manager and its services start with 0 (#1533). Ubuntu gives
  them 100 and 200, which counts like 2.9 GB at a limit of 14.5 GB: the kernel ended
  the manager with all its timers before the test that had filled the memory.

* An account's window is in the account's slice (#1558). A tmux server stays in the slice of the
  session that started it, so one started by root or newlevel counted for them.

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
USER_MANAGER_PATH = "/etc/systemd/system/user@.service.d/50-airuleset-oom.conf"
USER_SERVICES_PATH = "/etc/systemd/user.conf.d/50-airuleset-oom.conf"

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


def render_protect(service, adjust=-1000):
    if service == "ssh":
        return ("# Managed by airuleset (#1224). Its pages are never reclaimed. No OOM value here:\n"
                "# sshd protects its listener itself and hands this one to every login (#1533).\n"
                "[Service]\nMemoryMin=%s\n" % PROTECT_MEMORY_MIN)
    return ("# Managed by airuleset (#1224). Stays reachable while accounts thrash:\n"
            "# never chosen by the OOM killer, its pages never reclaimed.\n"
            "[Service]\nOOMScoreAdjust=%d\nMemoryMin=%s\n" % (adjust, PROTECT_MEMORY_MIN))


def user_manager_files():
    """(path, content): the size alone decides which program ends at an account's limit."""
    head = "# Managed by airuleset (#1533): at the memory limit the biggest program ends, not the small services.\n"
    return [(USER_MANAGER_PATH, head + "[Service]\nOOMScoreAdjust=0\n"),
            (USER_SERVICES_PATH, head + "[Manager]\nDefaultOOMScoreAdjust=0\n")]


def render_cargo_config(jobs):
    return ("# Managed by airuleset (#1523). This box is shared: one build may not take all cores.\n"
            "# A project overrides it with CARGO_BUILD_JOBS or its own .cargo/config.toml.\n"
            "[build]\njobs = %d\n" % jobs)


def guard_files(cargo_jobs=None, memory_guard=True):
    """(path, content, mode) triples for ``cli_disk_guard_root``'s installer."""
    files = [(USER_TEMPLATE_PATH, render_user_template(memory_guard), "0644"),
             (ROOT_EXEMPT_PATH, render_root_exempt(), "0644"),
             (USER_SLICE_PATH, render_user_slice(), "0644")]
    files += [(protect_path(s), render_protect(s), "0644") for s in PROTECTED_SERVICES]
    files += [(path, text, "0644") for path, text in user_manager_files()]
    if cargo_jobs:
        files.append((CARGO_CONFIG_PATH, render_cargo_config(cargo_jobs), "0644"))
    return files


def build_manager_step():
    """Shell after the files of ``user_manager_files`` are written (#1533): a running service manager of
    an account reads them, and it and its services get 0 now. Other values stay."""
    return r'''for mg_d in "${MG_RUN:-/run/user}"/*/systemd/private; do
    mg_u=${mg_d%/systemd/private}; mg_u=${mg_u##*/}; mg_n=$(id -nu "$mg_u" 2>/dev/null) || continue
    mg_c="timeout -k 2 5 runuser -u $mg_n -- env XDG_RUNTIME_DIR=/run/user/$mg_u systemctl --user"   # root's own limit
    [ "$($mg_c show -p DefaultOOMScoreAdjust --value 2>/dev/null)" = 0 ] || $mg_c daemon-reload || true
done
find "${MG_CGROOT:-/sys/fs/cgroup}/user.slice" -path '*/user@*.service/*' -name cgroup.procs -exec cat {} + 2>/dev/null |
    sed "s|.*|${MG_PROC:-/proc}/&/oom_score_adj|" | { xargs -r grep -lsxE '100|200' || true; } |
    while read -r mg_f; do { echo 0 > "$mg_f"; } 2>/dev/null || true; done || true'''


def build_ssh_step():
    """Shell after ``daemon-reload`` and ``fail=0`` (#1533): makes every process below 0 under
    ``user.slice`` killable again. When one of them is a child of the ssh listener, a login got the
    value from it, so the listener is restarted once (open sessions stay, ``KillMode=process``);
    not while the unit itself has a value, a restart would change nothing. Then the listener has its
    own -1000, the unit 0 and no login less than 0, else ``fail=1``. ``MG_PAUSE``: seconds, for tests."""
    return r'''# logins must stay killable (#1533)
mg_below() {    # one grep over all of them: a busy box has thousands
    find "${MG_CGROOT:-/sys/fs/cgroup}/user.slice" -name cgroup.procs -exec cat {} + 2>/dev/null |
        sed "s|.*|${MG_PROC:-/proc}/&/oom_score_adj|" | xargs -r grep -ls '^-' | sed 's|/oom_score_adj$||; s|.*/||' || true
}
mg_show() { systemctl show -p "$1" --value ssh.service || true; }
mg_l=$(mg_show MainPID); mg_gave=""
for mg_p in $(mg_below); do
    if grep -qsE "^PPid:[[:space:]]+${mg_l:-0}\$" "${MG_PROC:-/proc}/$mg_p/status"; then mg_gave=1; fi
done
if [ -n "$mg_gave" ] && [ "$(mg_show OOMScoreAdjust)" = 0 ]; then
    if sshd -t && systemctl restart ssh.service; then
        echo "  memory-guard: sshd restarted, its logins had inherited an OOM protection (#1533)"
    else echo "  ⚠ DISK-GUARD-ROOT VERIFY FAIL: ssh.service not restarted, sshd -t or the restart failed" >&2; fail=1; fi
fi
if [ -n "$(mg_below)" ]; then for mg_i in 1 2 3; do    # again after a pause: a login may have been on its way
    for mg_p in $(mg_below); do { echo 0 > "${MG_PROC:-/proc}/$mg_p/oom_score_adj"; } 2>/dev/null || true; done
    sleep "${MG_PAUSE:-1}"
done; fi
if [ "$(cat "${MG_PROC:-/proc}/$(mg_show MainPID)/oom_score_adj" 2>/dev/null || true)" != -1000 ]; then
    echo "  ⚠ DISK-GUARD-ROOT VERIFY FAIL: the ssh listener is not OOM-protected" >&2; fail=1; fi
if [ "$(mg_show OOMScoreAdjust)" != 0 ] || [ -n "$(mg_below)" ]; then
    echo "  ⚠ DISK-GUARD-ROOT VERIFY FAIL: ssh gives its logins an OOM protection (#1533)" >&2; fail=1; fi'''


def build_window_step():
    """Shell after ``fail=0`` (#1558): a tmux server of an account in the slice of another one gets a scope in its
    own, and the account's processes beside it follow. systemd takes them while they run; memory counted before stays
    with the old slice until it is freed. Windows of root and of a system service stay where they are."""
    return r'''# an account's window counts for the account (#1558)
mg_group() { sed -n 's/^0:://p' "${MG_PROC:-/proc}/$1/cgroup" 2>/dev/null || true; }
mg_uid() { awk '$1 == "Uid:" { print $2 }' "${MG_PROC:-/proc}/$1/status" 2>/dev/null || true; }
for mg_p in $(grep -lsx 'tmux: server' "${MG_PROC:-/proc}"/[0-9]*/comm | sed 's|/comm$||; s|.*/||' || true); do
    mg_u=$(mg_uid "$mg_p"); mg_old=$(mg_group "$mg_p")
    [ "${mg_u:-0}" -ge 1000 ] || continue
    case "$mg_old" in "/user.slice/user-$mg_u.slice/"*) continue ;; /user.slice/user-*) ;; *) continue ;; esac
    busctl call org.freedesktop.systemd1 /org/freedesktop/systemd1 org.freedesktop.systemd1.Manager StartTransientUnit \
        'ssa(sv)a(sa(sv))' "airuleset-window-$mg_u-$mg_p.scope" fail 4 Description s "tmux window of uid $mg_u (#1558)" \
        Slice s "user-$mg_u.slice" OOMPolicy s continue PIDs au 1 "$mg_p" 0 > /dev/null || true
    mg_new=""
    for mg_i in 1 2 3 4 5 6; do
        case "$(mg_group "$mg_p")" in "/user.slice/user-$mg_u.slice/"*) mg_new=$(mg_group "$mg_p"); break ;; esac
        sleep "${MG_PAUSE:-0.5}"
    done
    mg_who=$(id -nu "$mg_u" 2>/dev/null || echo "uid $mg_u")
    if [ -z "$mg_new" ]; then
        echo "  ⚠ DISK-GUARD-ROOT VERIFY FAIL: the window of $mg_who stays in $mg_old (#1558)" >&2; fail=1; continue; fi
    for mg_i in 1 2 3; do    # again: a program may have started another one meanwhile
        for mg_q in $(cat "${MG_CGROOT:-/sys/fs/cgroup}$mg_old/cgroup.procs" 2>/dev/null || true); do
            if [ "$(mg_uid "$mg_q")" = "$mg_u" ] && [ "$(mg_group "$mg_q")" = "$mg_old" ]; then
                { echo "$mg_q" >> "${MG_CGROOT:-/sys/fs/cgroup}$mg_new/cgroup.procs"; } 2>/dev/null || true; fi
        done
    done
    echo "  memory-guard: the window of $mg_who counts for its own limit now, before: $mg_old (#1558)"
done'''


def build_readback(memory_guard=True):
    """Shell read-back run after ``daemon-reload``: every live account cgroup
    (the kernel's ``memory.max``, not the unit config) is capped below
    ``ALL_USERS_MAX_PCT`` of RAM, at least one is checked, ssh passes
    ``build_ssh_step`` and tailscaled (when installed) is OOM-protected, else ``fail=1``.
    ``MG_CGROOT`` and ``MG_PROC`` override ``/sys/fs/cgroup`` and ``/proc`` for tests."""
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
        'if systemctl cat tailscaled.service >/dev/null 2>&1 && '
        '[ "$(systemctl show -p OOMScoreAdjust --value tailscaled.service)" != -1000 ]; then',
        '    echo "  ⚠ DISK-GUARD-ROOT VERIFY FAIL: tailscaled.service not OOM-protected" >&2; fail=1; fi',
        build_manager_step(),
        build_ssh_step(),
        build_window_step(),
        'echo "  memory-guard: accounts MemoryMax %d%% (~$((mg_exp / 1073741824)) GB), '
        'user.slice %d%%, ssh+tailscaled protected"' % (_pct(memory_guard), ALL_USERS_MAX_PCT),
    ])
