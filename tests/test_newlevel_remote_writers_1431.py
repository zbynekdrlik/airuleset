"""#1431 Part B: remoteos-mcp@dev1's gateway key writes newlevel's own MCP
configs on dev1 and dev2 through the #1348 forced-command writer.

newlevel is not a SERVICE_ACCOUNTS declaration, so a separate table
(``cli_account_policy.NEWLEVEL_REMOTE_WRITERS``) feeds the same validator and
renderer, and a third non-fatal root leg in ``airuleset.py push``
(``cli_newlevel_writer.provision_root``) installs it as root (``sudo -n bash -s``
as newlevel on the ``DISK_GUARD_ROOT_HOSTS`` workstations). The rendered bash
runs here for real under a scratch root (stat/chown/install/id shimmed, root=
on target paths only).

Trap 4 (design comment): step 3d-rw removes the ``remote-writers`` file of every
account not on its keep-list, so a dev1 project bootstrap would delete newlevel's
file and the newlevel leg would delete the projects' files. Both orders are
locked below.
"""
import inspect
import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)

import cli_account_bootstrap as bootstrap  # noqa: E402
import cli_account_policy as policy  # noqa: E402
import cli_account_remote_writer as rw  # noqa: E402
import cli_fleet  # noqa: E402
import cli_newlevel_writer as nw  # noqa: E402
import cli_remote  # noqa: E402

KEY = ("ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIGqmyWPMI9Ie0qX54VTPz73KoZZ7cNTPwQr7ulIHZHCD "
       "remoteos-gateway-remoteos-mcp@dev1")
BLOB = KEY.split()[1]
LINE = 'restrict,command="/usr/local/lib/airuleset/remote-config-writer newlevel" ' + KEY
EXPECTED = {
    "dev1": ["camera-box", "pz_forecast", "voiceagent", "davinci-resolve"],
    "dev2": ["codex-bridge", "presenter", "tuke"],   # resolume has its own account (#1187)
}
OWNER = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIDXysBDPzwyPUO+7hs4u0P/0Ef0kx4MEd+uenFPTjgnk owner"


def _shim(root):
    return ("chown() { :; }\n"
            "id() { echo newlevel; }\n"
            'install() { local a=(); while [ $# -gt 0 ]; do case "$1" in -o|-g) shift 2 ;;'
            ' *) a+=("$1"); shift ;; esac; done; command install "${a[@]}"; }\n'
            'stat() { local p="${@: -1}" m; m=$(command stat -L -c %%A "$p") || return 1;'
            ' case "$p" in %s*) echo "root $m" ;; *) echo "root drwxr-xr-x" ;; esac; }\n' % root)


def _bash(root, script):
    return subprocess.run(["bash", "-c", _shim(root) + script],
                          capture_output=True, text=True, timeout=60)


def _scratch(tc):
    root = tempfile.mkdtemp()
    tc.addCleanup(subprocess.run, ["rm", "-rf", root])
    os.makedirs(root + "/home/newlevel/.ssh")
    return root


class TestTable(unittest.TestCase):

    def test_exact_targets_with_the_gateway_key(self):
        self.assertEqual(sorted(policy.NEWLEVEL_REMOTE_WRITERS), ["dev1", "dev2"])
        for host, names in EXPECTED.items():
            self.assertEqual(policy.NEWLEVEL_REMOTE_WRITERS[host],
                             [{"key": KEY, "path": "~/.claude/mcp-configs/%s.mcp.json" % n}
                              for n in names], host)
        self.assertEqual(policy.REMOTEOS_GATEWAY_KEY, KEY)

    def test_each_host_validates(self):
        for host, writers in policy.NEWLEVEL_REMOTE_WRITERS.items():
            self.assertEqual(policy.validate_remote_writers({"remote_writers": writers}), [], host)

    def test_one_key_several_paths_but_never_a_second_key_text(self):
        a, b = ("~/.claude/mcp-configs/%s.mcp.json" % n for n in ("a", "b"))
        self.assertEqual(policy.validate_remote_writers({"remote_writers": [
            {"key": KEY, "path": a}, {"key": KEY, "path": b}]}), [])
        self.assertTrue(policy.validate_remote_writers({"remote_writers": [
            {"key": KEY, "path": a}, {"key": KEY.rsplit(" ", 1)[0] + " other", "path": b}]}))

    def test_underscore_name_is_a_valid_path(self):
        self.assertTrue(rw.PATH_RE.fullmatch("~/.claude/mcp-configs/pz_forecast.mcp.json"))

    def test_key_line_is_the_restricted_newlevel_line(self):
        self.assertEqual(rw.key_lines("newlevel", nw.writer_spec("dev1")), [LINE])


class TestKeepList(unittest.TestCase):

    def test_keep_adds_newlevel_only_on_table_hosts(self):
        self.assertEqual(rw.keep_accounts("dev1", ["fohmixer"]), ["fohmixer", "newlevel"])
        self.assertEqual(rw.keep_accounts("dev2", []), ["newlevel"])
        self.assertEqual(rw.keep_accounts("subdev", ["pz-server"]), ["pz-server"])

    def test_bootstrap_keeps_newlevel_on_dev1_not_on_subdev(self):
        dev1 = bootstrap.render_root_bootstrap("fohmixer")
        keep = [ln for ln in dev1.splitlines() if ln.startswith("RW_KEEP=")]
        self.assertEqual(len(keep), 1)
        self.assertIn(" newlevel ", keep[0])
        self.assertIn(" fohmixer ", keep[0])
        sub = [ln for ln in bootstrap.render_root_bootstrap("pz-server").splitlines()
               if ln.startswith("RW_KEEP=")]
        self.assertNotIn("newlevel", sub[0])

    def test_leg_keeps_every_project_writer_of_its_host(self):
        dev1 = sorted(a for a in bootstrap.SERVICE_ACCOUNTS
                      if bootstrap.account_spec(a)["host"] == "dev1"
                      and bootstrap.account_spec(a).get("remote_writers"))
        self.assertIn("fohmixer", dev1)
        self.assertEqual(nw.keep_accounts("dev1"), sorted(dev1 + ["newlevel"]))

    def _project_step(self, root):
        spec = bootstrap.account_spec("fohmixer")
        keep = rw.keep_accounts("dev1", [a for a in bootstrap.SERVICE_ACCOUNTS
                                         if bootstrap.account_spec(a)["host"] == "dev1"
                                         and bootstrap.account_spec(a).get("remote_writers")])
        return "set -euo pipefail\nACCOUNT=fohmixer\n" + rw.render_step("fohmixer", spec, keep, root=root)

    def test_order_leg_then_project_bootstrap(self):
        root = _scratch(self)
        r = _bash(root, nw.render_script("dev1", root=root))
        self.assertEqual(r.returncode, 0, r.stderr)
        r = _bash(root, self._project_step(root))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(os.path.isfile(root + rw.CONF_DIR + "/newlevel"))
        self.assertTrue(os.path.isfile(root + rw.CONF_DIR + "/fohmixer"))

    def test_order_project_bootstrap_then_leg(self):
        root = _scratch(self)
        r = _bash(root, self._project_step(root))
        self.assertEqual(r.returncode, 0, r.stderr)
        with open(root + rw.CONF_DIR + "/retired-acct", "w") as f:
            f.write("~/.claude/mcp-configs/x.mcp.json\n")
        r = _bash(root, nw.render_script("dev1", root=root))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(os.path.isfile(root + rw.CONF_DIR + "/fohmixer"))
        self.assertFalse(os.path.exists(root + rw.CONF_DIR + "/retired-acct"))
        with open(root + rw.CONF_DIR + "/newlevel", encoding="utf-8") as f:
            self.assertEqual(f.read(), "".join(sorted(
                "~/.claude/mcp-configs/%s.mcp.json\n" % n for n in EXPECTED["dev1"])))


class TestAuthorizedKeys(unittest.TestCase):

    def _ak(self, root):
        return root + "/home/newlevel/.ssh/authorized_keys"

    def test_drops_unrestricted_copy_keeps_others_byte_identical(self):
        root = _scratch(self)
        before = [OWNER + "\n", "# a comment  with  spaces\n", KEY + "\n",
                  "ssh-rsa AAAAB3Nza other\r\n", "no-pty " + KEY + "\n", "\n", "last-line"]
        with open(self._ak(root), "w", newline="") as f:
            f.write("".join(before))
        r = _bash(root, nw.render_script("dev1", root=root))
        self.assertEqual(r.returncode, 0, r.stderr)
        with open(self._ak(root), newline="") as f:
            after = f.read()
        self.assertEqual(after, OWNER + "\n# a comment  with  spaces\nssh-rsa AAAAB3Nza other\r\n"
                         "\nlast-line\n" + LINE + "\n")
        self.assertEqual(oct(os.stat(self._ak(root)).st_mode & 0o777), "0o600")
        self.assertIn("updated", r.stdout)

    def test_second_run_is_a_no_op_and_keeps_line_position(self):
        root = _scratch(self)
        with open(self._ak(root), "w") as f:
            f.write(OWNER + "\n" + LINE + "\nssh-ed25519 later-appended k\n")
        r = _bash(root, nw.render_script("dev2", root=root))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("unchanged", r.stdout)
        with open(self._ak(root)) as f:
            self.assertEqual(f.read(), OWNER + "\n" + LINE + "\nssh-ed25519 later-appended k\n")

    def test_missing_file_is_created_with_the_line(self):
        root = _scratch(self)
        r = _bash(root, nw.render_script("dev1", root=root))
        self.assertEqual(r.returncode, 0, r.stderr)
        with open(self._ak(root)) as f:
            self.assertEqual(f.read(), LINE + "\n")

    def test_symlinked_authorized_keys_is_refused(self):
        root = _scratch(self)
        target = root + "/elsewhere"
        with open(target, "w") as f:
            f.write("secret\n")
        os.symlink(target, self._ak(root))
        r = _bash(root, nw.render_script("dev1", root=root))
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("symlink", r.stderr)
        with open(target) as f:
            self.assertEqual(f.read(), "secret\n")

    def test_correct_content_with_a_loose_mode_is_tightened(self):
        # review round 1: the unchanged branch must still enforce 600 (sshd StrictModes)
        root = _scratch(self)
        with open(self._ak(root), "w") as f:
            f.write(LINE + "\n")
        os.chmod(self._ak(root), 0o666)
        r = _bash(root, nw.render_script("dev1", root=root))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(oct(os.stat(self._ak(root)).st_mode & 0o777), "0o600")

    def test_no_temp_file_is_left_even_when_install_fails(self):
        # review round 1: a trap removes the mktemp copy and the .airuleset-new file
        for fail in (False, True):
            root = _scratch(self)
            tmp = root + "/tmp"
            os.makedirs(tmp)
            shim = _shim(root) + ('install() { return 1; }\n' if fail else "")
            r = subprocess.run(["bash", "-c", shim + nw.render_script("dev1", root=root)],
                               capture_output=True, text=True, timeout=60,
                               env=dict(os.environ, TMPDIR=tmp))
            self.assertEqual(r.returncode != 0, fail, r.stderr)
            self.assertEqual(os.listdir(tmp), [], fail)
            self.assertNotIn("authorized_keys.airuleset-new",
                             os.listdir(root + "/home/newlevel/.ssh"), fail)

    def test_unknown_host_has_no_script(self):
        with self.assertRaises(KeyError):
            nw.render_script("subdev")


def _ok(argv, **kw):
    return mock.Mock(returncode=0, stdout="newlevel writer: ok", stderr="")


class TestPushLeg(unittest.TestCase):

    def test_refuses_under_pytest_without_a_run(self):
        with mock.patch.dict(os.environ, {"PYTEST_CURRENT_TEST": "x"}), \
                mock.patch("subprocess.run") as real:
            self.assertEqual(nw.provision_root(), [])
        real.assert_not_called()

    def test_only_dev1_and_dev2_over_sudo_stdin(self):
        calls = []

        def run(argv, **kw):
            calls.append((argv, kw))
            return _ok(argv)
        self.assertEqual(nw.provision_root(hosts=cli_fleet.DISK_GUARD_ROOT_HOSTS, run=run), [])
        self.assertEqual([a[-2] for a, _ in calls], ["newlevel@100.104.8.125", "newlevel@100.82.64.27"])
        for (argv, kw), host in zip(calls, ("dev1", "dev2")):
            self.assertEqual(argv[-1], "sudo -n bash -s")
            self.assertEqual(kw["input"], nw.render_script(host))
            self.assertLess(max(len(a) for a in argv), 131072)

    def test_failure_is_loud_and_returned(self):
        def run(argv, **kw):
            return mock.Mock(returncode=1, stdout="", stderr="boom")
        with mock.patch("sys.stderr") as err:
            failed = nw.provision_root(hosts=cli_fleet.DISK_GUARD_ROOT_HOSTS, run=run)
        self.assertEqual([n for n, _ in failed], ["dev1", "dev2"])
        self.assertIn("NEWLEVEL-WRITER-ROOT FAILED", "".join(c.args[0] for c in err.write.call_args_list))

    def test_exception_never_raises(self):
        def run(argv, **kw):
            raise OSError("ssh gone")
        failed = nw.provision_root(hosts=cli_fleet.DISK_GUARD_ROOT_HOSTS, run=run)
        self.assertEqual([n for n, _ in failed], ["dev1", "dev2"])

    def test_table_host_without_newlevel_admin_entry_fails_loud(self):
        hosts = [{"name": "dev1", "host": "1.2.3.4", "admin_user": "root", "identity": "~/k"}]
        failed = nw.provision_root(hosts=hosts, run=_ok)
        self.assertEqual(sorted(n for n, _ in failed), ["dev1", "dev2"])

    def test_cmd_push_runs_the_leg_after_the_peer_channel_leg(self):
        src = inspect.getsource(cli_remote._apply_root_legs)   # #1469 moved it
        peer = src.index("provision_peer_channel_root()")
        leg = src.index('__import__("cli_newlevel_writer").provision_root()')
        self.assertLess(peer, leg)
        self.assertIn("NEWLEVEL-WRITER-ROOT step error (non-fatal)", src[leg:])


if __name__ == "__main__":
    unittest.main()
