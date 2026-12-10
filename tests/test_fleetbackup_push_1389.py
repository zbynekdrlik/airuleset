"""#1389 — the root push leg against stub system tools (never root, never a
real account). Split out of test_fleetbackup_tenant_1389.py (size cap)."""
import os
import stat
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import cli_resource_guards_fleetbackup as fbm  # noqa: E402
from test_fleetbackup_tenant_1389 import FB, write_exe  # noqa: E402


def _push_world(td, passwd_line=None, sudo_l=None, old_script=False, cleanup_rc=0,
                marker=True):
    """Stub system tools for the push leg; returns (script, env, paths)."""
    bindir = os.path.join(td, "bin")
    os.makedirs(bindir)
    log = os.path.join(td, "log")
    home = os.path.join(td, "fbhome")
    root = os.path.join(td, "home")
    for u in ("david3", "miva1", "ghalarm", "simap1", "sysacct"):
        os.makedirs(os.path.join(root, u, ".claude"))
        if u != "ghalarm" and marker:
            with open(os.path.join(root, u, ".claude", "airuleset-box-class"), "w") as f:
                f.write("shared-stream\n")
    sig = "%s:x:999:999::%s:/bin/sh" % (FB, home)
    pw = os.path.join(td, "passwd")
    with open(pw, "w") as f:
        f.write("" if passwd_line == "" else (passwd_line or sig) + "\n")
        for i, u in enumerate(("david3", "miva1", "ghalarm", "simap1", "sysacct")):
            f.write("%s:x:%d:%d::%s/%s:/bin/bash\n" % (u, 1001 + i, 1001 + i, root, u))
    shadow = os.path.join(td, "shadow")
    with open(shadow, "w") as f:
        f.write("%s:!:1:0:99999:7::2:\n" % FB)
    write_exe(os.path.join(bindir, "getent"),
              'db=%s; [ "$1" = shadow ] && db=%s\ngrep "^$2:" "$db" || exit 2' % (pw, shadow))
    write_exe(os.path.join(bindir, "useradd"), 'echo "useradd $*" >> %s; echo %r >> %s'
              % (log, sig, pw))
    write_exe(os.path.join(bindir, "passwd"), 'echo "$2 L 01/01/2026"')
    write_exe(os.path.join(bindir, "id"), 'case "$1 $2" in "-u %s") echo 999 ;; "-u sysacct") echo 998 ;;'
              ' "-u "*) echo 1001 ;; *) exec /usr/bin/id "$@" ;; esac' % FB)
    # visudo: CI's container has no sudo package (installing it would flip every
    # `sudo -n` probe in the suite); the rule's text is pinned instead, and the
    # box runs the real `visudo -cf` before the install
    write_exe(os.path.join(bindir, "visudo"), 'echo "visudo $*" >> %s; exit "${FBT_VISUDO_RC:-0}"' % log)
    write_exe(os.path.join(bindir, "systemctl"), 'echo "systemctl $*" >> %s\n'
              '[ "$1" != show ] || echo "${FBT_ACTIVE:-inactive}"\n'
              '[ "$1" != stop ] || exit "${FBT_STOP_RC:-0}"' % log)
    for tool in ("usermod", "chage", "chown"):
        write_exe(os.path.join(bindir, tool), 'echo "%s $*" >> %s' % (tool, log))
    # install: honours -m (a umask-077 runner would hide a wrong mode otherwise)
    write_exe(os.path.join(bindir, "install"), 'echo "install $*" >> %s; m=""\n'
              'while [ "$#" -gt 1 ]; do case "$1" in -m) m=$2; shift 2 ;; *) shift ;; esac; done\n'
              'mkdir -p "$1"; [ -z "$m" ] || chmod "$m" "$1"' % log)
    write_exe(os.path.join(bindir, "stat"), 'if [ "$1 $2" = "-L -c" ]; then echo "root -rwxr-xr-x"; '
              'else exec /usr/bin/stat "$@"; fi')
    write_exe(os.path.join(bindir, "sudo"), 'echo "sudo $*" >> %s\ncat %s 2>/dev/null; exit 1'
              % (log, os.path.join(td, "sudo-l")))
    write_exe(os.path.join(bindir, "rsync"), 'echo "rsync $*" >> %s\n'
              'case "$*" in *" x:./") exit "${FBT_LIST_RC:-0}" ;; esac\nexit "${FBT_PULL_RC:-0}"' % log)
    write_exe(os.path.join(bindir, "runuser"), 'echo "runuser $*" >> %s\n'
              'case "$*" in *"${FBT_RUNUSER_FAIL:-@none@}"*) exit 1 ;; esac' % log)
    py = os.path.join(td, "py")
    write_exe(py, 'echo "cleanup $*" >> %s; exit %d' % (log, cleanup_rc))
    rr = os.path.join(td, "rrsync")
    write_exe(rr, "exit 0")
    wr = os.path.join(td, "wrapper")
    write_exe(wr, "exit 0")
    cl = os.path.join(td, "cleanup.py")
    write_exe(cl, "exit 0")
    cf = os.path.join(td, "confine.py")
    write_exe(cf, "exit 0")
    old = os.path.join(td, "old-acl.sh")
    if old_script:
        write_exe(old, "exit 0")
    sudoers = os.path.join(td, "sudoers.d", "60-fb")
    os.makedirs(os.path.dirname(sudoers))
    if sudo_l is None:
        sudo_l = ("User %s may run the following commands on box:\n"
                  "    (david3, miva1) NOPASSWD: /bin/sh %s\n" % (FB, wr))
    with open(os.path.join(td, "sudo-l"), "w") as f:
        f.write(sudo_l)
    block = fbm.render_fleetbackup_push_block(
        wrapper=wr, cleanup=cl, confine=cf, user=FB, home=home, rrsync=rr, root=root, python=py,
        sudoers=sudoers, old_script=old, old_lock=os.path.join(td, "old.lock"),
        paused=("simap1",))
    script = os.path.join(td, "push.sh")
    with open(script, "w") as f:
        f.write("set -euo pipefail\n" + block + "\n"
                'echo after > %s\n' % os.path.join(td, "after") + fbm.FLEETBACKUP_DEFERRED_EXIT + "\n")
    env = dict(os.environ, PATH=bindir + ":" + os.environ.get("PATH", ""))
    return script, env, {"log": log, "home": home, "sudoers": sudoers, "after": os.path.join(td, "after"),
                         "old": old, "wrapper": wr}


def _push(script, env):
    return subprocess.run(["bash", script], env=env, capture_output=True, text=True, timeout=60)


def _lines(p):
    return open(p["log"]).read().splitlines() if os.path.exists(p["log"]) else []


class TestPushLeg(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.addCleanup(self._td.cleanup)
        self.td = self._td.name

    def test_a_fresh_box_gets_the_account_the_key_and_one_sudo_rule(self):
        script, env, p = _push_world(self.td, passwd_line="")
        r = _push(script, env)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        log = _lines(p)
        self.assertIn("useradd --system --home-dir %s --no-create-home --shell /bin/sh "
                      "--comment %s %s" % (p["home"], fbm.FLEETBACKUP_GECOS, FB), log)
        with open(os.path.join(p["home"], ".ssh", "authorized_keys")) as f:
            self.assertEqual(f.read(), fbm.authorized_key_line(p["wrapper"]) + "\n")
        self.assertNotIn("expiry-time", fbm.authorized_key_line())
        with open(p["sudoers"]) as f:
            rule = f.read()
        self.assertIn('Defaults:%s env_keep += "SSH_ORIGINAL_COMMAND"\n' % FB, rule)
        self.assertIn("%s ALL=(david3,miva1) NOPASSWD: /bin/sh %s\n" % (FB, p["wrapper"]), rule)
        self.assertEqual(rule.count("\n"), 3)
        self.assertTrue([ln for ln in log if ln.startswith("visudo -cf ")])
        self.assertEqual(stat.S_IMODE(os.stat(p["sudoers"]).st_mode), 0o440)
        self.assertIn("cleanup -I -S %s/cleanup.py %s/home 999 %s/acl-cleaned %d"
                      % (self.td, self.td, p["home"], fbm.FLEETBACKUP_CLEANUP_BUDGET_S), log)
        self.assertEqual(sorted(os.listdir(os.path.join(p["home"], "accounts"))),
                         ["david3", "ghalarm", "miva1", "simap1", "sysacct"])  # the /home names
        self.assertIn("runuser -u %s -- %s -I -S %s/confine.py %s/empty -- /bin/true"
                      % (FB, os.path.join(self.td, "py"), self.td, p["home"]), log)
        self.assertIn("runuser -u %s -- sudo -n -l -u david3 /bin/sh %s" % (FB, p["wrapper"]), log)
        self.assertEqual(stat.S_IMODE(os.stat(os.path.join(p["home"], "acl-cleaned")).st_mode), 0o700)
        self.assertIn("sudo rule for david3,miva1 account(s)", r.stdout)
        self.assertIn("probes ok", r.stdout)
        self.assertTrue(os.path.isdir(os.path.join(p["home"], "empty")))

    def test_a_rule_visudo_refuses_is_never_installed(self):
        script, env, p = _push_world(self.td)
        r = _push(script, dict(env, FBT_VISUDO_RC="1"))
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("failed visudo", r.stderr)
        self.assertFalse(os.path.exists(p["sudoers"]))
        self.assertEqual(os.listdir(os.path.dirname(p["sudoers"])), [])

    def test_paused_unmarked_and_odd_accounts_get_no_rule(self):
        script, env, p = _push_world(self.td)
        _push(script, env)
        with open(p["sudoers"]) as f:
            rule = f.read()
        self.assertNotIn("simap1", rule)                       # paused (#851)
        self.assertNotIn("ghalarm", rule)                      # no shared-stream marker
        self.assertNotIn("sysacct", rule)                      # a system uid

    def test_the_account_list_follows_home(self):
        """Review round 2: the listing keeps the names the /home listing gave
        (a paused or unmarked account missing there reads as gone to the consumer)."""
        script, env, p = _push_world(self.td)
        os.makedirs(os.path.join(p["home"], "accounts", "gone"))
        r = _push(script, env)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        accounts = os.path.join(p["home"], "accounts")
        self.assertEqual(sorted(os.listdir(accounts)), ["david3", "ghalarm", "miva1", "simap1", "sysacct"])
        os.rename(os.path.join(accounts, "david3"), os.path.join(accounts, "old"))
        with open(os.path.join(accounts, "old", "planted"), "w") as f:
            f.write("x")                                       # never served: refuse, never delete
        r = _push(script, env)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertTrue(os.path.exists(os.path.join(accounts, "old", "planted")))

    def test_no_pullable_account_means_no_rule(self):
        script, env, p = _push_world(self.td, marker=False,
                                     sudo_l="User %s is not allowed to run sudo on box.\n" % FB)
        open(p["sudoers"], "w").close()
        r = _push(script, env)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertFalse(os.path.exists(p["sudoers"]))
        self.assertEqual([ln for ln in _lines(p) if ln.startswith("rsync")
                          and not ln.endswith(" x:./")], [])            # the listing probe only

    def test_any_other_sudo_rule_fails_the_leg(self):
        for rules in ("    (david3, miva1) NOPASSWD: /bin/sh {w}\n    (ALL) NOPASSWD: ALL\n",
                      "    (david3, miva1) NOPASSWD: /bin/sh {w}\n    (root) NOPASSWD: /bin/sh /tmp/x\n",
                      "    (david3, miva1) NOPASSWD: ALL\n",
                      "    (david3) NOPASSWD: /bin/sh {w}\n",
                      "    (david3, miva1, root) NOPASSWD: /bin/sh {w}\n",
                      "    (david3, miva1) NOPASSWD: /bin/sh /tmp/{w}\n"):
            with tempfile.TemporaryDirectory() as td:
                script, env, p = _push_world(td, sudo_l=(
                    "User %s may run the following commands on box:\n" % FB
                    + rules.format(w=os.path.join(td, "wrapper"))))
                r = _push(script, env)
                self.assertEqual(r.returncode, 1, rules)
                self.assertIn("must show exactly the wrapper rule", r.stderr)
                self.assertTrue(os.path.exists(p["after"]), "a later guard step was skipped")

    def test_the_migration_stops_the_old_refresh_and_lifts_our_withdrawal(self):
        script, env, p = _push_world(self.td, old_script=True)
        os.makedirs(p["home"])
        open(os.path.join(p["home"], ".airuleset-withdrawn"), "w").close()
        r = _push(script, dict(env, FBT_ACTIVE="activating"))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        log = _lines(p)
        self.assertIn("systemctl stop %s" % fbm.FLEETBACKUP_OLD_UNIT, log)
        self.assertIn("timeout 30 systemctl stop", fbm.render_fleetbackup_push_block(paused=()))
        self.assertFalse(os.path.exists(p["old"]))
        self.assertIn("chage -E -1 %s" % FB, log)
        self.assertFalse(os.path.exists(os.path.join(p["home"], ".airuleset-withdrawn")))
        r = _push(script, env)                                 # the next push: nothing to retire
        self.assertEqual(_lines(p).count("systemctl stop %s" % fbm.FLEETBACKUP_OLD_UNIT), 1)

    def test_a_refresh_that_cannot_be_stopped_fails_and_is_retried(self):
        """Review round 3: a still-running old refresh would write its expiring
        key and re-add ACLs after the cleanup marked the home done."""
        script, env, p = _push_world(self.td, old_script=True)
        r = _push(script, dict(env, FBT_ACTIVE="activating", FBT_STOP_RC="124"))
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("could not stop", r.stderr)
        self.assertTrue(os.path.exists(p["old"]), "kept: the next push retries")
        self.assertFalse([ln for ln in _lines(p) if ln.startswith("cleanup ")])

    def test_an_idle_quota_unit_is_never_stopped(self):
        script, env, p = _push_world(self.td, old_script=True)
        r = _push(script, env)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertFalse([ln for ln in _lines(p) if ln.startswith("systemctl stop")])
        self.assertFalse(os.path.exists(p["old"]))

    def test_an_admin_expiry_is_never_lifted(self):
        script, env, p = _push_world(self.td)
        r = _push(script, env)                                 # no marker of ours
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertFalse([ln for ln in _lines(p) if ln.startswith("chage")])

    def test_a_foreign_account_is_never_adopted(self):
        script, env, p = _push_world(self.td, passwd_line="%s:x:1003:1003::/home/x:/bin/bash" % FB)
        r = _push(script, env)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("not airuleset's", r.stderr)
        self.assertFalse(os.path.exists(p["sudoers"]))

    def test_a_cleanup_timeout_warns_and_a_cleanup_failure_fails(self):
        script, env, p = _push_world(self.td, cleanup_rc=124)
        r = _push(script, env)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("the next push walks the unfinished homes", r.stderr)
        with tempfile.TemporaryDirectory() as td:
            script, env, p = _push_world(td, cleanup_rc=1)
            r = _push(script, env)
            self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
            self.assertIn("ACL cleanup failed", r.stderr)

    def test_a_box_level_probe_fails_the_leg(self):
        for env_extra, why in (({"FBT_LIST_RC": "12"}, "account listing failed"),
                               ({"FBT_RUNUSER_FAIL": "/bin/true"}, "cannot be confined"),
                               ({"FBT_RUNUSER_FAIL": "sudo -n -l -u"}, "sudo does not let")):
            with tempfile.TemporaryDirectory() as td:
                script, env, p = _push_world(td)
                r = _push(script, dict(env, **env_extra))
                self.assertEqual(r.returncode, 1, (env_extra, r.stdout + r.stderr))
                self.assertIn(why, r.stderr)

    def test_an_accounts_own_tree_never_fails_the_leg(self):
        """Review round 2: a pull through an account depends on its own tree
        (a symlink, mode 000): a warning, never a failed push."""
        script, env, p = _push_world(self.td)
        r = _push(script, dict(env, FBT_PULL_RC="12"))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("probe: a pull as david3 ended rc=12", r.stderr)

    def test_a_non_empty_empty_dir_or_a_second_key_file_fails(self):
        script, env, p = _push_world(self.td)
        os.makedirs(os.path.join(p["home"], "empty", "x"))
        r = _push(script, env)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("must stay empty", r.stderr)
        with tempfile.TemporaryDirectory() as td:
            script, env, p = _push_world(td)
            os.makedirs(os.path.join(p["home"], ".ssh"))
            open(os.path.join(p["home"], ".ssh", "authorized_keys2"), "w").close()
            r = _push(script, env)
            self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
            self.assertIn("authorized_keys2", r.stderr)

    def test_a_writable_wrapper_path_changes_nothing(self):
        script, env, p = _push_world(self.td, passwd_line="")
        write_exe(os.path.join(self.td, "bin", "stat"), 'echo "airuleset -rwxrwxrwx"')
        r = _push(script, env)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertEqual(_lines(p), [])
        self.assertTrue(os.path.exists(p["after"]))


if __name__ == "__main__":
    unittest.main()
