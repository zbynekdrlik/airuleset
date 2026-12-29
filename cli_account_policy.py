"""Sudo policy of a project-account declaration (#1184, #1186).

The privilege axis of ``cli_account_bootstrap.SERVICE_ACCOUNTS`` is validated
here, fail-closed, before anything is rendered into a root script (#1232
removed the second axis, the ssh reach rule):

  * ``validate_sudo`` — ``sudo: False`` (no route), ``sudo: True`` (ONE scoped
    ``NOEXEC`` rule over system binaries with explicit arguments) or (#1186)
    ``sudo: "commands"`` (exact ``/usr/local/sbin/<account>-<name>`` project
    scripts, proven root-owned and account-unwritable by the bootstrap).

Plus the small read helper the renderer and ``accounts status`` share
(``sudo_label``). Split out of ``cli_account_bootstrap`` (#1186) so the
declaration module stays a declaration + renderer. Stdlib only, plus the
pure-render sibling ``cli_account_hardening``; ``cli_fleet`` is imported lazily.
"""
import copy
import re

import cli_account_hardening as hardening

# Shared with cli_account_bootstrap (it aliases these; one definition each).
ONE_LINE_RE = re.compile(r"[^\n\r]+")
TOKEN_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*")    # names, `user@` of a box
_REASON_RE = re.compile(r"[^\x00-\x1f\x7f]+")           # one line, no controls
# #1199 follow-up: a GitHub Actions secret name (uppercase here; GitHub itself
# is case-insensitive and refuses a GITHUB_ prefix)
SECRET_NAME_RE = re.compile(r"[A-Z_][A-Z0-9_]*")


# --------------------------------------------------------------------------- #
# Declared grants (data). Kept here because cli_account_bootstrap sits at its
# size-ratchet ceiling.

# #1348 (owner 4.12.2026, answer "1"): remoteos-mcp's gateway key in newlevel@dev1,
# SHA256:h02ufst0/ZEJGiLqbpsqz9poUx0ALnHtK+N3nMBujhM; a forced remote writer only.
REMOTEOS_GATEWAY_DEV1_KEY = ("ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIB/akQWI95uekn0/"
                             "CRfQA2I8vu1a/kU9sx6SmUdA3lOf remoteos-gateway-newlevel@dev1")

# #1431 step 1 (5.12.2026): the gateway's own key in remoteos-mcp@dev1,
# SHA256:T3fzE/we8HwDNROos1JyW2mmJFlSHaIW4oS0uy7zlyk, live on every consumer BEFORE
# the gateway leaves newlevel. Account -> the one MCP config its `sync-configs`
# writes there (remoteos-mcp projects.toml, 5.12.); pz-server keeps the old key too.
REMOTEOS_GATEWAY_KEY = ("ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIGqmyWPMI9Ie0qX54VTPz73KoZZ7cNTPwQr7ulIHZHCD "
                        "remoteos-gateway-remoteos-mcp@dev1")
REMOTEOS_GATEWAY_TARGETS = {a: "~/.claude/mcp-configs/%s.mcp.json" % a for a in (
    "companion-updater", "dasio", "dcontroller", "devbridge", "dstack", "dsync", "fohmixer",
    "iemmixer", "intercom", "mikrotik-nlm", "mikrotik-pz", "obs", "restreamer", "shading",
    "songplayer", "wall-bridge", "wall-songs", "tuke", "pz-server", "blinderkitten", "vstack", "tally",
    "autofocus", "dfb", "vswitcher", "mediabox", "resolume", "smixer", "nstack", "nlvpn", "content-creator", "streamer")}   # #1622, #1600, #1495, remoteos-mcp#178; #1496, #1508, #1187, #1548, #1549
REMOTEOS_GATEWAY_TARGETS["fleet-backup"] = "~/.claude/mcp-configs/backup.mcp.json"
# #1431 Part B: newlevel is no declaration; host -> the gateway writer on newlevel
# there, applied by the push root leg cli_newlevel_writer (validated like a declaration).
NEWLEVEL_REMOTE_WRITERS = {host: [{"key": REMOTEOS_GATEWAY_KEY,
                                   "path": "~/.claude/mcp-configs/%s.mcp.json" % n} for n in names]
                           for host, names in (
    ("dev1", ("pz_forecast", "voiceagent", "davinci-resolve")),
    ("dev2", ("codex-bridge", "presenter", "tuke")))}


def add_remoteos_gateway_writers(declared):
    """Append the gateway writer to each target's ``remote_writers`` in
    ``declared`` (SERVICE_ACCOUNTS, once at load). A target that is not
    declared is a KeyError: a renamed account must fail loud, not lose its writer."""
    for account, path in REMOTEOS_GATEWAY_TARGETS.items():
        spec = declared[account]
        spec["remote_writers"] = spec.get("remote_writers", []) + [
            {"key": REMOTEOS_GATEWAY_KEY, "path": path}]


def add_derived_webterm_sessions(declared):
    """#1457 (owner 8.12.2026): a human whose dashboard is DERIVED from another's
    (``cli_webterm_profiles.DASHBOARD_DERIVED_FROM``, marek <- zbynek) gets the
    base human's session in ``declared`` (SERVICE_ACCOUNTS, once at load) for
    every account the base human has a TAB to, so a new project tab for the
    owner gets Marek's forced-command line too. An account the base dashboard
    does not show (a declared session without a tab) gets no key: the grant
    follows the tab (review round 1). An explicit entry is kept."""
    import cli_webterm_profiles as profiles
    for human, base in profiles.DASHBOARD_DERIVED_FROM.items():
        tabbed = {e.get("user") for e in getattr(profiles, base + "_inventory")()}
        for account, spec in declared.items():
            sessions = spec.get("webterm_sessions") or {}
            if account in tabbed and base in sessions and human not in sessions:
                sessions[human] = copy.deepcopy(sessions[base])

# Owner 10.11.2026 (#1281 comment): dstack #155 moves dev1's Dante from the USB
# NIC (dante-net) to VLAN 70 on enp38s0 (dante-vlan). Exact nmcli lines only.
DSTACK_NMCLI_SUDO = {
    "sudo": True,
    "sudo_reason": "dstack #155 on dev1: switch Dante between dante-net and "
                   "the VLAN 70 connection dante-vlan, and roll back; "
                   "#1308/#1317: load/list/delete the dstack_dante_leg nft table, "
                   "restart avahi",
    "sudo_commands": ["/usr/bin/nmcli con " + c for c in (
        "mod dante-net connection.autoconnect no",
        "mod dante-net connection.autoconnect yes",
        "down dante-net",
        "up dante-net",
        "add type vlan con-name dante-vlan ifname enp38s0.70 dev enp38s0 id 70"
        " ipv4.method manual ipv4.addresses 10.77.7.112/24 ipv4.never-default yes"
        " ipv4.ignore-auto-dns yes ipv4.route-table 70"
        " ipv4.routing-rules priority 100 from 10.77.7.112 table 70"
        " ipv6.method disabled connection.autoconnect yes",
        "up dante-vlan",
        "down dante-vlan",
        "delete dante-vlan",
    )] + [
        # #1308 (owner 12.11.2026, option 1): the Dante-leg filter and avahi;
        # #1317: dstack's generic filter (dstack #264), `=` escaped for sudoers.
        # The ruleset file is root-owned (airuleset installs it by hand after
        # reviewing dstack's text; the bootstrap refuses until it exists
        # root-owned, render_sudo_file_checks), so `nft -f` never reads a file
        # dstack can write: an `include` there would read other accounts' files.
        "/usr/sbin/nft -D dante_leg\\=enp38s0.70 -f /etc/dstack/dante-leg.nft",
        "/usr/sbin/nft list table inet dstack_dante_leg",
        "/usr/sbin/nft delete table inet dstack_dante_leg",
        "/usr/bin/systemctl restart avahi-daemon",
    ],
}

# Owner 15.11.2026 (#1325 ROZHODNUTÉ): devbridge's Windows CI VM on dev1 runs
# ON DEMAND; devbridge starts it, shuts it down and reads its state. No libvirt
# group (#1281: root-equivalent). Root's virsh defaults to qemu:///system.
DEVBRIDGE_VIRSH_SUDO = {
    "sudo": True,
    "sudo_reason": "#1325 on dev1: start, shut down and read the state of the "
                   "on-demand Windows CI VM devbridge-win",
    "sudo_commands": ["/usr/bin/virsh %s devbridge-win" % verb
                      for verb in ("start", "shutdown", "domstate")],
}


# --------------------------------------------------------------------------- #
# sudo
# --------------------------------------------------------------------------- #
# #1394 (owner 25.11.2026): bazos handles the USB disks the owner sells. One
# root-owned script (source scripts/root/bazos-usbdisk) picks the disk by
# serial, usb transport only, never the disk holding /; ARGS = it gets argv.
BAZOS_USB_SUDO = {
    "sudo": "commands",
    "sudo_reason": "USB disks the owner sells: list, SMART, read-only mount, "
                   "wipe, by serial, never the system disk (#1394)",
    "sudo_commands": ["/usr/local/sbin/bazos-usbdisk ARGS"],
    "system_packages": ["smartmontools"],
}

# #1550: fleet-backup's Windows CI jobs run in a throwaway copy of devbridge's
# machine; one root-owned tool (source scripts/root/fleet-backup-winci), three words.
FLEET_BACKUP_WINCI_SUDO = {
    "sudo": "commands",
    "sudo_reason": "a clean Windows for its CI jobs: start, stop, status (#1550)",
    "sudo_commands": ["/usr/local/sbin/fleet-backup-winci ARGS"],
}

# #1401 (design 27.11.2026): mikrotik-nlm's dev1 root needs (tcpdump, its
# NetworkManager profiles, an address on enp39s0, netinstall) go through one
# root-owned tool (source scripts/root/mikrotik-nlm-net), never raw sudo
# tcpdump (-z runs a command as root) or nmcli (its full surface is root).
MIKROTIK_NLM_NET_SUDO = {
    "sudo": "commands",
    "sudo_reason": "MikroTik network work on dev1: bounded tcpdump, allow-listed "
                   "NetworkManager profiles, enp39s0 address, netinstall (#1401)",
    "sudo_commands": ["/usr/local/sbin/mikrotik-nlm-net ARGS"],
    "system_packages": ["tcpdump"],
}


def _validate_sudo_commands(account, reason, cmds):
    """#1186 ``sudo: "commands"``: a one-line reason plus a non-empty list of
    distinct exact ``/usr/local/sbin/<account>-<name>`` script paths."""
    errs = []
    if (not isinstance(reason, str) or not reason.strip()
            or not _REASON_RE.fullmatch(reason)):
        errs.append('sudo: "commands" needs a one-line sudo_reason (no '
                    'control characters — it is a sudoers comment line)')
    if not isinstance(cmds, (list, tuple)) or not cmds:
        return errs + ['sudo: "commands" needs a non-empty sudo_commands list '
                       'of exact script paths']
    for c in cmds:
        problem = (hardening.sudo_script_problem(account, c)
                   if isinstance(c, str) else "not a string")
        if problem:
            errs.append("sudo_commands entry %r is not an exact project script "
                        "path: %s" % (c, problem))
    # #1394: `<p>` and `<p> ARGS` are the same script (review): one form only.
    paths = [hardening.sudo_script_path(c) if isinstance(c, str) else repr(c)
             for c in cmds]
    if len(set(paths)) != len(paths):
        errs.append("sudo_commands has a duplicate path")
    return errs


def _foreign_script_paths(account, cmds, declared):
    """#1186: a ``/usr/local/sbin/<acct>-<name>`` script belongs to the LONGEST
    declared account name it matches — ``camera`` never grants
    ``camera-box``'s ``/usr/local/sbin/camera-box-*`` script."""
    errs = []
    for path in cmds if isinstance(cmds, (list, tuple)) else ():
        owners = [a for a in declared if isinstance(path, str) and path.startswith(
            "%s/%s-" % (hardening.SUDO_SCRIPT_DIR, a))]
        owner = max(owners, key=len, default=account)
        if owner != account:
            errs.append("sudo_commands entry %r belongs to the declared account "
                        "%r, not %r" % (path, owner, account))
    return errs


def validate_sudo(spec, account, declared=()):
    """Every problem with the declaration's sudo policy ([] = valid).
    ``declared`` are all declared account names (a script path belongs to the
    longest one it matches)."""
    errs = []
    sudo = spec.get("sudo")
    reason = spec.get("sudo_reason")
    cmds = spec.get("sudo_commands")
    if isinstance(sudo, str) and sudo == "commands":
        return (_validate_sudo_commands(account, reason, cmds)
                + _foreign_script_paths(account, cmds, declared))
    if not isinstance(sudo, bool):
        return ['sudo must be True, False or "commands", got %r' % (sudo,)]
    if not sudo:
        if reason is not None or cmds is not None:
            errs.append("sudo_reason/sudo_commands declared on a sudo: False "
                        "account — a grant never hides behind sudo: False")
        return errs
    if not isinstance(reason, str) or not ONE_LINE_RE.fullmatch(reason.strip() or ""):
        errs.append("sudo: True needs a one-line sudo_reason")
    if not isinstance(cmds, (list, tuple)) or not cmds:
        errs.append("sudo: True needs a non-empty scoped sudo_commands list")
    else:
        for c in cmds:
            problem = (hardening.sudo_command_problem(c) if isinstance(c, str)
                       else "not a string")
            if problem:
                errs.append("sudo_commands entry %r is not a scoped command "
                            "(never ALL / a wildcard / a list): %s" % (c, problem))
    return errs


# #1282: the device nodes an account may declare; never a disk or memory node.
# #1296 (owner 10.11.2026): kvm too, so a project runs its own VM (tuke: the OS lab VM).
# vstack #131: the render node of dev1's graphics card (Vulkan, NVENC), no display access.
GRANTABLE_DEVICES = ("cpu_dma_latency", "kvm", "renderD128")
_DEVICE_FOLDERS = {"renderD128": "dri/"}


def device_node(name):
    """The path of a grantable device below ``/dev``."""
    return _DEVICE_FOLDERS.get(name, "") + name


_CONNECTION_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")


def validate_host_grants(spec):
    """#1282: ``devices`` are allow-listed names, ``nic_noqueue`` one NetworkManager
    connection name. Both reach a root script, so neither takes free text."""
    errs = []
    devices = spec.get("devices", [])
    if not isinstance(devices, list) or any(d not in GRANTABLE_DEVICES for d in devices):
        errs.append("devices must list names from %r, got %r" % (GRANTABLE_DEVICES, devices))
    conn = spec.get("nic_noqueue")
    if conn is not None and not (isinstance(conn, str) and _CONNECTION_RE.match(conn)):
        errs.append("nic_noqueue must be a connection name, got %r" % (conn,))
    return errs


def validate_rtprio(spec):
    """#1281: an optional real-time priority ceiling, 1..49. Threaded IRQs and
    the fleet's timing daemons run SCHED_FIFO 50 on dev1, and FIFO does not
    preempt at equal priority, so a project thread stays strictly below them."""
    if "rtprio" not in spec:
        return []
    value = spec["rtprio"]
    if type(value) is not int or not 1 <= value <= 49:
        return ["rtprio must be an integer from 1 to 49, got %r" % (value,)]
    return []


MEMORY_MAX_PCT_DEFAULT = 40    # #1416: share of the host's RAM one project account may hold
MEMORY_HIGH_GAP_PCT = 5        # the retired #1416 band (High = Max - 5); #1447 sets High=infinity, the sweep still reads old drop-ins


def validate_memory(spec):
    """#1416: an optional ``memory_max_pct`` (integer 10..90) overrides the default
    cap of the account's systemd user slice."""
    if "memory_max_pct" not in spec:
        return []
    value = spec["memory_max_pct"]
    if type(value) is not int or not 10 <= value <= 90:
        return ["memory_max_pct must be an integer from 10 to 90, got %r" % (value,)]
    return []


def validate_userns(spec):
    """#1337: ``userns`` grants this ONE account unprivileged user namespaces
    (an AppArmor profile on a group-gated ``unshare`` copy). Only a bool."""
    if "userns" in spec and not isinstance(spec["userns"], bool):
        return ["userns must be True or False, got %r" % (spec["userns"],)]
    return []


def validate_build_budget(spec):
    """#1318: ``target_cap_gb`` caps each Cargo ``target/`` of the account (the
    disk guard removes stale units past it, default 40); ``cargo_full_debug`` keeps
    Cargo's full debug info instead of the box-wide ``line-tables-only``."""
    errs = []
    cap = spec.get("target_cap_gb")
    if "target_cap_gb" in spec and not (type(cap) is int and 5 <= cap <= 1000):
        errs.append("target_cap_gb must be an integer from 5 to 1000 (GiB), got %r" % (cap,))
    if "cargo_full_debug" in spec and not isinstance(spec["cargo_full_debug"], bool):
        errs.append("cargo_full_debug must be True or False")
    return errs


def sudo_label(sudo):
    """``no`` / ``yes`` (scoped binaries) / ``commands`` (#1186 scripts)."""
    return sudo if sudo == "commands" else ("yes" if sudo else "no")


def validate_github_app(spec, account=None, declared=()):
    """#1190: ``github_app`` is a bool, and True needs the ``repo`` its
    controller-minted token is scoped to. #1199: ``repo_secrets`` too
    (``declared`` = every declaration, for the one-repo-one-account check)."""
    if "github_app" in spec and not isinstance(spec["github_app"], bool):
        return ["github_app must be True or False"]
    if spec.get("github_app") and "repo" not in spec and spec.get("repo_less") is not True:
        return ["github_app: True needs the repo the token is scoped to"]
    if "code_only" in spec and not isinstance(spec["code_only"], bool):
        return ["code_only must be True or False (#1220, gates.codeonly)"]
    return (validate_repo_secrets(spec, account, declared) + validate_extra_repos(spec, account, declared)
            + validate_release_reads(spec) + validate_starts_runs(spec) + validate_former_repos(spec, account, declared))


def validate_extra_repos(spec, account=None, declared=()):
    """#1270: repos the account's ONE token also covers. Same owner as ``repo``;
    never airuleset (its issues-only token is the design), never the account's
    own repo, never another account's: that would open its secret-sync queue."""
    extras = spec.get("extra_repos", [])
    if not isinstance(extras, list):
        return ["extra_repos must be a list of owner/name"]
    repo = str(spec.get("repo") or "").lower()
    taken = {str(raw.get("repo", "")).lower(): other for other, raw in dict(declared).items()
             if other != account and isinstance(raw, dict)}
    errs, seen = [], set()
    for extra in extras:
        low = str(extra).lower()
        if not (isinstance(extra, str) and re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", extra)):
            errs.append("extra_repos: %r is not owner/name" % (extra,))
        elif low.split("/")[0] != repo.split("/")[0]:
            errs.append("extra_repos: %s has another owner than %s" % (extra, spec.get("repo")))
        elif low == "zbynekdrlik/airuleset" or low == repo or low in seen:
            errs.append("extra_repos: %s is airuleset, the account's own repo or a duplicate" % extra)
        elif low in taken:
            errs.append("extra_repos: %s is the repo of %r" % (extra, taken[low]))
        seen.add(low)
    return errs


def validate_release_reads(spec):
    """#1546: private repos whose releases the account downloads (its token there
    reads contents and files issues). Same owner as ``repo``; never airuleset, its
    own repo or one it already writes (``extra_repos``). Lower case: gh-app-shim looks
    for the token under the lower-case name."""
    return _other_repos(spec, "release_reads")


def validate_former_repos(spec, account=None, declared=()):
    """#1187: names the repo had before a rename; its token answers to them too. Never a
    name that anything we know of uses now: that repo's own token would be hidden."""
    errs = _other_repos(spec, "former_repos")
    if errs or not spec.get("former_repos"):
        return errs
    from cli_onboard import default_registry_path, load_registry
    from cli_project_gh_token_servers import SERVERS
    used = {str(row.get("github_repo") or "zbynekdrlik/%s" % row["name"]).lower() for row in load_registry(default_registry_path())}
    for raw in [r for r in dict(declared).values() if isinstance(r, dict)] + list(SERVERS.values()):
        used |= {str(r).lower() for r in [raw.get("repo"), *(raw.get("extra_repos") or []), *(raw.get("release_reads") or [])]}
    for other, raw in dict(declared).items():
        used |= set(raw.get("former_repos") or []) if other != account and isinstance(raw, dict) else set()
    return ["former_repos: %s is in use" % r for r in spec["former_repos"] if r in used]


def validate_starts_runs(spec):
    """#1608: the repos in which this repo's CI may start a workflow
    (``cli_project_start_token``), under the same conditions, each with a secret name of its own."""
    errs = _other_repos(spec, "starts_runs_in")
    if not errs:
        from cli_project_start_token import secret_name
        names = [secret_name(r) for r in spec.get("starts_runs_in", [])]
        errs = ["starts_runs_in: two repos share the secret %s" % n for n in sorted({n for n in names if names.count(n) > 1})]
    return errs


def _other_repos(spec, key):
    reads = spec.get(key, [])
    if not isinstance(reads, list):
        return ["%s must be a list of owner/name" % key]
    if reads and spec.get("github_app") is not True:
        return ["%s needs github_app: True (the App that mints the token)" % key]
    repo = str(spec.get("repo") or "").lower()
    own = {"zbynekdrlik/airuleset", repo} | {str(r).lower() for r in spec.get("extra_repos") or []}
    errs, seen = [], set()
    for r in reads:
        low = str(r).lower()
        if not (isinstance(r, str) and re.fullmatch(r"[a-z0-9_.-]+/[a-z0-9_.-]+", r)):
            errs.append("%s: %r is not owner/name in lower case" % (key, r))
        elif low.split("/")[0] != repo.split("/")[0]:
            errs.append("%s: %s has another owner than %s" % (key, r, spec.get("repo")))
        elif low in own or low in seen:
            errs.append("%s: %s is airuleset, a repo the account writes or a duplicate" % (key, r))
        seen.add(low)
    return errs


def is_secret_name(name):
    """True iff ``name`` is a settable GitHub Actions secret name."""
    return (isinstance(name, str) and bool(SECRET_NAME_RE.fullmatch(name))
            and not name.startswith("GITHUB_"))


def validate_repo_secrets(spec, account=None, declared=()):
    """#1199 follow-up: ``repo_secrets`` is the allow-list of CI secret names
    the controller may set on the account's declared repo from a
    ``secret-sync:<NAME>`` request (``cli_project_ci_sync``). It needs
    ``github_app: True`` (the account's repo is the request queue), and that
    repo must belong to this account alone: two accounts on one repo would
    both work its queue, each reading the file from its own home."""
    if "repo_secrets" not in spec:
        return []
    names = spec["repo_secrets"]
    if not isinstance(names, (list, tuple)):
        return ["repo_secrets must be a list of secret names"]
    errs = []
    if spec.get("github_app") is not True:
        errs.append("repo_secrets needs github_app: True (the declared repo is "
                    "where the secret-sync requests are filed)")
    errs += ["repo_secrets entry %r is not a GitHub secret name "
             "([A-Z_][A-Z0-9_]*, never GITHUB_*)" % (n,)
             for n in names if not is_secret_name(n)]
    named = [n for n in names if isinstance(n, str)]
    if len(set(named)) != len(named):
        errs.append("repo_secrets has a duplicate name")
    repo = str(spec.get("repo") or "").lower()
    errs += [] if not repo else ["repo %s is also declared by %r; a secret-sync request queue needs "
             "exactly one account" % (spec.get("repo"), other)
             for other, raw in sorted(dict(declared).items())
             if other != account and isinstance(raw, dict)
             and str(raw.get("repo", "")).lower() == repo]
    return errs


# #1394: the Claude Code BUILT-IN plugins a declaration may switch off for its
# account. CC 2.1.330 reads a built-in with `enabledFromTrustedSettingsOnly`
# only from user / flag / policy settings, never from a project's settings, so
# the account's ~/.claude/settings.json is the smallest scope there is.
SWITCHABLE_BUILTIN_PLUGINS = frozenset({"cc-plugin-privacy"})


def validate_builtin_plugins_off(spec):
    """``builtin_plugins_off`` is a list of distinct names from
    ``SWITCHABLE_BUILTIN_PLUGINS`` (fail-closed: an unknown name is an error)."""
    names = spec.get("builtin_plugins_off", [])
    if not isinstance(names, list):
        return ["builtin_plugins_off must be a list of built-in plugin names"]
    errs = ["builtin_plugins_off: %r is not a switchable built-in plugin (known: %s)"
            % (n, ", ".join(sorted(SWITCHABLE_BUILTIN_PLUGINS)))
            for n in names if not isinstance(n, str) or n not in SWITCHABLE_BUILTIN_PLUGINS]
    if len(set(map(str, names))) != len(names):
        errs.append("builtin_plugins_off lists a plugin twice")
    return errs


# #1394 round 2: an account whose data never goes to GitHub declares it, never
# by leaving `repo` out (claudy has a real repo and declares neither key). It
# keeps its airuleset issues token (#1199): `cli_project_gh_token_repoless`.
_REPO_KEYS = ("repo", "former_repos", "extra_repos", "release_reads", "starts_runs_in", "repo_secrets", "code_only", "statuses_write", "handover")


def validate_repo_less(spec):
    """``repo_less`` is ``True`` or absent; True excludes every repo key and
    needs ``github_app: True`` (the issues-only tokens)."""
    if "repo_less" not in spec:
        return []
    if spec["repo_less"] is not True:
        return ["repo_less must be True when declared (leave it out otherwise)"]
    errs = ["repo_less: True excludes %s" % k for k in _REPO_KEYS if k in spec]
    if spec.get("github_app") is not True:
        errs.append("repo_less: True needs github_app: True (its airuleset issues "
                    "token, #1199)")
    return errs


def validate_toolchain(spec):
    """#1432 (decided by main): ``toolchain: False`` skips root bootstrap step 12
    (the shared rust / Playwright / ruff under /opt). A bool; absent = installed.
    An opted-out account cannot also declare ``tools`` (they ride step 12)."""
    if "toolchain" not in spec:
        return []
    if not isinstance(spec["toolchain"], bool):
        return ["toolchain must be True or False (#1432)"]
    if spec["toolchain"] is False and spec.get("tools"):
        return ["toolchain: False cannot declare tools (they install in the skipped step 12)"]
    return []


_ED25519_RE = re.compile(r"ssh-ed25519 (AAAAC3NzaC1lZDI1NTE5[A-Za-z0-9+/]{48})( [A-Za-z0-9@._:+-]+)*")


def validate_remote_writers(spec):
    """#1348: ``remote_writers`` = ``[{"key": "<ssh-ed25519 line>", "path":
    "~/.claude/mcp-configs/<name>.mcp.json"}]``. Each key reads/writes only its
    path through the forced command (cli_account_remote_writer). The key must
    be a plain ed25519 key (no options, a safe comment) that no other line of
    the account carries: sshd uses the FIRST matching line, so an unrestricted
    copy would shadow the forced command (or the reverse)."""
    if "remote_writers" not in spec:
        return []
    import cli_account_remote_writer as rw
    from cli_owner_keys import OWNER_PUBKEYS
    from cli_webterm_only import FLEET_PUSH_PUBKEYS, WEBTERM_CONTROLLER_LANE_PUBKEYS
    writers = spec["remote_writers"]
    if not isinstance(writers, list) or not writers:
        return ["remote_writers must be a non-empty list (leave it out otherwise)"]
    taken = {k.split()[1] for k in list(FLEET_PUSH_PUBKEYS) + list(OWNER_PUBKEYS)
             + list(WEBTERM_CONTROLLER_LANE_PUBKEYS.values()) if len(k.split()) > 1}
    errs, seen = [], {}
    for w in writers:
        if not isinstance(w, dict) or set(w) != {"key", "path"}:
            errs.append("remote_writers entry %r must have exactly key and path" % (w,))
            continue
        m = _ED25519_RE.fullmatch(str(w["key"]))
        if not m:
            errs.append("remote_writers key %r is not a plain ssh-ed25519 public key" % (w["key"],))
        elif m.group(1) in taken or seen.get(m.group(1), w["key"]) != w["key"] \
                or (m.group(1), str(w["path"])) in seen:
            errs.append("remote_writers key ...%s is already on the account (sshd "
                        "uses the first matching line)" % m.group(1)[-12:])
        else:   # #1431: one key may write several paths (one line, key_lines dedupes)
            seen[m.group(1)] = w["key"]
            seen[(m.group(1), str(w["path"]))] = True
        if not rw.PATH_RE.fullmatch(str(w["path"])):
            errs.append("remote_writers path %r is not ~/.claude/mcp-configs/<name>.mcp.json"
                        % (w["path"],))
    return errs


def validate_role(spec):
    """#1432: ``role`` = ``roles/<name>.md`` in this repo, and the file exists
    (cli_office_profile renders the office profile and the role from it)."""
    role = spec.get("role")
    if role is None:
        return []
    import os
    if (not isinstance(role, str) or not re.fullmatch(r"roles/[a-z0-9][a-z0-9-]*\.md", role)
            or not os.path.isfile(os.path.join(os.path.dirname(os.path.abspath(__file__)), role))):
        return ["role %r must be an existing roles/<name>.md file in airuleset" % (role,)]
    if spec.get("repo_less") is not True or spec.get("sudo"):
        return ["role is for a repo-less work account without sudo (repo_less: True, sudo: False)"]
    return []

