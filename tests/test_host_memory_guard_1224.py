"""#1224 (15.12.2026): dev1 froze 3x because the legacy newlevel account had no
memory cap (only bootstrapped project accounts got one, #1416). Every account on
a shared workstation is capped by a user-.slice TEMPLATE, root is exempt, and
ssh/tailscaled are OOM-protected."""
import os
import subprocess
import sys
import tempfile
import tomllib
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import cli_disk_guard_root as g  # noqa: E402
import cli_fleet  # noqa: E402
import cli_host_memory_guard as mg  # noqa: E402


class TemplateCapsEveryAccount(unittest.TestCase):
    def test_template_is_on_user_dash_slice(self):
        self.assertEqual(mg.USER_TEMPLATE_PATH,
                         "/etc/systemd/system/user-.slice.d/50-airuleset-memcap.conf")

    def test_template_hard_max_no_throttle_band(self):
        t = mg.render_user_template()
        self.assertIn("MemoryMax=40%\n", t)
        self.assertIn("MemoryHigh=infinity\n", t)   # #1447: never a throttle band
        self.assertIn("MemorySwapMax=2G\n", t)

    def test_root_exempt(self):
        self.assertEqual(mg.ROOT_EXEMPT_PATH,
                         "/etc/systemd/system/user-0.slice.d/50-airuleset-memcap.conf")
        self.assertIn("MemoryMax=infinity\n", mg.render_root_exempt())

    def test_user_slice_below_ram(self):
        self.assertIn("MemoryMax=90%\n", mg.render_user_slice())

    def test_ssh_and_tailscaled_protected(self):
        paths = [p for p, _c, _m in mg.guard_files()]
        for s in ("ssh", "tailscaled"):
            self.assertIn("/etc/systemd/system/%s.service.d/50-airuleset-protect.conf" % s, paths)
        self.assertIn("OOMScoreAdjust=-1000\n", mg.render_protect("tailscaled"))
        for s in ("ssh", "tailscaled"):
            self.assertIn("MemoryMin=128M\n", mg.render_protect(s))

    def test_ssh_hands_no_protection_to_the_logins(self):
        """#1533: sshd gives its start value to every login, so with a value on the unit nothing in an
        account could be ended at its limit, and Claude itself crashed (wall-songs, dasio)."""
        import cli_resource_guards as shared
        installed = dict((p, c) for p, c, _m in mg.guard_files())
        for body in (installed[mg.protect_path("ssh")], dict(shared.guard_files())[shared.SSH_OOM_PATH]):
            self.assertNotIn("OOMScoreAdjust=", body)
            self.assertIn("MemoryMin=128M\n", body)
        self.assertIn(mg.build_ssh_step(), shared.build_apply_script())


class InstalledOnWorkstations(unittest.TestCase):
    def test_dev1_and_dev2_carry_the_flag(self):
        flagged = {h["name"] for h in cli_fleet.DISK_GUARD_ROOT_HOSTS if h.get("memory_guard")}
        self.assertEqual(flagged, {"dev1", "dev2"})

    def test_apply_script_installs_and_reads_back_when_flagged(self):
        s = g.build_apply_script(drain=False, journal_max="2G", memory_guard=True)
        for p, _c, _m in mg.guard_files():
            self.assertIn(p, s)
        self.assertIn("memory guard read-back (#1224)", s)
        # the read-back runs after daemon-reload, before the final verdict
        self.assertLess(s.index("systemctl daemon-reload"), s.index("memory guard read-back"))
        self.assertLess(s.index("memory guard read-back"), s.index('if [ "$fail" -ne 0 ]'))

    def test_a_box_with_one_big_account_gives_it_more(self):
        """dev2, 22.12.2026: `newlevel` holds the CI runners, a VM and the sessions there; at 40 %
        of 15.8 GB the kernel killed 285 of its processes with 9 GB free (nlch-finances CI)."""
        by_name = {h["name"]: h.get("memory_guard") for h in cli_fleet.DISK_GUARD_ROOT_HOSTS}
        self.assertEqual((by_name["dev1"], by_name["dev2"]), (True, 75))
        s = g.build_apply_script(memory_guard=60)
        self.assertIn("MemoryMax=60%\n", s)
        self.assertNotIn("MemoryMax=40%", s)
        self.assertIn("accounts MemoryMax 60%", s)
        self.assertIn("MemoryMax=40%\n", g.build_apply_script(memory_guard=True))

    def test_one_cargo_build_never_takes_the_whole_box(self):
        """#1523 (dev1, 22.12.2026): no job limit anywhere, eight builds of 16 compilers each,
        load 133 on 16 cores, another project's CI ran out of time."""
        jobs = {h["name"]: h.get("cargo_jobs") for h in cli_fleet.DISK_GUARD_ROOT_HOSTS}
        self.assertEqual((jobs["dev1"], jobs["dev2"]), (6, 3))        # 16 and 8 cores
        self.assertEqual({n for n, j in jobs.items() if j}, {"dev1", "dev2"})
        files = {p: (c, m) for p, c, m in mg.guard_files(6)}
        content, mode = files["/.cargo/config.toml"]                 # an ancestor of /home and /tmp
        self.assertEqual((tomllib.loads(content), mode), ({"build": {"jobs": 6}}, "0644"))
        self.assertNotIn("/.cargo/config.toml", [p for p, _c, _m in mg.guard_files()])
        self.assertIn("jobs = 3\n", g.build_apply_script(memory_guard=True, cargo_jobs=3))

    def test_apply_script_without_flag_leaves_slices_alone(self):
        s = g.build_apply_script()
        self.assertNotIn(mg.USER_TEMPLATE_PATH, s)
        self.assertNotIn("memory guard read-back", s)

    def test_apply_script_is_valid_bash(self):
        s = g.build_apply_script(drain=False, journal_max="2G", memory_guard=True)
        with tempfile.NamedTemporaryFile("w", suffix=".sh", delete=False) as f:
            f.write(s)
        try:
            r = subprocess.run(["bash", "-n", f.name], capture_output=True, text=True)
        finally:
            os.unlink(f.name)
        self.assertEqual(r.returncode, 0, r.stderr)


class ReadbackFailsOnUncappedSlice(unittest.TestCase):
    """Run the read-back against a fake systemctl: an uncapped account slice
    (the dev1 newlevel state) must set fail=1."""

    def _run(self, slices, listener="-1000", logins=(), sshd_ok=True, ssh_oom="0"):
        """``slices``: {name: kernel memory.max}; ``logins``: oom_score_adj of the processes of the first
        slice; ``listener``: sshd's own, "" = no listener. Read through MG_CGROOT and MG_PROC."""
        with tempfile.TemporaryDirectory() as d:
            for name, val in slices.items():
                os.makedirs(os.path.join(d, "cg", "user.slice", name))
                with open(os.path.join(d, "cg", "user.slice", name, "memory.max"), "w") as f:
                    f.write(val + "\n")
            procs = {str(100 + i): v for i, v in enumerate(logins)}
            scope = os.path.join(d, "cg", "user.slice", next(iter(slices)), "session-1.scope")
            os.makedirs(scope)
            with open(os.path.join(scope, "cgroup.procs"), "w") as f:
                f.write("".join(pid + "\n" for pid in [*procs, "999"]))   # 999 has ended since
            for pid, v in {**procs, **({"7": listener} if listener else {})}.items():
                os.makedirs(os.path.join(d, "proc", pid))
                with open(os.path.join(d, "proc", pid, "oom_score_adj"), "w") as f:
                    f.write(v + "\n")
            with open(os.path.join(d, "sshd"), "w") as f:
                f.write("#!/bin/bash\nexit %d\n" % (0 if sshd_ok else 1))
            os.chmod(os.path.join(d, "sshd"), 0o755)
            fake = os.path.join(d, "systemctl")
            with open(fake, "w") as f:
                f.write("#!/bin/bash\n"
                        'case "$*" in\n'
                        '  *"OOMScoreAdjust --value ssh.service"*) echo %s ;;\n'
                        '  *"MainPID --value ssh.service"*) echo %s ;;\n'
                        '  "restart ssh.service") echo RESTARTED ;;\n'
                        '  cat*) exit 1 ;;\n'   # tailscaled not installed: skipped
                        "esac\n" % (ssh_oom, "7" if listener else "0"))
            os.chmod(fake, 0o755)
            script = "fail=0\n" + mg.build_readback() + '\necho "fail=$fail"\n'
            env = {**os.environ, "PATH": d + ":" + os.environ["PATH"],
                   "MG_CGROOT": os.path.join(d, "cg"), "MG_PROC": os.path.join(d, "proc")}
            r = subprocess.run(["bash", "-euo", "pipefail", "-c", script], capture_output=True, text=True, env=env)
            self.after = [open(os.path.join(d, "proc", pid, "oom_score_adj")).read().strip() for pid in procs]
            return r.stdout + r.stderr

    with open("/proc/meminfo") as _f:   # 40 % of THIS machine's RAM (the read-back reads it)
        CAPPED = str(int(_f.readline().split()[1]) * 1024 * 40 // 100)

    def test_uncapped_newlevel_fails(self):
        out = self._run({"user-0.slice": "max", "user-1000.slice": "max",
                         "user-1004.slice": self.CAPPED})
        self.assertIn("fail=1", out)
        self.assertIn("user-1000.slice has no MemoryMax", out)

    def test_capped_passes_root_ignored(self):
        self.assertIn("fail=0", self._run({"user-0.slice": "max", "user-1000.slice": self.CAPPED}))

    def test_cap_above_ram_share_fails(self):
        out = self._run({"user-1000.slice": str(10 ** 15)})
        self.assertIn("fail=1", out)

    def test_no_account_checked_fails(self):
        out = self._run({"user-0.slice": "max"})
        self.assertIn("no account cgroup checked", out)
        self.assertIn("fail=1", out)

    def test_a_listener_without_its_protection_or_missing_fails(self):
        for listener in ("0", ""):
            self.assertIn("fail=1", self._run({"user-1000.slice": self.CAPPED}, listener=listener), listener)

    def test_a_value_on_the_ssh_unit_fails(self):
        self.assertIn("fail=1", self._run({"user-1000.slice": self.CAPPED}, ssh_oom="-1000"))

    def test_unkillable_logins_are_healed_and_the_listener_restarted_once(self):
        out = self._run({"user-1000.slice": self.CAPPED}, logins=("-1000", "200", "0", "-900"))
        self.assertEqual((self.after, out.count("RESTARTED")), (["0", "200", "0", "0"], 1), out)
        self.assertIn("fail=0", out)

    def test_a_healthy_box_keeps_its_listener(self):
        self.assertNotIn("RESTARTED", self._run({"user-1000.slice": self.CAPPED}, logins=("0", "100", "200")))

    def test_a_broken_sshd_config_never_restarts_and_fails(self):
        out = self._run({"user-1000.slice": self.CAPPED}, logins=("-1000",), sshd_ok=False)
        self.assertNotIn("RESTARTED", out)
        self.assertEqual(self.after, ["0"])          # the running ones are healed all the same
        self.assertIn("fail=1", out)


if __name__ == "__main__":
    unittest.main()
