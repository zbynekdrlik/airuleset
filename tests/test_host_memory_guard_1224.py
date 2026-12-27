"""#1224 (15.12.2026): dev1 froze 3x because the legacy newlevel account had no
memory cap (only bootstrapped project accounts got one, #1416). Every account on
a shared workstation is capped by a user-.slice TEMPLATE, root is exempt, and
ssh/tailscaled are OOM-protected."""
import contextlib
import io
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
import cli_resource_guards as shared  # noqa: E402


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

    def test_the_parent_keeps_what_its_services_were_promised(self):
        """#1523: the kernel gives a service no more than its parent has. `system.slice` had 0, so on dev1 60 MB of
        ssh were in the swap although the unit says MemoryMin=128M."""
        for files in (dict((p, c) for p, c, _m in mg.guard_files()), dict(shared.guard_files())):
            body = files["/etc/systemd/system/system.slice.d/50-airuleset-protect.conf"]
            self.assertIn("\n[Slice]\nMemoryMin=256M\n", body)        # both services with their 128 MB
        for script in (g.build_apply_script(memory_guard=True), shared.build_apply_script()):
            before, after = script.split(mg.build_parent_step())
            self.assertIn("\nsystemctl daemon-reload", before)
            self.assertIn("\nfail=0", before)
            self.assertNotIn("fail=0", after.split("exit 4")[0])          # nothing forgets what the step found
        for kept, ok in (("268435456", True), ("max", True), ("134217728", False), ("0", False), (None, False)):
            with self.subTest(kept=kept), tempfile.TemporaryDirectory() as d:
                os.makedirs(d + "/system.slice")
                if kept is not None:
                    with open(d + "/system.slice/memory.min", "w") as f:
                        f.write(kept + "\n")
                r = subprocess.run(["bash", "-euo", "pipefail", "-c", "fail=0\n" + mg.build_parent_step() + "\necho $fail"],
                                   text=True, capture_output=True, env={**os.environ, "MG_CGROOT": d})
                self.assertEqual((r.returncode, r.stdout), (0, "0\n" if ok else "1\n"), r.stderr)
                self.assertEqual("VERIFY FAIL: system.slice" in r.stderr, not ok)

    def test_ssh_hands_no_protection_to_the_logins(self):
        """#1533: sshd gives its start value to every login, so with a value on the unit nothing in an
        account could be ended at its limit, and Claude itself crashed (wall-songs, dasio)."""
        installed = dict((p, c) for p, c, _m in mg.guard_files())
        for body in (installed[mg.protect_path("ssh")], dict(shared.guard_files())[shared.SSH_OOM_PATH]):
            self.assertNotIn("OOMScoreAdjust=", body)
            self.assertIn("MemoryMin=128M\n", body)
        script = shared.build_apply_script()
        self.assertIn(mg.build_ssh_step(), script)
        before, after = script.split(mg.build_ssh_step())
        self.assertIn("\nsystemctl daemon-reload", before)            # systemd knows the new unit text by then
        self.assertTrue(before.rstrip().endswith("fail=0"))
        self.assertNotIn("fail=0", after.split("exit 4")[0])          # nothing forgets what the step found


class TheBiggestProgramGoesFirst(unittest.TestCase):
    """#1533: Ubuntu gives an account's service manager 100 and its services 200, which counts like 2.9 GB at a
    limit of 14.5 GB. On 23.12.2026 the kernel therefore ended the manager of dasio before a test with 1.2 GB."""

    def test_managers_and_their_services_start_with_no_handicap(self):
        for files in (dict((p, c) for p, c, _m in mg.guard_files()), dict(shared.guard_files())):
            self.assertIn("[Service]\nOOMScoreAdjust=0\n", files["/etc/systemd/system/user@.service.d/50-airuleset-oom.conf"])
            self.assertIn("[Manager]\nDefaultOOMScoreAdjust=0\n", files["/etc/systemd/user.conf.d/50-airuleset-oom.conf"])

    def test_a_running_manager_reads_the_new_value(self):
        """Without it the services it starts keep 200 until the next start of the box."""
        with tempfile.TemporaryDirectory() as d:
            for uid in ("1006", "1007", "4242"):
                os.makedirs(os.path.join(d, "run", uid, "systemd", "private"))
            os.makedirs(os.path.join(d, "run", "1008"))                       # no manager runs there
            os.makedirs(os.path.join(d, "bin"))
            for name, body in (("id", 'case "$2" in 1006) echo dasio ;; 1007) echo vstack ;; *) exit 1 ;; esac'),
                               ("runuser", 'echo "$*" >> %s/log; case "$*" in *vstack*show*) echo 0 ;; *show*) echo 200 ;; esac; '
                                           'case "$*" in *daemon-reload*) exit 1 ;; esac' % d)):
                with open(os.path.join(d, "bin", name), "w") as f:
                    f.write("#!/bin/bash\n%s\n" % body)
                os.chmod(os.path.join(d, "bin", name), 0o755)
            r = subprocess.run(["bash", "-euo", "pipefail", "-c", mg.build_manager_step() + "\necho end"], text=True,
                               capture_output=True, env={**os.environ, "PATH": d + "/bin:" + os.environ["PATH"],
                                                         "MG_RUN": d + "/run", "MG_CGROOT": d, "MG_PROC": d})
            self.assertEqual((r.returncode, r.stdout), (0, "end\n"), r.stderr)
            with open(d + "/log") as f:
                reloads = [ln for ln in f if "daemon-reload" in ln]
        self.assertEqual(len(reloads), 1, reloads)                        # vstack's has the value already
        self.assertIn('"timeout -k 2 5 runuser ', mg.build_manager_step())   # outside: an account can stop its own `timeout`
        self.assertIn("-u dasio -- env XDG_RUNTIME_DIR=/run/user/1006 ", reloads[0])

    def test_the_running_ones_are_set_too(self):
        self.assertIn(mg.build_manager_step(), mg.build_readback())
        self.assertIn(mg.build_manager_step(), shared.build_apply_script())
        with tempfile.TemporaryDirectory() as d:
            slice_ = os.path.join(d, "cg", "user.slice", "user-1000.slice")
            places = {"user@1000.service/init.scope": ("100", "300"), "user@1000.service/app.slice/web.service": ("200", "-5"),
                      "session-1.scope": ("200", "100")}
            values, pid = {}, 100
            for place, wanted in places.items():
                os.makedirs(os.path.join(slice_, place))
                with open(os.path.join(slice_, place, "cgroup.procs"), "w") as procs:
                    for v in wanted:
                        pid += 1
                        procs.write("%d\n" % pid)
                        values[pid] = os.path.join(d, "proc", str(pid), "oom_score_adj")
                        os.makedirs(os.path.dirname(values[pid]))
                        with open(values[pid], "w") as f:
                            f.write(v + "\n")
            for _ in range(2):                     # the second run finds nothing to do, and that is no failure
                r = subprocess.run(["bash", "-euo", "pipefail", "-c", mg.build_manager_step() + "\necho end"], text=True,
                                   capture_output=True, env={**os.environ, "MG_CGROOT": d + "/cg", "MG_PROC": d + "/proc", "MG_RUN": d})
                self.assertEqual((r.returncode, r.stdout, r.stderr), (0, "end\n", ""))
            self.assertEqual([open(values[p]).read().strip() for p in sorted(values)], ["0", "300", "0", "-5", "200", "100"])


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

    def test_a_box_with_a_lot_of_free_swap_lets_its_accounts_use_more_of_it(self):
        """#1523 (dev2, 27.12.2026): the training of one account may not be swapped, the 2 GB of `newlevel` were full,
        and the kernel ended the CI of nlch-finances with 25 of 32 GB of swap free."""
        by_name = {h["name"]: h.get("memory_swap") for h in cli_fleet.DISK_GUARD_ROOT_HOSTS}
        self.assertEqual({n: v for n, v in by_name.items() if v}, {"dev2": "8G"})
        s = g.build_apply_script(memory_guard=75, memory_swap="8G")
        self.assertIn("MemoryMax=75%\nMemorySwapMax=8G\n", s)
        self.assertNotIn("MemorySwapMax=2G", s)
        self.assertIn("MemoryMax=40%\nMemorySwapMax=2G\n", g.build_apply_script(memory_guard=True))

    def test_every_host_gets_its_own_values(self):
        """What a host declares reaches the script that is sent to it."""
        scripts, hosts = {}, [h for h in cli_fleet.DISK_GUARD_ROOT_HOSTS if h.get("memory_guard")]

        def run(argv, **_kw):
            scripts[next(h["name"] for h in hosts if argv[-2].endswith("@" + h["host"]))] = argv[-1]
            return subprocess.CompletedProcess(argv, 0, "", "")
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(g.provision_disk_guard_root(hosts, run=run), [])
        self.assertIn("MemorySwapMax=8G", scripts["dev2"])
        self.assertIn("MemorySwapMax=2G", scripts["dev1"])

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

    def _run(self, slices, listener="-1000", logins=(), sshd_ok=True, ssh_oom="0", parent="7", restart="", kept="0",
             beside=None, swap="2147483648", cat=""):
        """``slices``: {name: kernel memory.max}; ``logins``: oom_score_adj of the processes of the first
        slice, children of ``parent``; ``listener``: sshd's own (pid 7), "" = no listener; ``restart``: what
        the fake restart does; ``kept``: the kernel's memory.min of the first slice; ``beside``: the value of one
        process each in the last slice and in a scope outside of all accounts; ``swap``: the kernel's memory.swap.max of
        the accounts, None = no such file, root has no limit; ``cat``: what a fake ``cat`` does first. Read through
        MG_CGROOT and MG_PROC."""
        with tempfile.TemporaryDirectory() as d:
            for name, val in slices.items():
                os.makedirs(os.path.join(d, "cg", "user.slice", name))
                with open(os.path.join(d, "cg", "user.slice", name, "memory.max"), "w") as f:
                    f.write(val + "\n")
                if swap is not None:
                    with open(os.path.join(d, "cg", "user.slice", name, "memory.swap.max"), "w") as f:
                        f.write(("max" if name == "user-0.slice" else swap) + "\n")
                with open(os.path.join(d, "cg", "user.slice", name, "memory.min"), "w") as f:
                    f.write((kept if name == next(iter(slices)) else "0") + "\n")
            os.makedirs(os.path.join(d, "cg", "system.slice"))
            with open(os.path.join(d, "cg", "system.slice", "memory.min"), "w") as f:
                f.write("268435456\n")
            procs = {str(100 + i): v for i, v in enumerate(logins)}
            if beside is not None:
                for pid, where in (("200", list(slices)[-1]), ("201", "run-x.scope")):
                    os.makedirs(os.path.join(d, "cg", "user.slice", where, "app.scope"))
                    with open(os.path.join(d, "cg", "user.slice", where, "app.scope", "cgroup.procs"), "w") as f:
                        f.write(pid + "\n")
            scope = os.path.join(d, "cg", "user.slice", next(iter(slices)), "session-1.scope")
            os.makedirs(scope)
            with open(os.path.join(scope, "cgroup.procs"), "w") as f:
                f.write("".join(pid + "\n" for pid in [*procs, "999"]))   # 999 has ended since
            if beside is not None:
                procs.update({"200": beside, "201": beside})
            for pid, v in {**procs, **({"7": listener} if listener else {})}.items():
                os.makedirs(os.path.join(d, "proc", pid))
                with open(os.path.join(d, "proc", pid, "oom_score_adj"), "w") as f:
                    f.write(v + "\n")
                with open(os.path.join(d, "proc", pid, "status"), "w") as f:
                    f.write("Name:\tx\nPPid:\t%s\n" % (parent if pid != "7" else "1"))
            with open(os.path.join(d, "sshd"), "w") as f:
                f.write("#!/bin/bash\nexit %d\n" % (0 if sshd_ok else 1))
            os.chmod(os.path.join(d, "sshd"), 0o755)
            fake = os.path.join(d, "systemctl")
            with open(fake, "w") as f:
                f.write("#!/bin/bash\n"
                        'case "$*" in\n'
                        '  *"OOMScoreAdjust --value ssh.service"*) echo %s ;;\n'
                        '  *"MainPID --value ssh.service"*) echo %s ;;\n'
                        '  "restart ssh.service") echo RESTARTED; %s ;;\n'
                        '  cat*) exit 1 ;;\n'   # tailscaled not installed: skipped
                        "esac\n" % (ssh_oom, "7" if listener else "0", restart or "exit 0"))
            os.chmod(fake, 0o755)
            with open(os.path.join(d, "cat"), "w") as f:
                f.write('#!/bin/bash\n%s\nexec /bin/cat "$@"\n' % cat)
            os.chmod(os.path.join(d, "cat"), 0o755)
            script = "fail=0\n" + mg.build_readback() + '\necho "fail=$fail"\n'
            env = {**os.environ, "PATH": d + ":" + os.environ["PATH"],
                   "MG_CGROOT": os.path.join(d, "cg"), "MG_PROC": os.path.join(d, "proc"), "MG_PAUSE": "0.3", "MG_RUN": d}
            r = subprocess.run(["bash", "-euo", "pipefail", "-c", script], capture_output=True, text=True, env=env)
            self.after = [open(os.path.join(d, "proc", pid, "oom_score_adj")).read().strip() for pid in procs]
            late = os.path.join(d, "proc", "101", "oom_score_adj")
            self.late = open(late).read().strip() if os.path.exists(late) else None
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

    def test_an_account_without_a_swap_limit_fails(self):
        """A value systemd does not understand ("8GB") leaves the limit out, and the install itself says nothing."""
        for swap in ("max", None):
            out = self._run({"user-0.slice": "max", "user-1000.slice": self.CAPPED}, swap=swap)
            self.assertIn("user-1000.slice has no MemorySwapMax", out)
            self.assertIn("fail=1", out)

    def test_an_account_that_logs_out_during_the_check_is_no_failure(self):
        gone = 'case "$1" in */user-1050.slice/memory.swap.max) rm -r "${1%/*}" ;; esac'
        out = self._run({"user-1000.slice": self.CAPPED, "user-1050.slice": self.CAPPED}, cat=gone)
        self.assertNotIn("user-1050.slice has no", out)
        self.assertIn("fail=0", out)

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

    def test_an_account_with_memory_kept_for_it_keeps_its_protection(self):
        """dfb's training on dev2 (owner's priority) had both by hand; the release of 25.12.2026 set the
        values back to 0 and the kernel ended the training (#1566)."""
        out = self._run({"user-1002.slice": self.CAPPED}, logins=("-800", "0"), parent="1", kept="7864320000")
        self.assertEqual((self.after, out.count("RESTARTED")), (["-800", "0"], 0), out)
        self.assertIn("fail=0", out)
        self.assertIn("user-1002.slice left alone, root keeps memory for it", out)

    def test_the_others_are_healed_beside_an_account_with_memory_kept(self):
        out = self._run({"user-1002.slice": self.CAPPED, "user-1000.slice": self.CAPPED}, logins=("-800",),
                        parent="1", kept="max", beside="-500")
        self.assertEqual(self.after, ["-800", "0", "0"], out)
        self.assertIn("fail=0", out)
        self.assertNotIn("user-1000.slice left alone", out)

    def test_no_restart_for_a_value_that_the_listener_did_not_give(self):
        """A program that root started with a value, or a login of a listener that is gone: healed, no restart."""
        out = self._run({"user-1000.slice": self.CAPPED}, logins=("-500", "0"), parent="1")
        self.assertEqual((self.after, out.count("RESTARTED")), (["0", "0"], 0), out)
        self.assertIn("fail=0", out)

    def test_no_restart_while_the_unit_itself_still_has_a_value(self):
        """A foreign drop-in: a restart changes nothing, so it is only reported."""
        out = self._run({"user-1000.slice": self.CAPPED}, logins=("-900",), ssh_oom="-900")
        self.assertEqual((self.after, out.count("RESTARTED")), (["0"], 0), out)
        self.assertIn("fail=1", out)

    def test_a_restart_that_fails_is_said_and_the_logins_are_healed(self):
        out = self._run({"user-1000.slice": self.CAPPED}, logins=("-1000",), restart="exit 1")
        self.assertEqual(self.after, ["0"], out)
        self.assertNotIn("sshd restarted", out)
        self.assertIn("fail=1", out)

    def test_a_login_that_appears_during_the_restart_is_healed_too(self):
        late = 'echo 101 >> "$(find "$MG_CGROOT" -name cgroup.procs)"; mkdir "$MG_PROC/101"; ' \
               '(sleep 0.2; echo -1000 > "$MG_PROC/101/oom_score_adj") > /dev/null 2>&1 &'
        out = self._run({"user-1000.slice": self.CAPPED}, logins=("-1000",), restart=late)
        self.assertEqual(self.late, "0", out)
        self.assertIn("fail=0", out)

    def test_a_process_that_stays_protected_fails(self):
        """Something writes the value back after each healing: the last look has to see it (also as root, as in
        CI). It is written where the script pauses; a loop beside it was seen with the file just emptied."""
        out = self._run({"user-1000.slice": self.CAPPED}, logins=("-1000",),
                        restart='s=${0%/*}/sleep; printf "#!/bin/bash\\necho -1000 > %s\\n" "$MG_PROC/100/oom_score_adj" > "$s"; '
                                'chmod +x "$s"')
        self.assertEqual(self.after, ["-1000"], out)
        self.assertIn("ssh gives its logins an OOM protection", out)
        self.assertIn("fail=1", out)

    def test_a_healthy_box_keeps_its_listener(self):
        self.assertNotIn("RESTARTED", self._run({"user-1000.slice": self.CAPPED}, logins=("0", "100", "200")))

    def test_a_broken_sshd_config_never_restarts_and_fails(self):
        out = self._run({"user-1000.slice": self.CAPPED}, logins=("-1000",), sshd_ok=False)
        self.assertNotIn("RESTARTED", out)
        self.assertEqual(self.after, ["0"])          # the running ones are healed all the same
        self.assertIn("fail=1", out)


if __name__ == "__main__":
    unittest.main()
