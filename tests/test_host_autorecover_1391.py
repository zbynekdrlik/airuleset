"""#1391 — dev1's boot/recovery settings live in the managed #841 root apply.

dev1 froze twice on 21.11.2026 (the Corsair MP510 NVMe dropped off PCIe).
The fix and the self-recovery were placed by hand: the GRUB cmdline in
``/etc/default/grub``, a sysctl.d file (panic / hung-task panic), a
modules-load.d file for the AMD ``sp5100_tco`` hardware watchdog and a
system.conf.d file that lets systemd feed it. A reinstall loses all of them.
Worse, the modules-load.d file never worked across a boot: Ubuntu blacklists
``sp5100_tco`` and ``systemd-modules-load`` honours the blacklist, so after
the next boot the watchdog was unarmed.

``cli_host_autorecover`` is a per-host leaf embedded by
``cli_disk_guard_root.build_apply_script``. These tests run the rendered bash
under a fake root with stateful PATH stubs (``sysctl``, ``systemctl``,
``update-grub``), so every change gate, the GRUB dedup and the read-back are
proven by execution, not by string checks.
"""
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

import cli_disk_guard_root as g
import cli_host_autorecover as ha

# The live bytes on dev1, read 9.12.2026 (`cat -A`, read-only).
LIVE_SYSCTL = (
    "# airuleset #1391 (owner 21.11.2026: dev1 must never stay down).\n"
    "# Reboot 10 s after any panic instead of hanging until a power-cycle;\n"
    "# a task stuck in D-state 5 min (the dead-NVMe state of 12:53) panics, "
    "so it reboots too.\n"
    "kernel.panic = 10\n"
    "kernel.hung_task_timeout_secs = 300\n"
    "kernel.hung_task_panic = 1\n"
    "kernel.hardlockup_panic = 1\n"
)
LIVE_WATCHDOG = (
    "# airuleset #1391: AMD SP5100 TCO hardware watchdog fed by systemd; "
    "a frozen box reboots itself.\n"
    "[Manager]\n"
    "RuntimeWatchdogSec=2min\n"
    "RebootWatchdogSec=10min\n"
)
TOKENS = ("nvme_core.default_ps_max_latency_us=0", "pcie_aspm=off", "pcie_port_pm=off")
LIVE_DEFAULT = "quiet splash " + " ".join(TOKENS)
GRUB_TEMPLATE = (
    "GRUB_DEFAULT=0\n"
    "GRUB_TIMEOUT_STYLE=hidden\n"
    "GRUB_TIMEOUT=0\n"
    "GRUB_DISTRIBUTOR=`( . /etc/os-release; echo ${NAME:-Ubuntu} ) "
    "2>/dev/null || echo Ubuntu`\n"
    'GRUB_CMDLINE_LINUX_DEFAULT="%s"\n'
    'GRUB_CMDLINE_LINUX=""\n'
)
SYSCTL_LIVE_VALUES = {"kernel.panic": "10", "kernel.hung_task_timeout_secs": "300",
                      "kernel.hung_task_panic": "1", "kernel.hardlockup_panic": "1"}
SYSCTL_STOCK_VALUES = {"kernel.panic": "0", "kernel.hung_task_timeout_secs": "120",
                       "kernel.hung_task_panic": "0", "kernel.hardlockup_panic": "0"}

# grub-mkconfig sources /etc/default/grub, then /etc/default/grub.d/*.cfg
# (Ubuntu 24.04 grub-mkconfig line 164), with /bin/sh = dash.
UPDATE_GRUB = r'''echo "update-grub" >> "$LOG"
if [ -n "${UG_FAIL:-}" ]; then echo "grub-mkconfig: syntax error" >&2; exit 1; fi
[ -n "${UG_NOOP:-}" ] && exit 0
d=$(dash -c '. "$1/etc/default/grub"; for x in "$1"/etc/default/grub.d/*.cfg; do
  if [ -e "$x" ]; then . "$x"; fi; done; printf "%s" "$GRUB_CMDLINE_LINUX_DEFAULT"' sh "$ROOT") || exit 1
mkdir -p "$ROOT/boot/grub"
printf 'menuentry "Ubuntu" {\n\tlinux\t/boot/vmlinuz root=UUID=x ro %s $vt_handoff\n}\n' "$d" \
  > "$ROOT/boot/grub/grub.cfg"
'''
SYSCTL = r'''echo "sysctl $*" >> "$LOG"
case "$1" in
  -n) cat "$STATE/sysctl/$2" 2>/dev/null || exit 255 ;;
  -p) [ -n "${SYSCTL_FAIL:-}" ] && exit 1
      while IFS= read -r line; do
        case "$line" in \#*|"") continue ;; esac
        k=$(echo ${line%%=*}); v=$(echo ${line#*=})
        printf '%s\n' "$v" > "$STATE/sysctl/$k"
      done < "$2" ;;
esac
exit 0
'''
# PID1 model: `show` reads its state, `daemon-reexec` re-reads system.conf.d
# and arms an available watchdog; the unit's restart is the modprobe.
SYSTEMCTL = r'''echo "systemctl $*" >> "$LOG"
case "$1" in
  show) cat "$STATE/sd/$3" 2>/dev/null; exit 0 ;;
  is-enabled) [ -f "$STATE/sd/enabled-$2" ]; exit $? ;;
  enable) [ -n "${ENABLE_FAIL:-}" ] && { echo "Failed to enable unit" >&2; exit 1; }
          [ -n "${ENABLE_NOOP:-}" ] || touch "$STATE/sd/enabled-$2" ;;
  daemon-reload) [ -n "${DRELOAD_FAIL:-}" ] && exit 1 ;;
  restart) [ -n "${MODPROBE_FAIL:-}" ] && { echo "modprobe: ERROR: No such device" >&2; exit 1; }
           [ -n "${RESTART_NOOP:-}" ] && exit 0
           mkdir -p "$ROOT/sys/module/sp5100_tco" "$ROOT/sys/class/watchdog/watchdog0"
           echo "SP5100 TCO timer" > "$ROOT/sys/class/watchdog/watchdog0/identity"
           echo inactive > "$ROOT/sys/class/watchdog/watchdog0/state" ;;
  daemon-reexec)
    [ -n "${REEXEC_FAIL:-}" ] && exit 1
    [ -n "${REEXEC_NOOP:-}" ] && exit 0
    c="$ROOT/etc/systemd/system.conf.d/90-airuleset-watchdog.conf"
    if [ -f "$c" ]; then
      sed -n 's/^RuntimeWatchdogSec=//p' "$c" > "$STATE/sd/RuntimeWatchdogUSec"
      sed -n 's/^RebootWatchdogSec=//p' "$c" > "$STATE/sd/RebootWatchdogUSec"
    fi
    if [ -d "$ROOT/sys/module/sp5100_tco" ] && [ -z "${NO_ARM:-}" ]; then
      echo active > "$ROOT/sys/class/watchdog/watchdog0/state"
    fi ;;
esac
exit 0
'''
NEVER = 'echo "$(basename "$0") $*" >> "$LOG"; exit 0\n'
JOURNALCTL = 'echo "journalctl $*" >> "$LOG"; echo "sp5100-tco: Watchdog hardware is disabled"\n'
STUBS = {"update-grub": UPDATE_GRUB, "sysctl": SYSCTL, "systemctl": SYSTEMCTL,
         "journalctl": JOURNALCTL,
         "reboot": NEVER, "shutdown": NEVER, "kexec": NEVER, "poweroff": NEVER}


class TestProfiles(unittest.TestCase):
    def test_dev1_is_the_only_profiled_host(self):
        self.assertIsNotNone(ha.profile_for("dev1"))
        for name in ("dev2", "subdev", "gatekeeper", "nope"):
            self.assertIsNone(ha.profile_for(name), name)

    def test_dev1_profile_carries_the_nvme_tokens_and_the_watchdog(self):
        p = ha.profile_for("dev1")
        self.assertEqual(tuple(p["cmdline"]), TOKENS)
        self.assertEqual(p["watchdog_module"], "sp5100_tco")


class TestRender(unittest.TestCase):
    def test_sysctl_file_is_byte_identical_to_dev1(self):
        self.assertEqual(ha.render_sysctl_conf(), LIVE_SYSCTL)

    def test_watchdog_conf_is_byte_identical_to_dev1(self):
        self.assertEqual(ha.render_systemd_watchdog_conf(), LIVE_WATCHDOG)

    def test_paths_match_the_hand_placed_files(self):
        self.assertEqual(ha.SYSCTL_PATH, "/etc/sysctl.d/90-airuleset-autorecover.conf")
        self.assertEqual(ha.WATCHDOG_CONF_PATH,
                         "/etc/systemd/system.conf.d/90-airuleset-watchdog.conf")
        self.assertTrue(ha.GRUB_DROPIN_PATH.startswith("/etc/default/grub.d/"))
        self.assertTrue(ha.GRUB_DROPIN_PATH.endswith(".cfg"))  # grub-mkconfig globs *.cfg

    def test_unit_loads_the_module_by_name_at_boot(self):
        unit = ha.render_watchdog_unit("sp5100_tco")
        self.assertIn("ExecStart=/usr/sbin/modprobe sp5100_tco", unit)
        self.assertIn("WantedBy=sysinit.target", unit)
        self.assertIn("DefaultDependencies=no", unit)

    def test_never_writes_default_grub_in_place(self):
        # Only comment lines (the drop-in's own header) may NAME the file;
        # no command line touches it (the execution test proves the bytes).
        step = ha.build_step(ha.profile_for("dev1"), "MARK")
        code = [ln for ln in step.splitlines() if not ln.lstrip().startswith("#")]
        for ln in code:
            self.assertNotIn("/etc/default/grub", ln.replace("/etc/default/grub.d/", ""))
        self.assertNotIn("sed -i", step)

    def test_a_token_with_shell_metacharacters_is_refused(self):
        with self.assertRaises(ValueError):
            ha.build_step({"cmdline": ("a;reboot",), "watchdog_module": "sp5100_tco"}, "M")
        with self.assertRaises(ValueError):
            ha.build_step({"cmdline": TOKENS, "watchdog_module": "x y"}, "M")


class TestGrubDropinDedup(unittest.TestCase):
    """The drop-in is sourced by dash after /etc/default/grub."""

    def _resolve(self, default):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "drop.cfg"
            p.write_text(ha.render_grub_dropin(TOKENS))
            r = subprocess.run(
                ["dash", "-c", 'GRUB_CMDLINE_LINUX_DEFAULT="$1"; . "$2"; '
                 'printf "%s|" "$GRUB_CMDLINE_LINUX_DEFAULT"; set | grep -c "^airuleset_" || true',
                 "sh", default, str(p)],
                capture_output=True, text=True, check=True)
            value, leaked = r.stdout.split("|")
            self.assertEqual(leaked.strip(), "0", "the drop-in leaks a shell variable")
            return value

    def test_live_line_is_unchanged(self):
        self.assertEqual(self._resolve(LIVE_DEFAULT), LIVE_DEFAULT)

    def test_stock_line_gains_the_tokens_in_order(self):
        self.assertEqual(self._resolve("quiet splash"), LIVE_DEFAULT)

    def test_empty_line_gets_the_tokens_without_a_leading_space(self):
        self.assertEqual(self._resolve(""), " ".join(TOKENS))

    def test_a_token_prefix_is_not_a_match(self):
        self.assertEqual(self._resolve("pcie_aspm=offx"), "pcie_aspm=offx " + " ".join(TOKENS))


class TestApplyWiring(unittest.TestCase):
    def test_default_apply_script_is_untouched(self):
        s = g.build_apply_script(drain=False, journal_max="2G")
        self.assertNotIn(ha.GRUB_DROPIN_PATH, s)
        self.assertNotIn(ha.SYSCTL_PATH, s)

    def test_profiled_apply_carries_step_and_readback(self):
        s = g.build_apply_script(drain=False, journal_max="2G",
                                 autorecover=ha.profile_for("dev1"))
        self.assertIn(ha.GRUB_DROPIN_PATH, s)
        tail = s[s.index("\nfail=0\n"):]
        self.assertIn("HOST-AUTORECOVER VERIFY FAIL", tail)
        self.assertLess(s.index(ha.SYSCTL_PATH), s.index("\nfail=0\n"))

    def _remote_cmds(self, hosts):
        calls = []

        def run(argv, **kw):
            calls.append(argv)

            class R:
                returncode = 0
                stdout = ""
                stderr = ""
            return R()
        g.provision_disk_guard_root(hosts=hosts, run=run)
        return [c[-1] for c in calls]

    def test_provision_passes_the_profile_only_to_dev1(self):
        hosts = [{"name": "dev1", "host": "1.1.1.1", "admin_user": "u", "sudo": True,
                  "drain": False, "identity": "~/.secrets/k"},
                 {"name": "dev2", "host": "2.2.2.2", "admin_user": "u", "sudo": True,
                  "drain": False, "identity": "~/.secrets/k"},
                 {"name": "subdev", "host": "3.3.3.3", "admin_user": "root",
                  "identity": "~/.secrets/k"}]
        dev1, dev2, subdev = self._remote_cmds(hosts)
        self.assertIn(ha.GRUB_DROPIN_PATH, dev1)
        self.assertNotIn(ha.GRUB_DROPIN_PATH, dev2)
        self.assertNotIn(ha.GRUB_DROPIN_PATH, subdev)


class TestStepExecution(unittest.TestCase):
    """The step + read-back under a fake root, with the real ``_install``."""

    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.tmp = Path(td.name)
        self.root = self.tmp / "root"
        self.state = self.tmp / "state"
        (self.state / "sysctl").mkdir(parents=True)
        (self.state / "sd").mkdir()
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        for name, body in STUBS.items():
            p = self.bin / name
            p.write_text("#!/bin/bash\n" + body)
            p.chmod(0o755)
        self.log = self.tmp / "calls.log"
        # the box's own files have their own test (test_host_files_1528): the stand-in
        # `systemctl restart` here means the watchdog's unit, whatever unit it gets
        prof = dict(ha.profile_for("dev1"), files=None)
        self.script = (
            "set -uo pipefail\n" + g.render_install_fn() + "\n"
            + ha.build_step(prof, "AIRULESET_DGROOT_EOF", root=str(self.root)) + "\n"
            + "fail=0\n" + ha.build_readback(prof, root=str(self.root))
            + '\nexit "$fail"\n')

    # -- fixtures --------------------------------------------------------- #
    def _w(self, rel, text):
        p = self.root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
        return p

    def _sysctl_state(self, values):
        for k, v in values.items():
            (self.state / "sysctl" / k).write_text(v + "\n")

    def _sd(self, runtime, reboot):
        (self.state / "sd" / "RuntimeWatchdogUSec").write_text(runtime + "\n")
        (self.state / "sd" / "RebootWatchdogUSec").write_text(reboot + "\n")

    def _grub_cfg(self, default):
        self._w("boot/grub/grub.cfg",
                'menuentry "Ubuntu" {\n\tlinux\t/boot/vmlinuz root=UUID=x ro %s '
                '$vt_handoff\n}\n' % default)

    def dev1_today(self):
        """dev1 as read on 9.12.: files hand-placed, module not loaded."""
        self._w("etc/sysctl.d/90-airuleset-autorecover.conf", LIVE_SYSCTL)
        self._w("etc/systemd/system.conf.d/90-airuleset-watchdog.conf", LIVE_WATCHDOG)
        self._w("etc/modules-load.d/airuleset-sp5100_tco.conf", "sp5100_tco\n")
        self._w("etc/default/grub", GRUB_TEMPLATE % LIVE_DEFAULT)
        (self.root / "etc/default/grub.d").mkdir(parents=True)
        self._grub_cfg(LIVE_DEFAULT)
        self._w("proc/cmdline", "BOOT_IMAGE=/boot/vmlinuz ro %s vt.handoff=7\n" % LIVE_DEFAULT)
        self._sysctl_state(SYSCTL_LIVE_VALUES)
        self._sd("2min", "10min")
        (self.root / "sys/class/watchdog").mkdir(parents=True)
        self._w("proc/uptime", "1576800.12 3000000.00\n")   # up 18 days

    def fresh_box(self):
        """A reinstall: stock grub, none of the managed files."""
        self._w("etc/default/grub", GRUB_TEMPLATE % "quiet splash")
        self._grub_cfg("quiet splash")
        self._w("proc/cmdline", "BOOT_IMAGE=/boot/vmlinuz ro quiet splash vt.handoff=7\n")
        self._sysctl_state(SYSCTL_STOCK_VALUES)
        self._sd("0", "10min")
        self._w("proc/uptime", "95.40 180.00\n")

    def apply(self, **env):
        self.log.write_text("")
        e = dict(os.environ, PATH="%s:/usr/bin:/bin" % self.bin, LOG=str(self.log),
                 ROOT=str(self.root), STATE=str(self.state), **env)
        r = subprocess.run(["bash", "-c", self.script], env=e, capture_output=True,
                           text=True, timeout=60)
        return r, self.log.read_text().splitlines()

    def _changes(self, calls):
        return [c for c in calls if c.startswith(("sysctl -p", "update-grub", "systemctl daemon",
                                                  "systemctl enable", "systemctl restart"))]

    def _linux_line(self):
        cfg = (self.root / "boot/grub/grub.cfg").read_text()
        return next(ln for ln in cfg.splitlines() if ln.strip().startswith("linux"))

    # -- dev1 today ------------------------------------------------------- #
    def test_dev1_first_apply_arms_the_watchdog_and_leaves_sysctl_alone(self):
        self.dev1_today()
        r, calls = self.apply()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        changes = self._changes(calls)
        self.assertNotIn("sysctl -p", " ".join(changes))
        self.assertEqual(changes.count("update-grub"), 1, changes)
        self.assertIn("systemctl enable airuleset-hw-watchdog.service", changes)
        self.assertIn("systemctl restart airuleset-hw-watchdog.service", changes)
        self.assertEqual(changes.count("systemctl daemon-reexec"), 1, changes)
        self.assertEqual((self.root / "sys/class/watchdog/watchdog0/state").read_text().strip(),
                         "active")
        self.assertFalse((self.root / "etc/modules-load.d/airuleset-sp5100_tco.conf").exists())
        # the hand-placed files are kept byte-for-byte
        self.assertEqual((self.root / "etc/sysctl.d/90-airuleset-autorecover.conf").read_text(),
                         LIVE_SYSCTL)
        self.assertEqual((self.root / "etc/default/grub").read_text(),
                         GRUB_TEMPLATE % LIVE_DEFAULT)
        for tok in TOKENS:
            self.assertEqual(self._linux_line().split().count(tok), 1, tok)
        self.assertNotIn("next boot", r.stdout)

    def test_second_apply_changes_nothing(self):
        self.dev1_today()
        self.assertEqual(self.apply()[0].returncode, 0)
        r, calls = self.apply()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self._changes(calls), [])
        self.assertIn("host-autorecover: verified", r.stdout)

    def test_never_reboots(self):
        self.fresh_box()
        r, calls = self.apply()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        for c in calls:
            self.assertFalse(c.startswith(("reboot", "shutdown", "kexec", "poweroff",
                                           "systemctl reboot", "systemctl kexec",
                                           "systemctl poweroff")), c)

    # -- reinstall -------------------------------------------------------- #
    def test_fresh_box_gets_everything_and_is_told_about_the_next_boot(self):
        self.fresh_box()
        r, calls = self.apply()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        changes = self._changes(calls)
        self.assertEqual([c for c in changes if c.startswith("sysctl -p")],
                         ["sysctl -p %s/etc/sysctl.d/90-airuleset-autorecover.conf" % self.root])
        self.assertEqual(changes.count("update-grub"), 1)
        self.assertEqual(self._linux_line().split()[4:7], ["quiet", "splash", TOKENS[0]])
        for tok in TOKENS:
            self.assertIn(tok, self._linux_line().split())
            self.assertIn("%s takes effect at the next boot" % tok, r.stdout)
        self.assertEqual((self.state / "sysctl/kernel.hung_task_panic").read_text().strip(), "1")
        self.assertEqual((self.state / "sd/RuntimeWatchdogUSec").read_text().strip(), "2min")

    # -- drift heals ------------------------------------------------------ #
    def test_runtime_sysctl_drift_reapplies_the_file(self):
        self.dev1_today()
        self.apply()
        self._sysctl_state({"kernel.panic": "0"})
        r, calls = self.apply()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(len([c for c in calls if c.startswith("sysctl -p")]), 1)

    def test_grub_cfg_without_the_tokens_reruns_update_grub(self):
        self.dev1_today()
        self.apply()
        self._grub_cfg("quiet splash")   # e.g. an earlier update-grub failed
        r, calls = self.apply()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(calls.count("update-grub"), 1)

    def test_unarmed_watchdog_with_module_loaded_reexecs(self):
        self.dev1_today()
        self.apply()
        (self.root / "sys/class/watchdog/watchdog0/state").write_text("inactive\n")
        self._w("proc/uptime", "60.00 100.00\n")   # PID1 has not pinged yet
        r, calls = self.apply()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(calls.count("systemctl daemon-reexec"), 1)
        self.assertNotIn("systemctl restart airuleset-hw-watchdog.service", calls)

    # -- failures are loud ------------------------------------------------ #
    def test_update_grub_failure_fails_the_leg(self):
        self.fresh_box()
        r, _ = self.apply(UG_FAIL="1")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("update-grub failed", r.stderr)
        self.assertIn("grub-mkconfig: syntax error", r.stderr)  # its own error

    def test_sysctl_failure_fails_the_leg(self):
        self.fresh_box()
        r, _ = self.apply(SYSCTL_FAIL="1")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("kernel.panic", r.stderr)

    def test_module_load_failure_fails_the_leg(self):
        self.dev1_today()
        r, _ = self.apply(MODPROBE_FAIL="1")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("sp5100_tco", r.stderr)

    def test_watchdog_never_armed_fails_the_read_back(self):
        self.dev1_today()
        r, _ = self.apply(NO_ARM="1")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("VERIFY FAIL", r.stderr)
        self.assertIn("watchdog", r.stderr)

    def test_reexec_failure_fails_the_leg(self):
        self.fresh_box()
        r, _ = self.apply(REEXEC_FAIL="1")
        self.assertNotEqual(r.returncode, 0)

    def test_foreign_modules_load_file_is_left_alone(self):
        self.dev1_today()
        self._w("etc/modules-load.d/airuleset-sp5100_tco.conf", "sp5100_tco\nfoo\n")
        r, _ = self.apply()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertTrue((self.root / "etc/modules-load.d/airuleset-sp5100_tco.conf").exists())


    # -- review round 1: a tool that reports success but changes nothing --- #
    def test_update_grub_that_writes_nothing_fails_the_read_back(self):
        self.fresh_box()
        r, _ = self.apply(UG_NOOP="1")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("default entry lacks: " + " ".join(TOKENS), r.stderr)

    def test_enable_that_does_not_enable_fails_the_read_back(self):
        self.dev1_today()
        r, _ = self.apply(ENABLE_NOOP="1")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("airuleset-hw-watchdog.service not enabled", r.stderr)

    def test_enable_failure_is_recorded_with_its_reason(self):
        self.dev1_today()
        r, _ = self.apply(ENABLE_FAIL="1")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("enable airuleset-hw-watchdog.service failed: Failed to enable unit",
                      r.stderr)

    def test_reexec_that_changes_nothing_fails_the_read_back(self):
        self.fresh_box()
        r, _ = self.apply(REEXEC_NOOP="1")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("systemd watchdog Runtime [0] Reboot [10min]", r.stderr)

    def test_restart_without_a_module_is_a_step_failure(self):
        self.dev1_today()
        r, _ = self.apply(RESTART_NOOP="1")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("loading watchdog driver sp5100_tco failed", r.stderr)
        self.assertIn("watchdog driver sp5100_tco not loaded", r.stderr)

    def test_modprobe_failure_shows_its_reason_and_the_unit_journal(self):
        self.dev1_today()
        r, _ = self.apply(MODPROBE_FAIL="1")
        self.assertIn("modprobe: ERROR: No such device", r.stderr)
        self.assertIn("Watchdog hardware is disabled", r.stderr)

    def test_a_driver_that_cannot_load_never_reexecs_pid1(self):
        self.dev1_today()
        for _ in range(2):
            r, calls = self.apply(MODPROBE_FAIL="1")
            self.assertNotEqual(r.returncode, 0)
            self.assertNotIn("systemctl daemon-reexec", calls)

    def test_a_step_only_failure_reaches_the_exit_code(self):
        # daemon-reload failing leaves every effective state fine: only the
        # AUTOREC_FAIL relay can fail the leg.
        self.dev1_today()
        r, _ = self.apply(DRELOAD_FAIL="1")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("daemon-reload failed", r.stderr)

    def test_another_watchdog_does_not_count_as_ours(self):
        self.dev1_today()
        self.apply()
        wd = self.root / "sys/class/watchdog/watchdog0"
        (wd / "state").write_text("inactive\n")
        other = self.root / "sys/class/watchdog/watchdog1"
        other.mkdir()
        (other / "identity").write_text("iTCO_wdt\n")
        (other / "state").write_text("active\n")
        r, _ = self.apply(NO_ARM="1")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("the sp5100_tco watchdog (SP5100 TCO timer) is not active", r.stderr)

    def test_only_the_first_linux_line_is_the_default_entry(self):
        self.dev1_today()
        self.apply()
        self._w("boot/grub/grub.cfg",
                'menuentry "a" {\n\tlinux\t/boot/vmlinuz ro quiet splash\n}\n'
                'menuentry "b" {\n\tlinux\t/boot/vmlinuz ro %s\n}\n' % LIVE_DEFAULT)
        r, calls = self.apply(UG_NOOP="1")
        self.assertEqual(calls.count("update-grub"), 1)
        self.assertNotEqual(r.returncode, 0)

    def test_a_boot_that_did_not_arm_the_watchdog_is_loud_and_healed(self):
        self.dev1_today()
        self.apply()
        # a reboot whose boot path failed: driver gone, unit in place, up 18 d
        (self.root / "sys/class/watchdog/watchdog0/state").write_text("inactive\n")
        import shutil
        shutil.rmtree(self.root / "sys/module/sp5100_tco")
        r, calls = self.apply()
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("the boot path did not arm the sp5100_tco watchdog", r.stderr)
        self.assertIn("systemctl restart airuleset-hw-watchdog.service", calls)
        self.assertEqual((self.root / "sys/class/watchdog/watchdog0/state").read_text().strip(),
                         "active")

    def test_a_fresh_boot_is_not_judged_yet(self):
        self.dev1_today()
        self.apply()
        (self.root / "sys/class/watchdog/watchdog0/state").write_text("inactive\n")
        self._w("proc/uptime", "40.00 70.00\n")
        r, _ = self.apply()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn("boot path", r.stderr)

    def test_the_full_dev1_apply_script_parses(self):
        s = g.build_apply_script(drain=False, journal_max="2G",
                                 autorecover=ha.profile_for("dev1"))
        r = subprocess.run(["bash", "-n", "-c", s], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)


if __name__ == "__main__":
    unittest.main()
