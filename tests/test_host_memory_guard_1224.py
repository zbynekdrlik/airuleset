"""#1224 (15.12.2026): dev1 froze 3x because the legacy newlevel account had no
memory cap (only bootstrapped project accounts got one, #1416). Every account on
a shared workstation is capped by a user-.slice TEMPLATE, root is exempt, and
ssh/tailscaled are OOM-protected."""
import os
import subprocess
import sys
import tempfile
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

    def _run(self, newlevel_max):
        with tempfile.TemporaryDirectory() as d:
            fake = os.path.join(d, "systemctl")
            with open(fake, "w") as f:
                f.write("#!/bin/bash\n"
                        'case "$*" in\n'
                        '  *list-units*) printf "user-0.slice\\nuser-1000.slice\\nuser-1004.slice\\n" ;;\n'
                        '  *"MemoryMax --value user-1000.slice"*) echo %s ;;\n'
                        '  *"MemoryMax --value"*) echo 13425459200 ;;\n'
                        '  *OOMScoreAdjust*) echo -1000 ;;\n'
                        '  cat*) exit 0 ;;\n'
                        "esac\n" % newlevel_max)
            os.chmod(fake, 0o755)
            script = "fail=0\n" + mg.build_readback() + '\necho "fail=$fail"\n'
            r = subprocess.run(["bash", "-c", script], capture_output=True, text=True,
                               env={**os.environ, "PATH": d + ":" + os.environ["PATH"]})
            return r.stdout + r.stderr

    def test_uncapped_newlevel_fails(self):
        out = self._run("infinity")
        self.assertIn("fail=1", out)
        self.assertIn("user-1000.slice has no MemoryMax", out)

    def test_capped_passes(self):
        self.assertIn("fail=0", self._run("13743895347"))


if __name__ == "__main__":
    unittest.main()
