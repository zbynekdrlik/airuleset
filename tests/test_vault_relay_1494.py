"""Issue 1494 — `secret relay`: a key file from one fleet account to another.

A stream holds a credential a client gave it, and gatekeeper's `secret
request` URL sits behind Cloudflare Access, so the stream cannot hand it over.
The controller reaches both accounts over their own REMOTE_HOSTS identities,
so `airuleset.py secret relay --from <name>:<path> --to <name>:<path>` streams
the bytes `ssh <from>` | `ssh <to>` through an OS pipe and prints only the
`secret inspect` facts of both sides.

The ssh here is a fake first on PATH: it maps `user@host` to a temp HOME per
endpoint and runs the remote command locally with `/bin/sh`, so the real
account-side scripts run. The value is built by concatenation and must never
reach fd 1 or fd 2 of this process (its children included).
"""
import argparse
import hashlib
import importlib
import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import cli_vault  # noqa: E402
from cli_vault_inspect import MAX_BYTES  # noqa: E402

DOT = "." + "sec" + "rets"            # never a literal path in this file
VALUE = ("tok" + "en-") + ("x7Qp" + "Lm2") * 5 + "\n"
PEM_HEAD = "-----BEGIN " + "OPENSSH PRIV" + "ATE KEY-----"

FAKE_SSH = r'''#!/usr/bin/env python3
import os, subprocess, sys
args = sys.argv[1:]
i = 0
while i < len(args) and args[i].startswith("-"):
    i += 2 if args[i] in ("-i", "-o", "-p", "-l", "-F", "-J", "-e") else 1
dest, cmd = args[i], " ".join(args[i + 1:])
with open(os.environ["FAKE_SSH_LOG"], "a") as log:
    log.write(dest + "\n")
if os.environ.get("FAKE_SSH_OPTS"):
    with open(os.environ["FAKE_SSH_OPTS"], "a") as log:
        log.write(" ".join(args[:i]) + "\n")
homes = {}
for line in open(os.environ["FAKE_SSH_MAP"]).read().splitlines():
    name, home = line.split("\t")
    homes[name] = home
if os.environ.get("FAKE_SSH_NOISE") == dest:
    sys.stdout.write("motd: welcome\n")      # a login script printing to stdout
    sys.stdout.flush()
if os.environ.get("FAKE_SSH_BEFORE_READ") and "exec cat --" in cmd:
    subprocess.run(os.environ["FAKE_SSH_BEFORE_READ"].split("\t"), check=True)
os.execve("/bin/sh", ["sh", "-c", cmd], {"PATH": "/usr/bin:/bin", "HOME": homes[dest]})
'''

# Run by the fake ssh right before the source read starts (a race on purpose).
# appear: wait until the writer made its temp file, then create the target.
# swap:   rewrite the source with other bytes of the same length.
RACE = r'''import os, sys, time
mode, path, wait_dir = sys.argv[1], sys.argv[2], sys.argv[3]
if mode == "appear":
    end = time.time() + 30
    while time.time() < end and not any(
            n.startswith(".relay.") for n in os.listdir(wait_dir)):
        time.sleep(0.02)
    with open(path, "w") as fh:
        fh.write("old\n")
else:
    with open(path) as fh:
        data = fh.read()
    with open(path, "w") as fh:
        fh.write(data.swapcase())
'''


def _ns(cmd, **kw):
    base = dict(action="relay", name=None, cmd=list(cmd), ttl=None, keep=None,
                port=None, env=None, persist=None, persist_map=None, file=None,
                stdin=False, replace=False, allow_plain=False, public=False,
                private=False)
    base.update(kw)
    return argparse.Namespace(**base)


class Relay(unittest.TestCase):
    def setUp(self):
        self.relay = importlib.import_module("cli_vault_relay")
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        bindir = self.root / "bin"
        bindir.mkdir()
        ssh = bindir / "ssh"
        ssh.write_text(FAKE_SSH)
        ssh.chmod(0o755)
        self.log = self.root / "ssh.log"
        self.log.write_text("")
        self.home_a = self._home("a")
        self.home_b = self._home("b")
        smap = self.root / "ssh.map"
        smap.write_text("david7@subdev.test\t%s\ngatekeeper@gk.test\t%s\n"
                        % (self.home_a, self.home_b))
        keys = self.root / "keys"
        keys.mkdir()
        self.hosts = [
            {"name": "david7@subdev", "user": "david7", "host": "subdev.test",
             "identity": str(keys / "id_a")},
            {"name": "gatekeeper", "user": "gatekeeper", "host": "gk.test",
             "identity": str(keys / "id_b")},
            {"name": "simap1@subdev", "user": "simap1", "host": "subdev.test",
             "identity": str(keys / "id_c"), "paused": "owner freeze"},
            {"name": "dev2", "user": "newlevel", "host": "dev2.test"},
        ]
        env = {"PATH": "%s:%s" % (bindir, os.environ.get("PATH", "/usr/bin:/bin")),
               "FAKE_SSH_LOG": str(self.log), "FAKE_SSH_MAP": str(smap),
               "AIRULESET_SECRETS_DIR": str(self.root / "store")}
        for patcher in (
                mock.patch.dict(os.environ, env),
                mock.patch.object(self.relay, "fleet_hosts", lambda: self.hosts),
                mock.patch.object(self.relay, "authority", lambda: "full"),
                mock.patch.object(self.relay, "is_controller", lambda: True),
                mock.patch.object(self.relay, "is_worktree", lambda: False)):
            patcher.start()
            self.addCleanup(patcher.stop)

    def _home(self, tag):
        home = self.root / ("home_" + tag)
        (home / DOT).mkdir(parents=True)
        (home / DOT).chmod(0o700)
        return home

    def _src(self, name="odoo_key", data=VALUE, mode=0o600):
        path = self.home_a / DOT / name
        path.write_text(data)
        path.chmod(mode)
        return path

    def _run(self, cmd, **kw):
        """rc, stdout, stderr of cmd_secret — captured at the FD level, so a
        child process writing the value would be caught too."""
        out_f = tempfile.TemporaryFile()
        err_f = tempfile.TemporaryFile()
        sys.stdout.flush()
        sys.stderr.flush()
        saved = os.dup(1), os.dup(2)
        streams = sys.stdout, sys.stderr
        os.dup2(out_f.fileno(), 1)
        os.dup2(err_f.fileno(), 2)
        # pytest swaps sys.stdout for its own object, so the Python level is
        # pointed at the same files as fd 1/2.
        sys.stdout = open(1, "w", closefd=False)
        sys.stderr = open(2, "w", closefd=False)
        try:
            try:
                rc = cli_vault.cmd_secret(_ns(cmd, **kw))
            except SystemExit as e:
                rc = e.code
            sys.stdout.flush()
            sys.stderr.flush()
        finally:
            sys.stdout, sys.stderr = streams
            os.dup2(saved[0], 1)
            os.dup2(saved[1], 2)
            os.close(saved[0])
            os.close(saved[1])
        out_f.seek(0)
        err_f.seek(0)
        return rc or 0, out_f.read().decode(), err_f.read().decode()

    def _calls(self):
        return [ln for ln in self.log.read_text().splitlines() if ln]

    def _from(self, name="odoo_key", who="david7@subdev"):
        return ["--from", "%s:~/%s/%s" % (who, DOT, name)]

    def _to(self, name="david7_odoo_key", who="gatekeeper"):
        return ["--to", "%s:~/%s/%s" % (who, DOT, name)]

    def _dest(self, name="david7_odoo_key"):
        return self.home_b / DOT / name

    def assertNoValue(self, out, err):
        needle = VALUE.strip()
        self.assertNotIn(needle, out)
        self.assertNotIn(needle, err)
        self.assertNotIn(needle[4:16], out + err)

    def _refused(self, cmd, needle, ssh_calls=None, **kw):
        rc, out, err = self._run(cmd, **kw)
        self.assertNotEqual(rc, 0, out + err)
        self.assertIn(needle, out + err)
        self.assertFalse(self._dest().exists())
        self.assertNoValue(out, err)
        if ssh_calls is not None:
            self.assertEqual(self._calls(), ssh_calls)
        return out + err

    def _race(self, mode, path):
        script = self.root / "race.py"
        script.write_text(RACE)
        os.environ["FAKE_SSH_BEFORE_READ"] = "\t".join(
            [sys.executable, str(script), mode, str(path), str(self.home_b / DOT)])


class Copy(Relay):
    def test_bytes_arrive_mode_600_and_never_printed(self):
        self._src()
        rc, out, err = self._run(self._from() + self._to())
        self.assertEqual(rc, 0, out + err)
        dest = self._dest()
        self.assertEqual(dest.read_text(), VALUE)
        self.assertEqual(stat.S_IMODE(dest.stat().st_mode), 0o600)
        self.assertNoValue(out, err)
        sha = hashlib.sha256(VALUE.encode()).hexdigest()[:12]
        self.assertEqual(out.count(sha), 2, out)
        self.assertEqual(out.count("bytes=%d" % len(VALUE)), 2, out)
        self.assertIn("lines=1", out)
        self.assertIn("trailing_newline=yes", out)
        self.assertIn("mode=0600", out)
        leftovers = [p.name for p in (self.home_b / DOT).iterdir()
                     if p.name != dest.name]
        self.assertEqual(leftovers, [])

    def test_inline_flag_values_and_reversed_order(self):
        self._src()
        cmd = (["--to=gatekeeper:~/%s/k2" % DOT]
               + ["--from=david7@subdev:~/%s/odoo_key" % DOT])
        rc, out, err = self._run(cmd)
        self.assertEqual(rc, 0, out + err)
        self.assertEqual(self._dest("k2").read_text(), VALUE)
        self.assertNoValue(out, err)

    def test_through_main_argparse(self):
        self._src()
        argv = (["airuleset.py", "secret", "relay"] + self._from() + self._to())
        import airuleset
        with mock.patch.object(sys, "argv", argv):
            try:
                airuleset.main()
                rc = 0
            except SystemExit as e:
                rc = e.code or 0
        self.assertEqual(rc, 0)
        self.assertEqual(self._dest().read_text(), VALUE)

    def test_no_trailing_newline_counts_one_line(self):
        self._src(data=VALUE.strip())
        rc, out, err = self._run(self._from() + self._to())
        self.assertEqual(rc, 0, out + err)
        self.assertIn("trailing_newline=no", out)
        self.assertEqual(out.count("lines=1"), 2, out)


class Refusals(Relay):
    """Every refusal leaves no destination file; the ones decidable on the
    controller make no ssh call at all."""

    def test_existing_destination_is_never_overwritten(self):
        self._src()
        dest = self._dest()
        dest.write_text("old\n")
        rc, out, err = self._run(self._from() + self._to())
        self.assertNotEqual(rc, 0)
        self.assertIn("exists", out + err)
        self.assertEqual(dest.read_text(), "old\n")

    def test_path_outside_vault_dir(self):
        self._src()
        self._refused(["--from", "david7@subdev:~/notes.txt"] + self._to(),
                      DOT, ssh_calls=[])

    def test_dotdot_path(self):
        self._src()
        cmd = ["--from", "david7@subdev:~/%s/../x" % DOT] + self._to()
        self._refused(cmd, "..", ssh_calls=[])

    def test_destination_outside_vault_dir(self):
        self._src()
        self._refused(self._from() + ["--to", "gatekeeper:~/x"], DOT, ssh_calls=[])

    def test_symlink_escape(self):
        outside = self.home_a / "outside.txt"
        outside.write_text(VALUE)
        outside.chmod(0o600)
        (self.home_a / DOT / "odoo_key").symlink_to(outside)
        self._refused(self._from() + self._to(), "outside")

    def test_group_readable_source(self):
        self._src(mode=0o640)
        self._refused(self._from() + self._to(), "readable")

    def test_world_readable_source(self):
        self._src(mode=0o604)
        self._refused(self._from() + self._to(), "readable")

    def test_private_ssh_key(self):
        for head in (PEM_HEAD, "\ufeffPuTTY-User-Key-File-2: ssh-rsa", "-----BEGIN PGP PRIV" + "ATE KEY BLOCK-----", "PuTTY-User-Key-File-3: ssh-ed25519"):
            with self.subTest(head=head):
                self._src(data=head + "\n" + VALUE)
                self._refused(self._from() + self._to(), "private")

    def test_non_regular_source(self):
        (self.home_a / DOT / "odoo_key").mkdir()
        self._refused(self._from() + self._to(), "regular")

    def test_same_endpoint(self):
        self._src()
        self._refused(self._from() + self._to(who="david7@subdev"), "same",
                      ssh_calls=[])

    def test_unknown_fleet_name(self):
        self._src()
        self._refused(self._from() + self._to(who="nosuch@box"), "nosuch@box",
                      ssh_calls=[])

    def test_paused_endpoint(self):
        self._src()
        self._refused(self._from() + self._to(who="simap1@subdev"), "paused",
                      ssh_calls=[])

    def test_endpoint_without_identity(self):
        self._src()
        self._refused(self._from() + self._to(who="dev2"), "identity", ssh_calls=[])

    def test_reduced_authority(self):
        self._src()
        with mock.patch.object(self.relay, "authority", lambda: "fork-no-merge"):
            self._refused(self._from() + self._to(), "full", ssh_calls=[])

    def test_not_the_controller(self):
        self._src()
        with mock.patch.object(self.relay, "is_controller", lambda: False):
            self._refused(self._from() + self._to(), "controller", ssh_calls=[])

    def test_from_a_worktree(self):
        self._src()
        with mock.patch.object(self.relay, "is_worktree", lambda: True):
            self._refused(self._from() + self._to(), "worktree", ssh_calls=[])

    def test_name_positional(self):
        self._src()
        self._refused(self._from() + self._to(), "--from", ssh_calls=[], name="X")

    def test_missing_to(self):
        self._src()
        self._refused(self._from(), "--to", ssh_calls=[])

    def test_duplicate_from(self):
        self._src()
        cmd = self._from() + self._from("other") + self._to()
        self._refused(cmd, "--from", ssh_calls=[])

    def test_other_secret_flag(self):
        self._src()
        self._refused(self._from() + self._to(), "--from", ssh_calls=[], ttl=60)

    def test_login_noise_fails_without_destination(self):
        self._src()
        os.environ["FAKE_SSH_NOISE"] = "david7@subdev.test"
        rc, out, err = self._run(self._from() + self._to())
        self.assertEqual(rc, 1, out + err)
        self.assertIn("match", out + err)
        self.assertFalse(self._dest().exists())
        self.assertEqual(sorted(p.name for p in (self.home_b / DOT).iterdir()), [])
        self.assertNoValue(out, err)


class Edges(Relay):
    """Review round 1: refusals the docstring promises, the no-overwrite and
    sha halves of the write, linked roots, and a pty-free ssh."""

    SRC_ONLY = ["david7@subdev.test"]
    BOTH = ["david7@subdev.test", "gatekeeper@gk.test"]

    def test_empty_source(self):
        self._src(data="")
        self._refused(self._from() + self._to(), "empty", ssh_calls=self.SRC_ONLY)

    def test_oversize_source(self):
        self._src(data="a" * (MAX_BYTES + 1))
        self._refused(self._from() + self._to(), "larger", ssh_calls=self.SRC_ONLY)

    def test_pending_endpoint(self):
        self._src()
        self.hosts.append({"name": "david9@subdev", "user": "david9",
                           "host": "subdev.test", "identity": "/x/id_d",
                           "pending": True})
        self._refused(self._from() + self._to(who="david9@subdev"), "pending",
                      ssh_calls=[])

    def test_existing_destination_refused_before_the_read(self):
        self._src()
        self._dest().write_text("old\n")
        rc, out, err = self._run(self._from() + self._to())
        self.assertEqual(rc, 2, out + err)
        self.assertEqual(self._calls(), self.BOTH)
        self.assertEqual(self._dest().read_text(), "old\n")

    def test_dangling_symlink_destination(self):
        self._src()
        self._dest().symlink_to(self.root / "nowhere")
        self._refused(self._from() + self._to(), "exists", ssh_calls=self.BOTH)
        self.assertEqual(os.readlink(self._dest()), str(self.root / "nowhere"))

    def test_destination_appearing_mid_copy(self):
        self._src()
        self._race("appear", self._dest())
        rc, out, err = self._run(self._from() + self._to())
        self.assertEqual(rc, 2, out + err)
        self.assertIn("appeared", out + err)
        self.assertEqual(self._dest().read_text(), "old\n")
        self.assertEqual([p.name for p in (self.home_b / DOT).iterdir()],
                         [self._dest().name])
        self.assertNoValue(out, err)

    def test_source_changed_mid_copy(self):
        src = self._src()
        self._race("swap", src)
        rc, out, err = self._run(self._from() + self._to())
        self.assertEqual(rc, 1, out + err)
        self.assertIn("match", out + err)
        self.assertEqual(sorted(p.name for p in (self.home_b / DOT).iterdir()), [])
        self.assertNoValue(out, err)

    def test_private_key_after_a_bom(self):
        self._src(data="\ufeff" + PEM_HEAD + "\n" + VALUE)
        self._refused(self._from() + self._to(), "private", ssh_calls=self.SRC_ONLY)

    def test_private_key_after_a_blank_line(self):
        self._src(data="\n" + PEM_HEAD + "\n" + VALUE)
        self._refused(self._from() + self._to(), "private", ssh_calls=self.SRC_ONLY)

    def _link_root(self, home):
        real = home / "real"
        os.rename(home / DOT, real)
        (home / DOT).symlink_to(real)

    def test_linked_source_root(self):
        self._src()
        self._link_root(self.home_a)
        self._refused(self._from() + self._to(), "symlink", ssh_calls=self.SRC_ONLY)

    def test_linked_destination_root(self):
        self._src()
        self._link_root(self.home_b)
        self._refused(self._from() + self._to(), "symlink", ssh_calls=self.BOTH)
        self.assertEqual(list((self.home_b / "real").iterdir()), [])

    def test_every_ssh_call_has_no_tty(self):
        self._src()
        opts = self.root / "opts.log"
        os.environ["FAKE_SSH_OPTS"] = str(opts)
        rc, out, err = self._run(self._from() + self._to())
        self.assertEqual(rc, 0, out + err)
        lines = opts.read_text().splitlines()
        self.assertEqual(len(lines), 4)
        for line in lines:
            self.assertIn("-T", line.split())


if __name__ == "__main__":
    unittest.main()
