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
  v pamäti"). ``system.slice`` gets the sum of both (#1523): the kernel gives a
  service no more than its parent has. tailscaled also gets ``OOMScoreAdjust=-1000``; ssh must NOT (#1533):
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
  builds at once gave dev1 a load of 133 on 16 cores. It also builds foreign
  libraries without debug information (#1611: a fifth less on the disk, a tenth
  less time). A project overrides it in its own ``.cargo/config.toml``.

Installed by ``cli_disk_guard_root`` on every host that sets ``memory_guard``.
"""

USER_TEMPLATE_PATH = "/etc/systemd/system/user-.slice.d/50-airuleset-memcap.conf"
ROOT_EXEMPT_PATH = "/etc/systemd/system/user-0.slice.d/50-airuleset-memcap.conf"
USER_SLICE_PATH = "/etc/systemd/system/user.slice.d/50-airuleset-memcap.conf"
PROTECTED_SERVICES = ("ssh", "tailscaled")
SYSTEM_SLICE_PATH = "/etc/systemd/system/system.slice.d/50-airuleset-protect.conf"
CARGO_CONFIG_PATH = "/.cargo/config.toml"
USER_MANAGER_PATH = "/etc/systemd/system/user@.service.d/50-airuleset-oom.conf"
USER_SERVICES_PATH = "/etc/systemd/user.conf.d/50-airuleset-oom.conf"

ACCOUNT_MAX_PCT = 40      # a host's `memory_guard` may name another share; same ceiling as the project accounts (#1416) and subdev (#1321)
ACCOUNT_SWAP_MAX = "2G"   # same as #1416; a host's `memory_swap` may name more (#1523: full at 2 GB, the kernel ended CI jobs with 25 GB of swap free)
ALL_USERS_MAX_PCT = 90    # leaves ~10 % of RAM to system.slice (sshd, tailscale, journald)
PROTECT_MEMORY_MIN = "128M"
PARENT_MEMORY_MIN = 256     # MB, one share for each of PROTECTED_SERVICES


def protect_path(service):
    return "/etc/systemd/system/%s.service.d/50-airuleset-protect.conf" % service


def _pct(memory_guard):
    """``True`` = the default share, a number = this host's own."""
    return ACCOUNT_MAX_PCT if memory_guard is True else memory_guard


def render_user_template(memory_guard=True, memory_swap=None):
    return ("# Managed by airuleset (#1224). Caps EVERY account, so one account never\n"
            "# takes the box. A project account's own user-<uid>.slice.d drop-in wins.\n"
            "[Slice]\nMemoryHigh=infinity\nMemoryMax=%d%%\nMemorySwapMax=%s\n"
            % (_pct(memory_guard), memory_swap or ACCOUNT_SWAP_MAX))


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


def render_parent():
    return ("# Managed by airuleset (#1523). ssh and tailscaled keep 128 MB each, and the kernel gives\n"
            "# them no more than their parent has.\n"
            "[Slice]\nMemoryMin=%dM\n" % PARENT_MEMORY_MIN)


def build_parent_step():
    """Shell after ``daemon-reload`` and ``fail=0``: the kernel's own value for ``system.slice``, else ``fail=1``."""
    return r'''mg_k=$(cat "${MG_CGROOT:-/sys/fs/cgroup}/system.slice/memory.min" 2>/dev/null || echo 0)
if [ "$mg_k" != max ] && [ "$mg_k" -lt %d ]; then
    echo "  ⚠ DISK-GUARD-ROOT VERIFY FAIL: system.slice keeps $mg_k bytes for ssh and tailscaled (#1523)" >&2; fail=1; fi''' % (
        PARENT_MEMORY_MIN << 20)


def user_manager_files():
    """(path, content): the size alone decides which program ends at an account's limit."""
    head = "# Managed by airuleset (#1533): at the memory limit the biggest program ends, not the small services.\n"
    return [(USER_MANAGER_PATH, head + "[Service]\nOOMScoreAdjust=0\n"),
            (USER_SERVICES_PATH, head + "[Manager]\nDefaultOOMScoreAdjust=0\n")]


CARGO_LIBS = '[profile.dev.package."*"]\ndebug = false\n'


def render_cargo_config(jobs):
    return ("# Managed by airuleset (#1523, #1611). This box is shared: one build may not take all cores,\n"
            "# and debug information was four fifths of every test program. A backtrace still names each\n"
            "# function, with the line in the project's own code. A project overrides it in its own\n"
            "# .cargo/config.toml, for one build with CARGO_BUILD_JOBS or cargo --config.\n"
            '[build]\njobs = %d\n\n[profile.dev]\ndebug = "line-tables-only"\n\n%s' % (jobs, CARGO_LIBS))


def guard_files(cargo_jobs=None, memory_guard=True, memory_swap=None):
    """(path, content, mode) triples for ``cli_disk_guard_root``'s installer."""
    files = [(USER_TEMPLATE_PATH, render_user_template(memory_guard, memory_swap), "0644"),
             (ROOT_EXEMPT_PATH, render_root_exempt(), "0644"),
             (USER_SLICE_PATH, render_user_slice(), "0644"),
             (SYSTEM_SLICE_PATH, render_parent(), "0644")]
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
    ``user.slice`` killable again, but leaves an account alone that root keeps memory for
    (``MemoryMin`` on its slice, #1566: a training that must not be ended), and says so. When one
    of them is a child of the ssh listener, a login got the value from it, so the listener is restarted once (open sessions stay, ``KillMode=process``);
    not while the unit itself has a value, a restart would change nothing. Then the listener has its
    own -1000, the unit 0 and no login less than 0, else ``fail=1``. ``MG_PAUSE``: seconds, for tests."""
    return r'''# logins must stay killable (#1533)
mg_kept=()
for mg_s in "${MG_CGROOT:-/sys/fs/cgroup}"/user.slice/user-*.slice; do
    [ "$(cat "$mg_s/memory.min" 2>/dev/null || echo 0)" != 0 ] || continue
    mg_kept+=(-path "$mg_s" -prune -o)
    echo "  memory-guard: ${mg_s##*/} left alone, root keeps memory for it (#1566)"
done
mg_below() {    # one grep over all of them: a busy box has thousands
    find "${MG_CGROOT:-/sys/fs/cgroup}/user.slice" "${mg_kept[@]}" -name cgroup.procs -exec cat {} + 2>/dev/null |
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
    """Shell after ``fail=0`` (#1558): what an account with a tmux window runs in the slice of another one moves to
    a scope in its own slice, the window first, and goes on running. It looks for processes and not for windows, so
    a move that came late or was cut short is finished by the next run. Memory counted before stays with the old
    slice until it is freed. Accounts without a window (a deploy with ``runuser``), root and a container's users are
    left alone. ``MG_PAUSE``: seconds, for tests."""
    return r'''# an account's window counts for the account (#1558)
mg_scan() {    # "<uid> <pid> <home|away> <server|-> <cgroup>" of every living process in an account's slice, in one go
    { grep -aHsE '^(Name|State|Uid):' "${MG_PROC:-/proc}"/[0-9]*/status; grep -aHs '^0::' "${MG_PROC:-/proc}"/[0-9]*/cgroup; } |
        awk -F '\t' '{ p = $1; sub(/\/(status|cgroup):.*/, "", p); sub(/.*\//, "", p) }
            $1 ~ /:Name:$/ { name[p] = $2 }
            $1 ~ /:State:$/ { ended[p] = $2 ~ /^[ZX]/ }
            $1 ~ /:Uid:$/ { uid[p] = $2 }
            $1 ~ /cgroup:0::\/user\.slice\/user-[0-9]+\.slice\// { g = $1; sub(/.*cgroup:0::/, "", g); at[p] = g }
            END { for (p in at) if (uid[p] >= 1000 && !ended[p]) print uid[p], p,
                (index(at[p], "/user.slice/user-" uid[p] ".slice/") == 1 ? "home" : "away"),
                (name[p] == "tmux: server" ? "server" : "-"), at[p] }' || true
}
mg_room() {    # half of a limit is free: the window brings its tasks and takes its next memory there; idle cache is free
    mg_a=$(cat "$1.current" 2>/dev/null || echo 0); mg_b=$(cat "$1.max" 2>/dev/null || echo max)
    mg_f=$(awk '$1 == "inactive_file" { print $2 }' "$1.stat" 2>/dev/null || true)
    [ "$mg_b" = max ] || [ "$(((mg_a - ${mg_f:-0}) * 2))" -lt "$mg_b" ]
}
mg_all=$(mg_scan)
for mg_u in $(awk '$3 == "away" { a[$1] } $4 == "server" { s[$1] } END { for (u in a) if (u in s) print u }' <<< "$mg_all"); do
    mg_who=$(id -nu "$mg_u" 2>/dev/null) || continue        # a container's user is no account
    mg_home="${MG_CGROOT:-/sys/fs/cgroup}/user.slice/user-$mg_u.slice"
    if ! mg_room "$mg_home/memory" || ! mg_room "$mg_home/pids"; then
        echo "  ⚠ memory-guard: the window of $mg_who stays under another limit for now, its own is half used (#1558)"; continue; fi
    # only into a scope made here: another one ends with the test or the service it belongs to
    mg_to=$(awk -v u="$mg_u" '$1 == u && $5 ~ "^/user.slice/user-" u ".slice/airuleset-window-" { print $5; exit }' <<< "$mg_all")
    if [ -z "$mg_to" ]; then
        mg_p=$(awk -v u="$mg_u" '$1 == u && $3 == "away" && (!p || $4 == "server") { p = $2 } END { print p }' <<< "$mg_all")
        timeout 10 busctl --timeout=5 call org.freedesktop.systemd1 /org/freedesktop/systemd1 org.freedesktop.systemd1.Manager \
            StartTransientUnit 'ssa(sv)a(sa(sv))' "airuleset-window-$mg_u-$mg_p.scope" fail 5 \
            Description s "tmux window of $mg_who (#1558)" Slice s "user-$mg_u.slice" OOMPolicy s continue \
            TasksMax t 18446744073709551615 PIDs au 1 "$mg_p" 0 > /dev/null || true
        for mg_i in 1 2 3 4 5 6; do
            mg_to=$(sed -n "s|^0::\(/user.slice/user-$mg_u.slice/airuleset-window-.*\)|\1|p" "${MG_PROC:-/proc}/$mg_p/cgroup" 2>/dev/null || true)
            [ -z "$mg_to" ] && [ -d "${MG_PROC:-/proc}/$mg_p" ] || break
            sleep "${MG_PAUSE:-0.5}"
        done
    fi
    for mg_i in 1 2 3 4; do      # again: a program may have started another one meanwhile; the last round only looks
        mg_left=$(mg_scan | awk -v u="$mg_u" '$1 == u && $3 == "away" { print $2, $5 }')
        [ -n "$mg_left" ] && [ -n "$mg_to" ] && [ "$mg_i" -lt 4 ] || break
        while read -r mg_q mg_from; do
            [ "$(cat "${MG_PROC:-/proc}/$mg_q/cgroup" 2>/dev/null || true)" = "0::$mg_from" ] || continue   # it went elsewhere
            echo "$mg_q" | tee -a "${MG_CGROOT:-/sys/fs/cgroup}$mg_to/cgroup.procs" > /dev/null 2>&1 || true
        done <<< "$mg_left"
    done
    if [ -z "$mg_left$mg_to" ]; then continue           # the window was closed meanwhile
    elif [ -z "$mg_left" ]; then echo "  memory-guard: what $mg_who runs counts for its own limit now (#1558)"
    else echo "  ⚠ DISK-GUARD-ROOT VERIFY FAIL: $mg_who still has $(wc -l <<< "$mg_left") processes under another limit (#1558)" >&2; fail=1; fi
done'''


def build_readback(memory_guard=True):
    """Shell read-back run after ``daemon-reload``: every live account cgroup
    (the kernel's ``memory.max``, not the unit config) is capped below
    ``ALL_USERS_MAX_PCT`` of RAM and has a limit of swap, at least one is checked, ssh passes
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
        '    mg_v=$(cat "${mg_f%/*}/memory.swap.max" 2>/dev/null || echo max)    # no slice any more = logged out',
        '    if [ "$mg_v" = max ] && [ -d "${mg_f%/*}" ]; then echo "  ⚠ '
        'DISK-GUARD-ROOT VERIFY FAIL: $mg_s has no MemorySwapMax" >&2; fail=1; fi',
        'done',
        '[ "$mg_n" -gt 0 ] || { echo "  ⚠ DISK-GUARD-ROOT VERIFY FAIL: no account cgroup '
        'checked" >&2; fail=1; }',
        'if systemctl cat tailscaled.service >/dev/null 2>&1 && '
        '[ "$(systemctl show -p OOMScoreAdjust --value tailscaled.service)" != -1000 ]; then',
        '    echo "  ⚠ DISK-GUARD-ROOT VERIFY FAIL: tailscaled.service not OOM-protected" >&2; fail=1; fi',
        build_parent_step(),
        build_manager_step(),
        build_ssh_step(),
        build_window_step(),
        'echo "  memory-guard: accounts MemoryMax %d%% (~$((mg_exp / 1073741824)) GB), '
        'user.slice %d%%, ssh+tailscaled protected"' % (_pct(memory_guard), ALL_USERS_MAX_PCT),
    ])
