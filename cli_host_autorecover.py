"""Per-host boot/recovery settings for the #841 disk-guard ROOT apply (#1391).

`cli_disk_guard_root.build_apply_script` embeds the step
and the read-back on every ``DISK_GUARD_ROOT_HOSTS`` box that has a profile in
``HOST_PROFILES`` (today dev1 only); every other host's apply is unchanged.

dev1 froze on 21.11.2026: its Corsair MP510 NVMe dropped off the PCIe bus in
a power-saving state (``nvme nvme0: controller is down``) and the box sat dead
until a power-cycle. The fix and the self-recovery were placed by hand; this
leaf makes them managed, so a reinstall cannot lose them:

  * ``/etc/default/grub.d/90-airuleset-cmdline.cfg`` adds the kernel cmdline
    tokens (APST + PCIe ASPM / port PM off). ``grub-mkconfig`` sources it
    after ``/etc/default/grub`` and it appends a token only when the line
    does not carry it yet, so the 21.11. hand edit in ``/etc/default/grub``
    (never touched here) and the drop-in give the same cmdline.
    ``update-grub`` runs only when the drop-in changed or the default entry
    in ``grub.cfg`` lacks a token. The leg NEVER reboots: a token missing
    from ``/proc/cmdline`` is printed as taking effect at the next boot.
  * ``/etc/sysctl.d/90-airuleset-autorecover.conf`` reboots 10 s after a
    panic and panics on a 5-min hung task or a hard lockup. ``sysctl -p``
    runs only when the file changed or a runtime value differs.
  * ``airuleset-hw-watchdog.service`` loads the hardware watchdog driver at
    boot. Ubuntu's kernel packages blacklist ``sp5100_tco`` and
    ``systemd-modules-load`` probes with ``KMOD_PROBE_APPLY_BLACKLIST``, so
    the hand-placed modules-load.d file never loaded it after a reboot; an
    explicit ``modprobe <name>`` is not subject to the alias blacklist. That
    no-op file is retired when its bytes are exactly ours.
  * ``/etc/systemd/system.conf.d/90-airuleset-watchdog.conf`` lets PID1 feed
    the watchdog (2 min) and arm it for reboots (10 min). PID1 re-opens the
    device on its next ping when the open failed at startup, so the boot
    path needs no re-exec. The apply re-execs PID1 (``daemon-reexec``) only
    when the file changed, the running values differ, or the driver is
    loaded but its watchdog is not active, so the read-back proves it armed
    now. A driver that cannot load never re-execs PID1 on every push.
  * A boot path that did not arm the watchdog (the unit was already in
    place, the box is up > 3 min, yet the driver is missing or its watchdog
    inactive) is healed AND fails the leg loudly, so it never hides again.

The leg itself never issues a reboot, kexec or poweroff. It does turn on the
reboots the owner asked for: from the moment ``sysctl -p`` runs, a task
stuck in D-state > 300 s panics and reboots the box, and the armed watchdog
reboots a frozen one. The read-back takes the FIRST ``linux`` line of
``grub.cfg`` as the default entry (dev1 has ``GRUB_DEFAULT=0``). The
execution tests run this step + read-back with the real ``_install``; the
full apply composes it next to the other leaves (no shared names).
"""
import re
import shlex

import cli_host_files

SYSCTL_PATH = "/etc/sysctl.d/90-airuleset-autorecover.conf"
WATCHDOG_CONF_PATH = "/etc/systemd/system.conf.d/90-airuleset-watchdog.conf"
GRUB_DROPIN_PATH = "/etc/default/grub.d/90-airuleset-cmdline.cfg"
WATCHDOG_UNIT = "airuleset-hw-watchdog.service"
WATCHDOG_UNIT_PATH = "/etc/systemd/system/" + WATCHDOG_UNIT
# The 21.11. hand-placed file, a no-op at boot (see the module docstring).
LEGACY_MODULES_LOAD_PATH = "/etc/modules-load.d/airuleset-sp5100_tco.conf"
GRUB_CFG_PATH = "/boot/grub/grub.cfg"

SYSCTL_VALUES = (
    ("kernel.panic", "10"),
    ("kernel.hung_task_timeout_secs", "300"),
    ("kernel.hung_task_panic", "1"),
    ("kernel.hardlockup_panic", "1"),
)
RUNTIME_WATCHDOG = "2min"
REBOOT_WATCHDOG = "10min"

# Per-host hardware facts. dev1: Corsair MP510 NVMe + AMD FCH (SP5100 TCO).
# The sysctl panics stay per host too: dev2 (FUSE mounts, nvidia) and the KVM
# boxes have no evidence that a 5-min hung task is never a false positive.
HOST_PROFILES = {
    "dev1": {
        "cmdline": ("nvme_core.default_ps_max_latency_us=0", "pcie_aspm=off",
                    "pcie_port_pm=off"),
        "watchdog_module": "sp5100_tco",
        # struct watchdog_info .identity in drivers/watchdog/sp5100_tco.c
        "watchdog_identity": "SP5100 TCO timer",
        "files": "dev1",                # host-files/dev1 (#1528, #1529)
    },
}
# A watchdog that did not arm at boot is only a finding once the boot has
# had time to load the driver and ping (PID1 pings at half of 2 min).
BOOT_SETTLE_S = 180

_TOKEN_RE = re.compile(r"^[A-Za-z0-9_.=-]+$")
_MODULE_RE = re.compile(r"^[A-Za-z0-9_]+$")
_IDENTITY_RE = re.compile(r"^[A-Za-z0-9 _.-]+$")


def profile_for(host_name):
    """The host's profile, or None (no boot/recovery settings managed)."""
    return HOST_PROFILES.get(host_name)


def _checked(profile):
    """(tokens, module, identity) after refusing anything a shell could
    misread."""
    tokens = tuple(profile["cmdline"])
    module = profile["watchdog_module"]
    if not tokens or not all(_TOKEN_RE.match(t) for t in tokens):
        raise ValueError("unsafe kernel cmdline token in %r" % (tokens,))
    if not _MODULE_RE.match(module):
        raise ValueError("unsafe module name %r" % module)
    identity = profile["watchdog_identity"]
    if not _IDENTITY_RE.match(identity):
        raise ValueError("unsafe watchdog identity %r" % identity)
    return tokens, module, identity


def render_sysctl_conf():
    """The sysctl.d file, byte-identical to the one placed on dev1 21.11."""
    return (
        "# airuleset #1391 (owner 21.11.2026: dev1 must never stay down).\n"
        "# Reboot 10 s after any panic instead of hanging until a power-cycle;\n"
        "# a task stuck in D-state 5 min (the dead-NVMe state of 12:53) panics, "
        "so it reboots too.\n"
        + "".join("%s = %s\n" % kv for kv in SYSCTL_VALUES)
    )


def render_systemd_watchdog_conf():
    """The system.conf.d file, byte-identical to the one placed on dev1."""
    return (
        "# airuleset #1391: AMD SP5100 TCO hardware watchdog fed by systemd; "
        "a frozen box reboots itself.\n"
        "[Manager]\n"
        "RuntimeWatchdogSec=%s\n"
        "RebootWatchdogSec=%s\n" % (RUNTIME_WATCHDOG, REBOOT_WATCHDOG)
    )


def render_grub_dropin(tokens):
    """POSIX sh sourced by grub-mkconfig: append each token once."""
    return (
        "# Managed by airuleset (#1391) — dev1's NVMe drops off PCIe in a\n"
        "# power-saving state, so NVMe APST and PCIe ASPM / port PM stay off.\n"
        "# A token is added only when GRUB_CMDLINE_LINUX_DEFAULT lacks it (the\n"
        "# 21.11.2026 hand edit in /etc/default/grub carries them too).\n"
        "for airuleset_tok in %s; do\n"
        '    case " ${GRUB_CMDLINE_LINUX_DEFAULT-} " in\n'
        '        *" $airuleset_tok "*) ;;\n'
        '        *) GRUB_CMDLINE_LINUX_DEFAULT="${GRUB_CMDLINE_LINUX_DEFAULT:+'
        '$GRUB_CMDLINE_LINUX_DEFAULT }$airuleset_tok" ;;\n'
        "    esac\n"
        "done\n"
        "unset airuleset_tok\n" % " ".join(tokens)
    )


def render_watchdog_unit(module):
    """The boot unit that loads the (blacklisted) watchdog driver by name."""
    return (
        "# Managed by airuleset (#1391) — load the hardware watchdog driver.\n"
        "# Ubuntu blacklists %s and systemd-modules-load honours the\n"
        "# blacklist, so a modules-load.d entry never loads it; modprobe by\n"
        "# name does. PID1 opens /dev/watchdog0 on its next watchdog ping.\n"
        "[Unit]\n"
        "Description=airuleset hardware watchdog driver %s (#1391)\n"
        "DefaultDependencies=no\n"
        "After=systemd-modules-load.service\n"
        "Before=sysinit.target\n"
        "\n"
        "[Service]\n"
        "Type=oneshot\n"
        "RemainAfterExit=yes\n"
        "ExecStart=/usr/sbin/modprobe %s\n"
        "\n"
        "[Install]\n"
        "WantedBy=sysinit.target\n" % (module, module, module)
    )


def _install(path, body, mark):
    """An ``_install`` call (the apply script's atomic writer) that records
    a failed install in ``AUTOREC_FAIL``; ``DGROOT_WROTE`` is reset first so
    the caller reads whether THIS file changed."""
    return ('DGROOT_WROTE=""\n'
            "_install %s 0644 <<'%s' || AUTOREC_FAIL=1\n%s%s\n"
            % (shlex.quote(path), mark, body, mark))


def _run(cmd, ok_msg, what, extra=""):
    """Run ``cmd`` with its output captured; on failure print its last
    lines (plus ``extra``, a shell expansion) and set ``AUTOREC_FAIL``."""
    return (
        "if ar_out=$(%s 2>&1); then\n"
        '    echo "  host-autorecover: %s"\n'
        "else\n"
        '    echo "  ⚠ HOST-AUTORECOVER: %s failed: $(printf \'%%s\' "$ar_out" | '
        "tail -n 3 | tr '\\n' ' ')%s\" >&2; AUTOREC_FAIL=1\n"
        "fi" % (cmd, ok_msg, what, extra))


def _sysctl_drift_loop(var):
    pairs = " ".join("%s=%s" % kv for kv in SYSCTL_VALUES)
    return (
        '%s=""\n'
        "for ar_kv in %s; do\n"
        '    [ "$(sysctl -n "${ar_kv%%%%=*}" 2>/dev/null || true)" = "${ar_kv#*=}" ] '
        '|| %s="${%s:+$%s }${ar_kv%%%%=*}"\n'
        "done" % (var, pairs, var, var, var)
    )


def _grub_missing(var, cfg, tokens):
    """Set ``var`` to the tokens the default (first) linux line of ``cfg``
    lacks; an unreadable grub.cfg lacks them all."""
    return (
        "ar_linux=$(awk '/^[[:space:]]*linux[[:space:]]/{print; exit}' %s "
        "2>/dev/null || true)\n"
        '%s=""\n'
        "for ar_tok in %s; do\n"
        '    case " $ar_linux " in *" $ar_tok "*) ;; '
        '*) %s="${%s:+$%s }$ar_tok" ;; esac\n'
        "done" % (shlex.quote(cfg), var, " ".join(tokens), var, var, var)
    )


def _watchdog_active(var, root, identity):
    """Set ``var`` when the watchdog device whose identity is ``identity``
    (the profiled driver's, never any other watchdog) is ``active``."""
    return (
        '%s=""\n'
        "for ar_d in %s/sys/class/watchdog/watchdog*; do\n"
        '    [ "$(cat "$ar_d/identity" 2>/dev/null)" = %s ] && '
        '[ "$(cat "$ar_d/state" 2>/dev/null)" = active ] && %s=1\n'
        "done" % (var, shlex.quote(root) if root else "", shlex.quote(identity), var)
    )


def _sysctl_part(sysctl_path, mark):
    """The sysctl.d file; ``sysctl -p`` only on a change or a drift."""
    return "\n".join([
        _install(sysctl_path, render_sysctl_conf(), mark),
        _sysctl_drift_loop("ar_drift"),
        'if [ -n "$DGROOT_WROTE" ] || [ -n "$ar_drift" ]; then',
        _run("sysctl -p %s" % shlex.quote(sysctl_path),
             "sysctl applied (kernel.panic=10, hung_task_panic=1, hardlockup_panic=1)",
             "sysctl -p %s" % SYSCTL_PATH),
        "fi",
    ])


def _grub_part(root, tokens, mark):
    """The cmdline drop-in; ``update-grub`` only on a change or a grub.cfg
    that lacks a token (a failed earlier ``update-grub`` heals). Never a
    reboot: a token missing from the running cmdline is announced."""
    return "\n".join([
        _install(root + GRUB_DROPIN_PATH, render_grub_dropin(tokens), mark),
        'ar_grub_wrote="$DGROOT_WROTE"',
        _grub_missing("ar_grub_missing", root + GRUB_CFG_PATH, tokens),
        'if [ -n "$ar_grub_wrote" ] || [ -n "$ar_grub_missing" ]; then',
        _run("update-grub", "update-grub ran (kernel cmdline drop-in)", "update-grub"),
        "fi",
        "ar_proc=$(cat %s 2>/dev/null || true)" % shlex.quote(root + "/proc/cmdline"),
        "for ar_tok in %s; do" % " ".join(tokens),
        '    case " $ar_proc " in *" $ar_tok "*) ;; *) echo "  host-autorecover: '
        'kernel cmdline $ar_tok takes effect at the next boot (this leg never '
        'reboots)" ;; esac',
        "done",
    ])


def _watchdog_part(root, module, identity, mark):
    """The boot unit, the driver load, the legacy retire and PID1's
    watchdog settings, with the boot-path check before any heal."""
    q = shlex.quote
    mod_dir = q(root + "/sys/module/" + module)
    legacy = q(root + LEGACY_MODULES_LOAD_PATH)
    journal = (" $(journalctl -u %s -n 3 -o cat --no-pager 2>/dev/null | "
               "tr '\\n' ' ')" % WATCHDOG_UNIT)
    return "\n".join([
        _install(root + WATCHDOG_UNIT_PATH, render_watchdog_unit(module), mark),
        'ar_unit_wrote="$DGROOT_WROTE"',
        _watchdog_active("ar_wd_active", root, identity),
        # The boot path's own result, read before this run heals anything.
        "ar_up=$(cut -d. -f1 %s 2>/dev/null || true)" % q(root + "/proc/uptime"),
        'case "$ar_up" in ""|*[!0-9]*) ar_up=0 ;; esac',
        'if [ -z "$ar_unit_wrote" ] && [ "$ar_up" -gt %d ] && '
        '{ [ ! -d %s ] || [ -z "$ar_wd_active" ]; }; then' % (BOOT_SETTLE_S, mod_dir),
        '    echo "  ⚠ HOST-AUTORECOVER: the boot path did not arm the %s watchdog '
        '(up ${ar_up} s, %s in place) — healing it now, fix the boot path" >&2; '
        "AUTOREC_FAIL=1" % (module, WATCHDOG_UNIT),
        "fi",
        'if [ -n "$ar_unit_wrote" ]; then',
        _run("systemctl daemon-reload", "systemd reloaded (%s)" % WATCHDOG_UNIT,
             "daemon-reload"),
        "fi",
        "if ! systemctl is-enabled %s >/dev/null 2>&1; then" % WATCHDOG_UNIT,
        _run("systemctl enable %s" % WATCHDOG_UNIT, "enabled %s" % WATCHDOG_UNIT,
             "enable %s" % WATCHDOG_UNIT),
        "fi",
        "if [ ! -d %s ]; then" % mod_dir,
        _run("{ systemctl restart %s && [ -d %s ]; }" % (WATCHDOG_UNIT, mod_dir),
             "loaded watchdog driver %s" % module,
             "loading watchdog driver %s" % module, journal),
        "fi",
        "if [ -f %s ] && printf '%%s\\n' %s | cmp -s - %s; then"
        % (legacy, module, legacy),
        '    rm -f %s && echo "  host-autorecover: retired %s (a no-op: '
        'systemd-modules-load honours the blacklist)"' % (legacy, LEGACY_MODULES_LOAD_PATH),
        "fi",
        _install(root + WATCHDOG_CONF_PATH, render_systemd_watchdog_conf(), mark),
        _watchdog_active("ar_wd_active", root, identity),
        "ar_rt=$(systemctl show -p RuntimeWatchdogUSec --value 2>/dev/null || true)",
        "ar_rb=$(systemctl show -p RebootWatchdogUSec --value 2>/dev/null || true)",
        # Re-exec only on a change, a drift, or a LOADED driver whose watchdog
        # PID1 has not opened yet; a driver that cannot load never re-execs.
        'if [ -n "$DGROOT_WROTE" ] || [ "$ar_rt" != %s ] || [ "$ar_rb" != %s ] '
        '|| { [ -d %s ] && [ -z "$ar_wd_active" ]; }; then'
        % (RUNTIME_WATCHDOG, REBOOT_WATCHDOG, mod_dir),
        _run("systemctl daemon-reexec", "systemd re-executed (hardware watchdog "
             "Runtime %s / Reboot %s)" % (RUNTIME_WATCHDOG, REBOOT_WATCHDOG),
             "systemctl daemon-reexec"),
        "fi",
    ])


def build_step(profile, heredoc_mark, root=""):
    """The apply-script step for one profiled host. ``root`` prefixes every
    path the step reads or writes (the execution tests' fake root). Sets
    ``AUTOREC_FAIL`` on any failure; never issues a reboot."""
    tokens, module, identity = _checked(profile)
    return "\n".join([
        'AUTOREC_FAIL=""',
        _sysctl_part(root + SYSCTL_PATH, heredoc_mark),
        _grub_part(root, tokens, heredoc_mark),
        _watchdog_part(root, module, identity, heredoc_mark),
        cli_host_files.build_step(profile["files"], heredoc_mark, root) if profile.get("files") else "",
    ])


def build_readback(profile, root=""):
    """Read-back into the apply's ``fail``: runtime sysctl, the tokens in
    grub.cfg, the driver loaded + ITS watchdog active, PID1's watchdog
    values, the unit enabled, and every failure the step recorded."""
    tokens, module, identity = _checked(profile)
    q = shlex.quote
    v = "  ⚠ HOST-AUTORECOVER VERIFY FAIL:"
    return "\n".join([
        'ar_bad=""',
        'if [ -n "$AUTOREC_FAIL" ]; then ar_bad=1; fi',
        _sysctl_drift_loop("ar_drift"),
        'if [ -n "$ar_drift" ]; then echo "%s runtime sysctl differs from %s: '
        '$ar_drift" >&2; ar_bad=1; fi' % (v, SYSCTL_PATH),
        _grub_missing("ar_grub_missing", root + GRUB_CFG_PATH, tokens),
        'if [ -n "$ar_grub_missing" ]; then echo "%s %s default entry lacks: '
        '$ar_grub_missing" >&2; ar_bad=1; fi' % (v, GRUB_CFG_PATH),
        'if [ ! -d %s ]; then echo "%s watchdog driver %s not loaded" >&2; '
        "ar_bad=1; fi" % (q(root + "/sys/module/" + module), v, module),
        _watchdog_active("ar_wd_active", root, identity),
        'if [ -z "$ar_wd_active" ]; then echo "%s the %s watchdog (%s) is not '
        'active" >&2; ar_bad=1; fi' % (v, module, identity),
        "ar_rt=$(systemctl show -p RuntimeWatchdogUSec --value 2>/dev/null || true)",
        "ar_rb=$(systemctl show -p RebootWatchdogUSec --value 2>/dev/null || true)",
        'if [ "$ar_rt" != %s ] || [ "$ar_rb" != %s ]; then echo "%s systemd '
        'watchdog Runtime [$ar_rt] Reboot [$ar_rb], expected %s / %s" >&2; '
        "ar_bad=1; fi" % (RUNTIME_WATCHDOG, REBOOT_WATCHDOG, v, RUNTIME_WATCHDOG,
                          REBOOT_WATCHDOG),
        "if ! systemctl is-enabled %s >/dev/null 2>&1; then echo \"%s %s not "
        'enabled" >&2; ar_bad=1; fi' % (WATCHDOG_UNIT, v, WATCHDOG_UNIT),
        'if [ -n "$ar_bad" ]; then fail=1; else echo "  host-autorecover: verified '
        "(kernel.panic=10 hung_task_panic=1 hardlockup_panic=1; grub.cfg carries %s; "
        '%s active, systemd watchdog %s / %s)"; fi'
        % (" ".join(tokens), module, RUNTIME_WATCHDOG, REBOOT_WATCHDOG),
        cli_host_files.build_readback(profile["files"]) if profile.get("files") else "",
    ])
