"""#1348 (owner 4.12.2026, answer "1"): remoteos-mcp may read/write ONLY
pz-server's MCP config, through a forced-command key.

The wrapper ``remote_config_writer.py`` is run for real here (a copy whose
four path constants point into a temp dir): accepted argv shapes exec the
pinned fileops with the op words and stdin; every other shape exits 2 and
runs nothing, the source sent over ssh included. The root step 3d-rw is run
for real under a fake root (``stat``/``chown`` shimmed, the #1308 checks
otherwise unchanged).
"""
import hashlib
import json
import os
import pwd
import shlex
import subprocess
import sys
import tempfile
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)

import cli_account_bootstrap as bootstrap  # noqa: E402
import cli_account_policy as policy  # noqa: E402
import cli_account_remote_writer as rw  # noqa: E402

PATH = "~/.claude/mcp-configs/pz-server.mcp.json"
SRC = "import os; open(os.environ['MARK'], 'w').write('ran')"
ME = pwd.getpwuid(os.getuid()).pw_name

# A fake fileops: records argv + stdin, so a test sees exactly what ran.
FAKE_FILEOPS = '''import json, os, resource, sys
data = sys.stdin.buffer.read()
with open(os.environ["RECORD"], "w") as f:
    json.dump({"argv": sys.argv[1:], "stdin": len(data), "isolated": sys.flags.isolated,
               "as": resource.getrlimit(resource.RLIMIT_AS)[0],
               "fsize": resource.getrlimit(resource.RLIMIT_FSIZE)[0]}, f)
'''
LIMITS = {"as": 256 << 20, "fsize": 1 << 20}   # review round 2: what fileops may buffer / write


class _Wrapper:
    """A temp copy of the real wrapper with its constants redirected."""

    def __init__(self, tc, paths=(PATH,), conf_mode=0o644, conf_owner_root=True):
        self.dir = tempfile.mkdtemp()
        tc.addCleanup(subprocess.run, ["rm", "-rf", self.dir])
        self.home = os.path.join(self.dir, "home")
        os.makedirs(os.path.join(self.home, ".claude", "mcp-configs"))
        conf_dir = os.path.join(self.dir, "conf")
        os.makedirs(conf_dir)
        conf = os.path.join(conf_dir, ME)
        with open(conf, "w") as f:
            f.write("".join(p + "\n" for p in paths))
        os.chmod(conf, conf_mode)
        fake = os.path.join(self.dir, "fileops.py")
        with open(fake, "w") as f:
            f.write(FAKE_FILEOPS)
        with open(os.path.join(REPO, "remote_config_writer.py")) as f:
            src = f.read()
        for old, new in (('CONF_DIR = "/etc/airuleset/remote-writers"', "CONF_DIR = %r" % conf_dir),
                         ('FILEOPS = "/usr/local/lib/airuleset/remoteos-fileops.py"', "FILEOPS = %r" % fake),
                         ('PYTHON = "/usr/bin/python3"', "PYTHON = %r" % sys.executable),
                         ("return pwd.getpwuid(os.getuid()).pw_dir", "return %r" % self.home)):
            tc.assertEqual(src.count(old), 1, old)
            src = src.replace(old, new)
        # a test cannot chown: model "root" as our own uid, and "not root" as any
        # other uid (CI runs this suite AS root, where the real `!= 0` passes)
        tc.assertEqual(src.count("st.st_uid != 0"), 1)
        root_uid = os.getuid() if conf_owner_root else os.getuid() + 1
        src = src.replace("st.st_uid != 0", "st.st_uid != %d" % root_uid)
        self.path = os.path.join(self.dir, "wrapper.py")
        with open(self.path, "w") as f:
            f.write(src)
        self.record = os.path.join(self.dir, "record.json")
        self.mark = os.path.join(self.dir, "sent-source-ran")

    def run(self, command, account=ME, stdin=b"", extra=()):
        env = {"PATH": os.environ["PATH"], "RECORD": self.record, "MARK": self.mark}
        if command is not None:
            env["SSH_ORIGINAL_COMMAND"] = command
        return subprocess.run([sys.executable, "-I", self.path, account, *extra], input=stdin,
                              env=env, capture_output=True, timeout=30)

    def ran(self):
        if not os.path.exists(self.record):
            return None
        with open(self.record) as f:
            return json.load(f)


def _cmd(*op):
    return shlex.join(["python3", "-c", SRC, *op])


class TestWrapperAccepts(unittest.TestCase):

    def test_read_execs_the_pinned_fileops(self):
        w = _Wrapper(self)
        r = w.run(_cmd("read", PATH))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(w.ran(), {"argv": ["read", PATH], "stdin": 0, "isolated": 1, **LIMITS})
        self.assertFalse(os.path.exists(w.mark), "the source sent over ssh ran")

    def test_write_passes_stdin_through(self):
        w = _Wrapper(self)
        r = w.run(_cmd("write", PATH, "2026-12-04", "5"), stdin=b"hello")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(w.ran(), {"argv": ["write", PATH, "2026-12-04", "5"], "stdin": 5, "isolated": 1,
                                   **LIMITS})
        self.assertFalse(os.path.exists(w.mark))


class TestWrapperRefuses(unittest.TestCase):

    def _refused(self, command, **kw):
        w = _Wrapper(self, **{k: v for k, v in kw.items() if k != "account"})
        r = w.run(command, **({"account": kw["account"]} if "account" in kw else {}))
        self.assertEqual(r.returncode, 2, (command, r.stdout, r.stderr))
        self.assertIn(b"remote-config-writer: refused:", r.stderr)
        self.assertIsNone(w.ran(), command)
        self.assertFalse(os.path.exists(w.mark), command)
        return r

    def test_no_command_is_no_login(self):
        self._refused(None)

    def test_other_paths(self):
        for p in ("~/.claude/mcp-configs/pz_forecast.mcp.json", "~/.ssh/authorized_keys",
                  "~/.claude/mcp-configs/../../.ssh/authorized_keys",
                  "~/.claude/mcp-configs/./pz-server.mcp.json",
                  "/home/%s/.claude/mcp-configs/pz-server.mcp.json" % ME, PATH + " ", "~" + PATH):
            self._refused(_cmd("read", p))
            self._refused(_cmd("write", p, "2026-12-04", "1"))

    def test_extra_or_missing_args(self):
        for c in (_cmd("read", PATH, "x"), _cmd("read"), _cmd("write", PATH, "2026-12-04"),
                  _cmd("write", PATH, "2026-12-04", "1", "x"), _cmd("write", PATH)):
            self._refused(c)

    def test_bad_tag_or_length(self):
        for tag, n in (("2026-1-04", "1"), ("2026-12-04x", "1"), ("../x", "1"),
                       ("٢٠٢٦-12-04", "1"), ("2026-12-04", "-1"),
                       ("2026-12-04", "1e3"), ("2026-12-04", "12345678901"), ("2026-12-04", ""),
                       ("2026-12-04", str((1 << 20) + 1))):   # review round 1: the size cap
            self._refused(_cmd("write", PATH, tag, n))

    def test_other_interpreters_ops_and_shells(self):
        for c in (shlex.join(["python3", "-I", "-c", SRC, "read", PATH]),
                  shlex.join(["/usr/bin/python3", "-c", SRC, "read", PATH]),
                  shlex.join(["python3", SRC, "read", PATH]),
                  shlex.join(["sh", "-c", "cat " + PATH]),
                  "cat ~/.ssh/authorized_keys",
                  _cmd("scan", "--sessions"), _cmd("list"),
                  _cmd("read", PATH) + "; touch /tmp/x",
                  "python3 -c 'unterminated read " + PATH):
            self._refused(c)

    def test_wrong_account_arg(self):
        w = _Wrapper(self)
        conf_dir = os.path.join(w.dir, "conf")
        with open(os.path.join(conf_dir, "pz-server-other"), "w") as f:
            f.write(PATH + "\n")   # declared for that account, but we are not it
        r = w.run(_cmd("read", PATH), account="pz-server-other")
        self.assertEqual(r.returncode, 2)
        self.assertIn(b"declared for pz-server-other", r.stderr)
        self.assertIsNone(w.ran())

    def test_conf_writable_by_others_or_not_root(self):
        self._refused(_cmd("read", PATH), conf_mode=0o666)
        self._refused(_cmd("read", PATH), conf_mode=0o664)   # group-writable alone
        self._refused(_cmd("read", PATH), conf_owner_root=False)

    def test_an_extra_wrapper_arg(self):
        w = _Wrapper(self)
        r = w.run(_cmd("read", PATH), extra=("x",))
        self.assertEqual(r.returncode, 2)
        self.assertIsNone(w.ran())

    def test_failures_exit_2_without_a_traceback(self):
        # review round 1: a missing fileops (OSError from execv) and an
        # unreadable conf are refusals too, never a traceback to the client
        w2 = _Wrapper(self)
        with open(w2.path) as f:
            src = f.read()
        with open(w2.path, "w") as f:
            f.write(src.replace("PYTHON = %r" % sys.executable, "PYTHON = %r" % os.path.join(w2.dir, "nope")))
        r = w2.run(_cmd("read", PATH))
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn(b"refused: FileNotFoundError", r.stderr)
        self.assertNotIn(b"Traceback", r.stderr)
        conf = os.path.join(w2.dir, "conf", ME)
        with open(conf, "wb") as f:
            f.write(b"\xff\xfe\n")
        r = w2.run(_cmd("read", PATH))
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertNotIn(b"Traceback", r.stderr)

    def test_symlink_on_the_way(self):
        w = _Wrapper(self)
        target = os.path.join(w.dir, "elsewhere")
        open(target, "w").close()
        os.symlink(target, os.path.join(w.home, ".claude", "mcp-configs", "pz-server.mcp.json"))
        r = w.run(_cmd("read", PATH))
        self.assertEqual(r.returncode, 2)
        self.assertIn(b"symlink", r.stderr)
        self.assertIsNone(w.ran())


class TestRealFileops(unittest.TestCase):
    """The pinned fileops as the wrapper execs it: `python3 -I <file> read P`."""

    def test_pin_holds(self):
        with open(rw.FILEOPS_SOURCE, "rb") as f:
            self.assertEqual(hashlib.sha256(f.read()).hexdigest(), rw.FILEOPS_SHA256)
        self.assertEqual(rw.FILEOPS_SHA256,
                         "3c3af914ab7b651af3e7d82768ef274a3fb4dc7d3d31dc4959f26d9c0898c3eb")

    def test_argv_contract(self):
        d = tempfile.mkdtemp()
        self.addCleanup(subprocess.run, ["rm", "-rf", d])
        p = os.path.join(d, "c.mcp.json")
        w = subprocess.run([sys.executable, "-I", rw.FILEOPS_SOURCE, "write", p, "2026-12-04", "2"],
                           input=b"{}", capture_output=True, timeout=30)
        self.assertEqual(w.returncode, 0, w.stderr)
        self.assertEqual(oct(os.stat(p).st_mode & 0o777), "0o600")
        r = subprocess.run([sys.executable, "-I", rw.FILEOPS_SOURCE, "read", p],
                           capture_output=True, timeout=30)
        self.assertEqual((r.returncode, r.stdout), (0, b"{}"))
        short = subprocess.run([sys.executable, "-I", rw.FILEOPS_SOURCE, "write", p, "2026-12-04", "9"],
                               input=b"{}", capture_output=True, timeout=30)
        self.assertEqual(short.returncode, 5)


class TestDeclaration(unittest.TestCase):

    def test_pz_server_declares_exactly_the_remoteos_key(self):
        spec = bootstrap.account_spec("pz-server")
        self.assertEqual(spec["remote_writers"], [{"key": policy.REMOTEOS_GATEWAY_DEV1_KEY, "path": PATH}])
        fp = subprocess.run(["ssh-keygen", "-lf", "-"], input=policy.REMOTEOS_GATEWAY_DEV1_KEY.encode(),
                            capture_output=True, timeout=30)
        self.assertIn(b"SHA256:h02ufst0/ZEJGiLqbpsqz9poUx0ALnHtK+N3nMBujhM", fp.stdout, fp.stderr)

    def test_only_pz_server_has_a_writer(self):
        self.assertEqual([a for a, s in bootstrap.SERVICE_ACCOUNTS.items() if s.get("remote_writers")],
                         ["pz-server"])

    def test_the_key_line_is_restricted_without_pty(self):
        lines = [k for k in bootstrap.desired_keys_for_service_account("pz-server")
                 if policy.REMOTEOS_GATEWAY_DEV1_KEY.split()[1] in k]
        self.assertEqual(lines, ['restrict,command="/usr/local/lib/airuleset/remote-config-writer pz-server" '
                                 + policy.REMOTEOS_GATEWAY_DEV1_KEY])
        for a in bootstrap.SERVICE_ACCOUNTS:
            if a != "pz-server" and bootstrap.account_spec(a)["host"] != "controller":
                self.assertFalse([k for k in bootstrap.desired_keys_for_service_account(a)
                                  if "remote-config-writer" in k], a)

    def _errs(self, writers):
        return policy.validate_remote_writers({"remote_writers": writers})

    def test_validation(self):
        good = {"key": policy.REMOTEOS_GATEWAY_DEV1_KEY, "path": PATH}
        self.assertEqual(self._errs([good]), [])
        self.assertTrue(self._errs([]))
        self.assertTrue(self._errs("x"))
        self.assertTrue(self._errs([dict(good, extra=1)]))
        self.assertTrue(self._errs([good, good]))
        for path in ("~/.ssh/authorized_keys", "~/.claude/mcp-configs/../x.mcp.json",
                     "~/.claude/mcp-configs/.x.mcp.json", "/home/x/.claude/mcp-configs/a.mcp.json",
                     "~/.claude/mcp-configs/a b.mcp.json", "~/.claude/mcp-configs/a.json"):
            self.assertTrue(self._errs([dict(good, path=path)]), path)
        for key in ('command="x" ' + good["key"], good["key"] + ' "q"', "ssh-rsa AAAAB3Nza x",
                    good["key"].replace("ssh-ed25519 ", "ssh-ed25519  ")):
            self.assertTrue(self._errs([dict(good, key=key)]), key)
        import cli_webterm_only
        push = "ssh-ed25519 %s copy" % cli_webterm_only.FLEET_PUSH_PUBKEYS[0].split()[1]
        self.assertIn("already on the account", " ".join(self._errs([dict(good, key=push)])))

    def test_unknown_account_key_is_still_refused_elsewhere(self):
        raw = dict(bootstrap.SERVICE_ACCOUNTS["sn-david"], remote_writers=[{"key": "x", "path": PATH}])
        self.assertTrue([e for e in bootstrap.validate_account("sn-david", raw) if "remote_writers" in e])


class TestRootStep(unittest.TestCase):
    """Run the rendered 3d-rw under a fake root."""

    def _run(self, account="pz-server", tamper=None, pre=""):
        root = tempfile.mkdtemp()
        self.addCleanup(subprocess.run, ["rm", "-rf", root])
        step = rw.render_step(account, bootstrap.account_spec(account), ["pz-server"], root=root)
        if tamper:
            step = tamper(step, root)
        shim = ("chown() { :; }\n"
                'stat() { local p="${@: -1}" m; m=$(command stat -L -c %%A "$p") || return 1;'
                ' case "$p" in %s*) echo "root $m" ;; *) echo "root drwxr-xr-x" ;; esac; }\n' % root)
        r = subprocess.run(["bash", "-c", "set -euo pipefail\nACCOUNT=%s\n%s%s%s" % (account, shim, pre % {"root": root}, step)],
                           capture_output=True, text=True, timeout=60)
        return root, r

    def test_installs_the_three_files(self):
        root, r = self._run()
        self.assertEqual(r.returncode, 0, r.stderr)
        with open(root + rw.FILEOPS_PATH, "rb") as f:
            self.assertEqual(hashlib.sha256(f.read()).hexdigest(), rw.FILEOPS_SHA256)
        with open(root + rw.WRAPPER_PATH) as f, open(rw.WRAPPER_SOURCE) as g:
            self.assertEqual(f.read(), g.read())
        self.assertEqual(oct(os.stat(root + rw.WRAPPER_PATH).st_mode & 0o777), "0o755")
        self.assertEqual(oct(os.stat(root + rw.FILEOPS_PATH).st_mode & 0o777), "0o644")
        with open(root + rw.CONF_DIR + "/pz-server") as f:
            self.assertEqual(f.read(), PATH + "\n")

    def test_a_wrong_sha_installs_nothing(self):
        root, r = self._run(tamper=lambda s, _r: s.replace(rw.FILEOPS_SHA256, "0" * 64, 1))
        self.assertEqual(r.returncode, 1)
        self.assertIn("sha256 mismatch", r.stderr)
        self.assertFalse(os.path.exists(root + rw.FILEOPS_PATH))

    def test_a_writable_ancestor_fails(self):
        _root, r = self._run(pre='mkdir -p "%(root)s/usr/local/lib/airuleset"; '
                                 'chmod 0777 "%(root)s/usr/local/lib/airuleset"\n')
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("not root-owned", r.stderr)
        # the directories are checked BEFORE anything is installed in them
        self.assertFalse(os.path.exists(_root + rw.FILEOPS_PATH))
        self.assertFalse(os.path.exists(_root + rw.WRAPPER_PATH))

    def test_a_symlinked_file_fails(self):
        def swap(step, root):
            w = root + rw.WRAPPER_PATH
            head, tail = step.rsplit("for P in ", 1)   # the post-install file check
            return head + 'mv "%s" "%s.real"; ln -s "%s.real" "%s"\nfor P in ' % (w, w, w, w) + tail
        _root, r = self._run(tamper=swap)
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("is a symlink", r.stderr)

    def test_retired_conf_is_removed_and_none_declared_is_quiet(self):
        pre = ('mkdir -p "%(root)s/etc/airuleset/remote-writers"; '
               'echo x > "%(root)s/etc/airuleset/remote-writers/pz-forecast"\n')
        root, r = self._run(account="sn-david", pre=pre)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("removed retired pz-forecast", r.stdout)
        self.assertIn("none declared", r.stdout)
        self.assertFalse(os.path.exists(root + rw.CONF_DIR + "/pz-forecast"))
        self.assertFalse(os.path.exists(root + rw.WRAPPER_PATH))

    def test_a_symlink_in_the_conf_dir_is_kept(self):
        pre = ('mkdir -p "%(root)s/etc/airuleset/remote-writers"; echo x > "%(root)s/target"; '
               'ln -s "%(root)s/target" "%(root)s/etc/airuleset/remote-writers/other"\n')
        root, r = self._run(account="sn-david", pre=pre)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(os.path.islink(root + rw.CONF_DIR + "/other"))

    def test_every_root_script_fits_one_ssh_argument(self):
        # review round 1: --apply sends `bash -c <quoted>` as ONE argument
        import cli_account_root_apply as apply
        route = {"identity": "~/.ssh/x", "user": "root", "host": "h", "sudo": True}
        for a in bootstrap.SERVICE_ACCOUNTS:
            self.assertEqual(bootstrap.validate_account(a, bootstrap.SERVICE_ACCOUNTS[a]), [], a)
            remote = apply._ssh_argv(route, bootstrap.render_root_bootstrap(a))[-1]
            self.assertLess(len(remote.encode()), 131072, a)

    def test_the_bootstrap_carries_the_step_before_the_keys(self):
        s = bootstrap.render_root_bootstrap("pz-server")
        self.assertLess(s.index("# 3d-rw."), s.index("# 5. authorized_keys"))
        self.assertIn("RW_KEEP=' pz-server '", s)


if __name__ == "__main__":
    unittest.main()
