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
        self.assertIn("OOMScoreAdjust=-1000\n", mg.render_protect())
        self.assertIn("MemoryMin=128M\n", mg.render_protect())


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
        self.assertEqual((by_name["dev1"], by_name["dev2"]), (True, 60))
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

    def _run(self, slices, ssh_oom="-1000", ssh_unit=True):
        """``slices``: {name: kernel memory.max}; read through MG_CGROOT."""
        with tempfile.TemporaryDirectory() as d:
            for name, val in slices.items():
                os.makedirs(os.path.join(d, "cg", "user.slice", name))
                with open(os.path.join(d, "cg", "user.slice", name, "memory.max"), "w") as f:
                    f.write(val + "\n")
            fake = os.path.join(d, "systemctl")
            with open(fake, "w") as f:
                f.write("#!/bin/bash\n"
                        'case "$*" in\n'
                        '  *"OOMScoreAdjust --value ssh.service"*) echo %s ;;\n'
                        '  *OOMScoreAdjust*) echo -1000 ;;\n'
                        '  "cat ssh.service") exit %d ;;\n'
                        '  cat*) exit 1 ;;\n'   # tailscaled not installed: skipped
                        "esac\n" % (ssh_oom, 0 if ssh_unit else 1))
            os.chmod(fake, 0o755)
            script = "fail=0\n" + mg.build_readback() + '\necho "fail=$fail"\n'
            env = {**os.environ, "PATH": d + ":" + os.environ["PATH"],
                   "MG_CGROOT": os.path.join(d, "cg")}
            r = subprocess.run(["bash", "-c", script], capture_output=True, text=True, env=env)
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

    def test_ssh_unprotected_or_missing_fails(self):
        self.assertIn("fail=1", self._run({"user-1000.slice": self.CAPPED}, ssh_oom="0"))
        self.assertIn("fail=1", self._run({"user-1000.slice": self.CAPPED}, ssh_oom="", ssh_unit=False))


if __name__ == "__main__":
    unittest.main()
