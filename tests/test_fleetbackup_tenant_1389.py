"""#1389 — subdev's fleetbackup login reads the two backup trees AS each account.

* the wrapper (both phases) against stub tools, then end to end with the real
  rsync client, the real /usr/bin/rrsync and a fake ssh + sudo;
* the sender's Landlock confinement against the real kernel;
* the wiring: guard files, the apply order, the quota units free of fleetbackup.
The ACL cleanup and the push leg have their own files
(test_fleetbackup_acl_cleanup_1389.py, test_fleetbackup_push_1389.py).
"""
import errno
import os
import pwd
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import cli_fleetbackup_acl_cleanup as acl  # noqa: E402
import cli_fleetbackup_confine as confine  # noqa: E402
import cli_resource_guards as crg  # noqa: E402
import cli_resource_guards_fleetbackup as fbm  # noqa: E402
import cli_resource_guards_quota as crgq  # noqa: E402

PULL = "rsync --server --sender -logDtpre.iLsfxCIvu"
LIST = "rsync --server --sender -de.LsfxCIvu --list-only"
FB = "fbt"                                   # the fleetbackup name inside a stub world
NOBODY = pwd.getpwnam("nobody").pw_uid
CONFINE = confine.__file__
# fleet-backup's own classes (zbynekdrlik/fleet-backup src/fleetbackup/pull.py)
FB_MISSING = re.compile(r'(?:change_dir|link_stat) "[^"]*" failed: No such file or directory \(2\)')


def write_exe(path, body):
    with open(path, "w") as f:
        f.write("#!/bin/bash\n" + body + "\n")
    os.chmod(path, 0o755)


class _World(unittest.TestCase):
    """A temp /home with stub `id` (who runs: $FBT_ME), `sudo` (logs, then
    re-runs the wrapper as the named account) and a logging stub python."""

    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.addCleanup(self._td.cleanup)
        td = self.td = self._td.name
        self.root = os.path.join(td, "home")
        self.empty = os.path.join(td, "empty")
        self.accounts = os.path.join(td, "accounts")
        os.makedirs(os.path.join(self.accounts, "david3"))
        os.makedirs(os.path.join(self.root, "david3", "uploads", "sub"))
        os.makedirs(os.path.join(self.root, "david3", ".claude", "work-products"))
        os.makedirs(self.empty)
        self.log = os.path.join(td, "log")
        bindir = os.path.join(td, "bin")
        os.makedirs(bindir)
        self.idcmd = os.path.join(bindir, "id")
        write_exe(self.idcmd, '[ "$1" = -un ] || exit 9\necho "$FBT_ME"')
        self.sudo = os.path.join(bindir, "sudo")
        self.wrapper = os.path.join(td, "wrapper")
        write_exe(self.sudo, 'echo "sudo $* :: $SSH_ORIGINAL_COMMAND" >> %s\n'
                  '[ "$1 $2 $4" = "-n -u /bin/sh" ] && [ "$5" = %s ] && [ "$#" -eq 5 ] || exit 8\n'
                  'FBT_ME=$3 exec /bin/sh "$5"' % (self.log, self.wrapper))
        self.python = os.path.join(bindir, "python")
        write_exe(self.python, 'echo "py $* :: $SSH_ORIGINAL_COMMAND :: home=${HOME-unset} '
                  'me=${FBT_ME-unset}" >> %s' % self.log)
        self.render(self.python, fbm.RRSYNC_PATH)

    def render(self, python, rrsync):
        with open(self.wrapper, "w") as f:
            f.write(fbm.render_fleetbackup_rrsync_wrapper(
                rrsync=rrsync, root=self.root, empty=self.empty, accounts=self.accounts, user=FB,
                self_path=self.wrapper,
                python=python, sudo=self.sudo, idcmd=self.idcmd, confine=CONFINE))

    def run_as(self, me, command):
        if os.path.exists(self.log):
            os.unlink(self.log)
        env = dict(os.environ, SSH_ORIGINAL_COMMAND=command, FBT_ME=me)
        r = subprocess.run(["/bin/sh", self.wrapper], env=env, capture_output=True, text=True,
                           timeout=60)
        return r, (open(self.log).read().splitlines() if os.path.exists(self.log) else [])

    def assert_refused(self, command, me=FB):
        r, log = self.run_as(me, command)
        self.assertEqual(r.returncode, 1, (command, r.stderr))
        self.assertIn("refused", r.stderr)
        self.assertFalse([ln for ln in log if ln.startswith("py ")], command)
        return r, log


class TestWrapperPhases(_World):
    def test_phase_one_hands_a_pull_to_the_account_through_sudo(self):
        cmd = "%s --numeric-ids . david3/uploads/" % PULL
        r, log = self.run_as(FB, cmd)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(log[0], "sudo -n -u david3 /bin/sh %s :: %s" % (self.wrapper, cmd))
        self.assertEqual(len([ln for ln in log if ln.startswith("sudo ")]), 1)

    def test_phase_two_runs_rrsync_rooted_at_the_tree_with_no_home(self):
        for path, root, rel in (
                ("david3/uploads/", "uploads", "./"),
                ("david3/uploads/sub/x.pdf", "uploads", "./sub/x.pdf"),
                ("david3/.claude/work-products/", ".claude/work-products", "./"),
                ("david3/.claude/work-products/a/b", ".claude/work-products", "./a/b")):
            r, log = self.run_as("david3", "%s --numeric-ids . %s" % (PULL, path))
            self.assertEqual(r.returncode, 0, (path, r.stderr))
            self.assertEqual(log, ["py -I -S %s %s/david3/%s -- %s -I %s -ro %s/david3/%s :: "
                                   "%s --numeric-ids . %s :: home=unset me=unset"
                                   % (CONFINE, self.root, root, self.python, fbm.RRSYNC_PATH,
                                      self.root, root, PULL, rel)], path)

    def test_a_missing_tree_is_served_from_the_empty_root_with_its_path(self):
        shutil.rmtree(os.path.join(self.root, "david3", "uploads"))
        r, log = self.run_as("david3", "%s . david3/uploads/" % PULL)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(log, ["py -I -S %s %s -- %s -I %s -ro %s :: %s . uploads/ :: home=unset me=unset"
                               % (CONFINE, self.empty, self.python, fbm.RRSYNC_PATH, self.empty, PULL)])

    def test_phase_two_runs_only_as_the_named_account(self):
        self.assert_refused("%s . david3/uploads/" % PULL, me="david4")
        self.assert_refused("%s . david3/uploads/" % PULL, me="")

    def test_a_symlinked_tree_or_claude_is_refused(self):
        d = os.path.join(self.root, "david3")
        os.rename(os.path.join(d, ".claude"), os.path.join(d, "real-claude"))
        os.symlink(os.path.join(d, "real-claude"), os.path.join(d, ".claude"))
        self.assert_refused("%s . david3/.claude/work-products/" % PULL, me="david3")
        r, log = self.run_as("david3", "%s . david3/uploads/" % PULL)    # not on its path
        self.assertEqual(r.returncode, 0, r.stderr)
        shutil.rmtree(os.path.join(d, "uploads"))
        os.symlink(d, os.path.join(d, "uploads"))                # the whole home as a "tree"
        self.assert_refused("%s . david3/uploads/" % PULL, me="david3")

    def test_the_account_listing_runs_as_fleetbackup_on_the_names_only(self):
        """Review round 1 🔴: served from /home, `--list-only` with `-r` or
        `-M--list-only` transferred every file fleetbackup's uid could read."""
        for path in ("./", "."):
            r, log = self.run_as(FB, "%s . %s" % (LIST, path))
            self.assertEqual(r.returncode, 0, r.stderr)
            # review round 3: the listing sender is confined too (filter rules)
            self.assertEqual(log, ["py -I -S %s %s -- %s -I %s -ro %s :: %s . %s :: home=unset me=unset"
                                   % (CONFINE, self.accounts, self.python, fbm.RRSYNC_PATH,
                                      self.accounts, LIST, path)])
        self.assert_refused("%s . ./" % LIST, me="david3")

    def test_the_account_listing_is_only_that(self):
        for cmd in ("%s . ./" % PULL.replace("--list-only", ""),
                    "%s . ./ david3/uploads/" % LIST, "%s . david3/uploads/ ./" % LIST,
                    "%s . ../" % LIST, "%s . / " % LIST):
            self.assert_refused(cmd)

    def test_a_pull_names_exactly_one_path_of_a_tree_with_its_slash(self):
        for path in ("david3/uploads", "david3/.claude/work-products",          # layout would change
                     "david3/uploads/ david3/.claude/work-products/",
                     "u1/uploads/ u2/uploads/"):
            self.assert_refused("%s . %s" % (PULL, path))

    def test_only_paths_inside_a_tree(self):
        for path in ("u/devel/", "u/.claude/", "u/.claude/projects/x", "u/", "u", "/",
                     "/etc/passwd", "u/uploads/../devel", "u/uploads/..", "../etc",
                     "U-Pper/uploads/", "u/uploadsX/", "u/.claude/work-productsX/",
                     "uploads/", "uploads/x", "a.b/uploads/", "./uploads/", ".x/uploads/",
                     "-u/uploads/", "u//uploads/"):
            self.assert_refused("%s . %s" % (PULL, path))

    def test_only_the_allowed_long_options(self):
        """Review round 1: rrsync -ro passes `--only-write-batch=<any path>` (a
        write as whoever runs it), so long options are an allow-list."""
        self.assertEqual(set(fbm.FLEETBACKUP_ALLOWED_LONG_OPTIONS),
                         {"--list-only", "--ignore-errors", "--safe-links", "--numeric-ids"})
        for opt in ("--files-from=-", "--files-from", "--copy-unsafe-links", "--copy-links",
                    "--copy-dirlinks", "--keep-dirlinks", "--only-write-batch=/tmp/x",
                    "--write-batch=x", "--read-batch=x", "--log-file=x", "--temp-dir=x",
                    "--include-from=x", "--filter=x", "--munge-links", "--ignore-errors=x",
                    "--safe-linksX", "--remove-source-files", "--server", "--sender"):
            self.assert_refused("%s %s . david3/uploads/" % (PULL, opt))
            self.assert_refused("%s %s . david3/uploads/" % (PULL, opt), me="david3")
        consumer = "rsync --server --sender -ltre.iLsfxCIvu --ignore-errors --safe-links . david3/uploads/"
        r, log = self.run_as("david3", consumer)                    # fleet-backup's own call
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_a_byte_only_rrsync_splits_on_is_refused(self):
        for sep in ("\x0b", "\x0c", "\r", "\x1c", "\x1d", "\x1e", "\x1f", "\t", "\n",
                    "\x85", "\xa0", "\u2003"):
            self.assert_refused("%s%s--files-from=- . david3/uploads/" % (PULL, sep))
            self.assert_refused("%s . david3/uploads/%s/etc/passwd" % (PULL, sep), me="david3")

    def test_no_quote_glob_or_escape_character_passes(self):
        for path in ("u/uploads/a\\ b", "u/uploads/*", "u/uploads/?", "u/uploads/[a]",
                     '"u/uploads/x"', "'u/uploads/x'", "u/uploads/~x", "u/uploads/$HOME",
                     "u/uploads/x;id", "u/uploads/x|id", "u/uploads/{a,b}"):
            self.assert_refused("%s . %s" % (PULL, path))

    def test_only_a_read_only_pull(self):
        for command in ("rsync --server -vlogDtpre.iLsfxCIvu . u/uploads/",
                        "scp -f u/uploads/x", "", "rsync --server --sender -v u/uploads/",
                        "rsync --server --sender -v .", "id"):
            self.assert_refused(command)

    def test_the_client_text_is_never_evaluated(self):
        canary = os.path.join(self.td, "canary")
        self.assert_refused('%s $(touch %s) `touch %s` . u/uploads/' % (PULL, canary, canary))
        self.assert_refused('%s . u/uploads/$(touch %s)*' % (PULL, canary))
        self.assertFalse(os.path.exists(canary))


class TestWrapperLive(_World):
    """The real rsync client, a fake ssh that sets SSH_ORIGINAL_COMMAND the way
    sshd does, both phases of the rendered wrapper and the real rrsync."""

    def setUp(self):
        super().setUp()
        self.render(sys.executable, fbm.RRSYNC_PATH)      # the CI image's python is not /usr/bin's
        os.makedirs(os.path.join(self.root, "bob", "uploads"))
        with open(os.path.join(self.root, "bob", "uploads", "w.txt"), "w") as f:
            f.write("world-readable\n")
        up = os.path.join(self.root, "david3", "uploads")
        with open(os.path.join(up, "a.txt"), "w") as f:
            f.write("backup me\n")
        with open(os.path.join(up, "sub", "b.txt"), "w") as f:
            f.write("me too\n")
        os.makedirs(os.path.join(self.root, "david3", "devel"))
        with open(os.path.join(self.root, "david3", "devel", "code.py"), "w") as f:
            f.write("not me\n")
        outside = os.path.join(self.td, "outside")
        os.makedirs(outside)
        with open(os.path.join(outside, "secret"), "w") as f:
            f.write("SECRET\n")
        os.symlink(outside, os.path.join(up, "etclink"))
        self.ssh = os.path.join(self.td, "fakessh")
        write_exe(self.ssh, 'shift\nSSH_ORIGINAL_COMMAND="$*" FBT_ME=%s exec /bin/sh %s'
                  % (FB, self.wrapper))

    def pull(self, *args, rsh=None):
        dest = tempfile.mkdtemp(dir=self.td)
        r = subprocess.run(["rsync", "-rlt", "--safe-links", "-e", rsh or self.ssh, *args,
                            dest + "/"], capture_output=True, text=True, timeout=60)
        found = {}
        for d, _dirs, files in os.walk(dest):
            for name in files:
                with open(os.path.join(d, name)) as f:
                    found[os.path.relpath(os.path.join(d, name), dest)] = f.read()
        return r, found

    def test_a_tree_pull_keeps_fleet_backups_layout(self):
        r, found = self.pull("x:david3/uploads/")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(found, {"a.txt": "backup me\n", "sub/b.txt": "me too\n"})
        r, found = self.pull("x:david3/uploads/sub/")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(found, {"b.txt": "me too\n"})

    def test_a_missing_tree_fails_exactly_like_a_home_rooted_pull(self):
        """fleet-backup reads its `absent` state from rsync's own exit and text."""
        direct = os.path.join(self.td, "direct")
        write_exe(direct, 'shift\nSSH_ORIGINAL_COMMAND="$*" exec %s -I %s -ro %s/david3'
                  % (sys.executable, fbm.RRSYNC_PATH, self.root))
        shutil.rmtree(os.path.join(self.root, "david3", ".claude", "work-products"))
        r_old, found_old = self.pull("x:.claude/work-products/", rsh=direct)
        r_new, found_new = self.pull("x:david3/.claude/work-products/")

        def absent(r):            # fleet-backup's `absent`: rc 23, only "No such file" errors
            errors = [ln for ln in r.stderr.splitlines()
                      if ln.startswith("rsync") and not ln.startswith("rsync error:")
                      and "Broken pipe" not in ln]
            return r.returncode == 23 and bool(errors) and all(FB_MISSING.search(ln) for ln in errors)
        self.assertNotEqual(r_new.returncode, 0)
        self.assertEqual(r_new.returncode, r_old.returncode, (r_old.stderr, r_new.stderr))
        self.assertEqual(absent(r_new), absent(r_old), (r_old.stderr, r_new.stderr))
        self.assertEqual(found_new, found_old)

    def test_a_planted_symlink_never_serves_its_target(self):
        r, found = self.pull("--copy-unsafe-links", "x:david3/uploads/")
        self.assertNotEqual(r.returncode, 0)
        self.assertNotIn("SECRET\n", found.values())
        r, found = self.pull("x:david3/uploads/etclink/")
        self.assertNotIn("SECRET\n", found.values())

    def test_nothing_outside_the_trees(self):
        for src in ("x:david3/devel/", "x:david3/", "x:/", "x:david3/uploads/../devel/"):
            r, found = self.pull(src)
            self.assertNotEqual(r.returncode, 0, src)
            self.assertNotIn("not me\n", found.values(), src)

    def test_the_consumer_lists_the_accounts(self):
        r = subprocess.run(["rsync", "--list-only", "-e", self.ssh, "x:./"],
                           capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        names = [ln.split(None, 4)[4] for ln in r.stdout.splitlines() if ln.startswith("d")]
        self.assertEqual(names, [".", "david3"])

    def test_the_listing_never_transfers_a_file(self):
        for args in (["-r", "-M--list-only", "x:./"], ["-r", "--list-only", "x:./"]):
            r, found = self.pull(*args)
            self.assertEqual(found, {}, args)

    def test_a_filter_rule_never_reads_beyond_the_tree(self):
        """Review round 2 🔴: filter rules travel inside the rsync protocol; a
        per-dir merge rule made the account-side sender open (and on 3.2.7
        echo) a file outside the tree. The Landlock domain refuses the open."""
        claude = os.path.join(self.root, "david3", ".claude")
        with open(os.path.join(claude, ".credentials.json"), "w") as f:
            f.write("CRED-SENTINEL-1389\n")
        with open(os.path.join(self.root, "david3", ".netrc"), "w") as f:
            f.write("NETRC-SENTINEL-1389\n")
        for rule, src in ((": ../.credentials.json", "x:david3/.claude/work-products/"),
                          (": ../.netrc", "x:david3/uploads/"),
                          ("merge %s/david3/.netrc" % self.root, "x:david3/uploads/")):
            r = subprocess.run(["rsync", "-r", "--list-only", "--filter=%s" % rule, "-e", self.ssh, src],
                               capture_output=True, text=True, timeout=60)
            both = r.stdout + r.stderr
            self.assertNotIn("SENTINEL", both, (rule, both))

    def test_the_sender_writes_nothing(self):
        r, _found = self.pull("-M--only-write-batch=%s" % os.path.join(self.root, "david3", "uploads", "b"),
                              "x:david3/uploads/")
        self.assertFalse(os.path.exists(os.path.join(self.root, "david3", "uploads", "b")))

    def test_no_batch_file_is_ever_written(self):
        target = os.path.join(self.td, "batch")
        for src in ("x:david3/uploads/", "x:./"):
            r, _found = self.pull("-M--only-write-batch=%s" % target, src)
            self.assertNotEqual(r.returncode, 0, src)
            self.assertFalse(os.path.exists(target), src)


class TestConfine(unittest.TestCase):
    """The Landlock domain the account-side sender runs in (real kernel)."""

    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.addCleanup(self._td.cleanup)
        self.tree = os.path.join(self._td.name, "tree")
        os.makedirs(self.tree)
        with open(os.path.join(self.tree, "in"), "w") as f:
            f.write("IN\n")
        with open(os.path.join(self._td.name, "out"), "w") as f:
            f.write("OUT\n")

    def run_confined(self, tree, script):
        return subprocess.run([sys.executable, "-I", "-S", CONFINE, tree, "--", "/bin/sh", "-c", script],
                              cwd=self.tree, capture_output=True, text=True, timeout=60)

    def test_only_the_tree_is_readable_and_nothing_writable(self):
        r = self.run_confined(self.tree, "cat in; cat ../out; ls ..; echo x > new; echo rc=$?")
        self.assertIn("IN", r.stdout)
        self.assertNotIn("OUT\n", r.stdout)
        self.assertIn("out\n", r.stdout)             # names may be listed, never opened
        self.assertFalse(os.path.exists(os.path.join(self.tree, "new")))
        self.assertIn("rc=", r.stdout)

    def test_a_symlinked_tree_is_refused(self):
        link = os.path.join(self._td.name, "link")
        os.symlink(self.tree, link)
        r = self.run_confined(link, "cat in")
        self.assertEqual(r.returncode, 1)
        self.assertIn("refused", r.stderr)

    def test_no_landlock_refuses(self):
        def unavailable(libc, *args):
            raise confine.Refused("Function not implemented")
        with mock.patch.object(confine, "_call", unavailable):
            with self.assertRaises(confine.Refused):
                confine.confine(self.tree)
        self.assertEqual(confine.main(["x", self.tree]), 64)

    def test_every_known_right_is_handled(self):
        for abi, bits in ((1, 13), (2, 14), (3, 15), (4, 15), (5, 16), (6, 16)):
            self.assertEqual(confine.handled_rights(abi), (1 << bits) - 1, abi)
        self.assertEqual(len(confine.ruleset_attr(3)), 8)     # exact size, no trailing NUL
        self.assertEqual(len(confine.ruleset_attr(4)), 16)    # + handled_access_net

    def test_the_running_kernel_knows_no_unhandled_right(self):
        """A ruleset naming one right past the handled set is EINVAL exactly
        when the handled set is everything this kernel knows."""
        libc = confine._libc()
        abi = confine.abi_version(libc)
        top = confine.handled_rights(abi)
        fd = confine._create(libc, confine.ruleset_attr(abi))
        os.close(fd)
        with self.assertRaises(confine.Refused) as cm:
            confine._create(libc, confine.ruleset_attr(abi, fs_rights=top | (top + 1)))
        self.assertEqual(cm.exception.errno, errno.EINVAL)

    def test_etc_is_closed_beyond_the_loader_files(self):
        """Review round 3: all of /etc let a merge rule read any /etc file the
        account's groups may read (e.g. /etc/ssl/private)."""
        with open("/etc/hostname") as f:
            host = f.read().strip()
        r = self.run_confined(self.tree, "cat /etc/hostname; echo rc=$?; head -c 4 /etc/passwd")
        self.assertIn("rc=1", r.stdout, r.stderr)
        self.assertNotIn(host + "\n", r.stdout)
        self.assertIn("Permission denied", r.stderr)
        self.assertIn("root", r.stdout)

    def test_tcp_is_closed(self):
        code = ("import socket, sys\ns = socket.socket()\n"
                "try:\n    s.connect(('127.0.0.1', 9))\nexcept PermissionError:\n    print('DENIED')\n"
                "except OSError as e:\n    print('OPEN', e)\n")
        r = subprocess.run([sys.executable, "-I", "-S", CONFINE, self.tree, "--", sys.executable, "-I", "-c", code],
                           cwd=self.tree, capture_output=True, text=True, timeout=60)
        self.assertIn("DENIED", r.stdout, r.stdout + r.stderr)

    def test_a_merge_rule_beyond_the_tree_is_never_read(self):
        """Review round 3: the round-2 lock passed with Landlock removed (the
        local rrsync's --confine-root caught it). This drives the real rsync
        server directly under the confinement: an excluding rule in a file
        outside the tree must have no effect; without the confinement it does."""
        with open(os.path.join(self.tree, "a.txt"), "w") as f:
            f.write("a")
        with open(os.path.join(self._td.name, "rule"), "w") as f:
            f.write("- a.txt\n")

        def listing(confined):
            rsh = os.path.join(self._td.name, "rsh-%d" % confined)
            pre = '%s -I -S %s %s -- ' % (sys.executable, CONFINE, self.tree) if confined else ""
            write_exe(rsh, 'shift 2\ncd %s\nexec %s/usr/bin/rsync "$@"' % (self.tree, pre))
            r = subprocess.run(["rsync", "-r", "--list-only", "--filter=: ../rule", "-e", rsh, "x:./"],
                               capture_output=True, text=True, timeout=60)
            return r.stdout
        self.assertNotIn("a.txt", listing(False))      # the oracle works on this rsync
        self.assertIn("a.txt", listing(True))


class TestWiring(unittest.TestCase):
    def test_the_wrapper_and_the_cleanup_are_installed(self):
        files = dict(crg.guard_files())
        with open(confine.__file__) as f:
            self.assertEqual(files[fbm.FLEETBACKUP_CONFINE_PATH], f.read())
        self.assertEqual(files[fbm.FLEETBACKUP_RRSYNC_WRAPPER_PATH], fbm.render_fleetbackup_rrsync_wrapper())
        with open(acl.__file__) as f:
            self.assertEqual(files[fbm.FLEETBACKUP_CLEANUP_PATH], f.read())
        self.assertNotIn("/usr/local/lib/airuleset/fleetbackup-acl.sh", files)

    def test_the_push_leg_runs_after_quota_and_exits_last(self):
        s = crg.build_apply_script()
        leg = fbm.render_fleetbackup_push_block()
        self.assertEqual(s.count(leg), 1)
        self.assertLess(s.index("per-user ext4 disk quota"), s.index(leg))
        self.assertLess(s.index(leg), s.index("shared Playwright browsers"))
        self.assertTrue(s.rstrip("\n").endswith(fbm.FLEETBACKUP_DEFERRED_EXIT))
        self.assertNotIn("setfacl", leg)

    def test_the_production_values(self):
        w = fbm.render_fleetbackup_rrsync_wrapper()
        self.assertIn("exec /usr/bin/sudo -n -u \"$acct\" /bin/sh /usr/local/lib/airuleset/fleetbackup-rrsync\n", w)
        self.assertIn("/usr/bin/python3 -I -S /usr/local/lib/airuleset/fleetbackup-confine.py \"$r\" -- "
                      "/usr/bin/python3 -I /usr/bin/rrsync -ro \"$r\"\n", w)
        self.assertIn("r=/var/lib/fleetbackup/empty", w)
        self.assertIn("-I /usr/bin/rrsync -ro /var/lib/fleetbackup/accounts\n", w)
        self.assertNotIn("-ro /home\n", w)
        self.assertIn("me=$(/usr/bin/id -un)", w)
        self.assertEqual(fbm.authorized_key_line(), 'from="100.104.8.125",restrict,command="/bin/sh '
                         '/usr/local/lib/airuleset/fleetbackup-rrsync" ssh-ed25519 '
                         'AAAAC3NzaC1lZDI1NTE5AAAAIMzhgslnCx56OLBPtqRStknHDCCDlpWvLoNQkXVB5B3l '
                         'fleet-backup-manager@dev1')
        leg = fbm.render_fleetbackup_push_block(paused=("simap1",))
        self.assertIn("NOPASSWD: /bin/sh /usr/local/lib/airuleset/fleetbackup-rrsync", leg)
        self.assertIn('case " "simap1" " in', leg)
        self.assertIn("for P in /usr/local/lib/airuleset/fleetbackup-rrsync /usr/bin/rrsync "
                      "/usr/local/lib/airuleset/fleetbackup-acl-cleanup.py "
                      "/usr/local/lib/airuleset/fleetbackup-confine.py; do", leg)

    def test_the_quota_units_no_longer_carry_fleetbackup(self):
        for text in (crg.render_quota_ceiling_script(), crg.render_quota_ceiling_service(),
                     crg.render_quota_refresh_script()):
            self.assertNotIn("fleetbackup", text)
            self.assertNotIn("fb_rc", text)
        self.assertIn("TimeoutStartSec=%d\n" % (crgq.QUOTA_LOCK_WAIT_S + 300),
                      crg.render_quota_ceiling_service())
        self.assertNotIn("exec 9>&-", crg.render_quota_ceiling_script())

    def test_the_wrapper_parses_under_dash(self):
        r = subprocess.run(["dash", "-n"], input=fbm.render_fleetbackup_rrsync_wrapper(),
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)


if __name__ == "__main__":
    unittest.main()
