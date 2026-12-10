"""#1389 — subdev's fleetbackup login reads the two backup trees AS each account.

* the wrapper (both phases) against stub tools, then end to end with the real
  rsync client, the real /usr/bin/rrsync and a fake ssh + sudo;
* the one-off removal of #1387's ACLs against REAL ACLs on temp files (`nobody`
  stands in for fleetbackup: a named entry needs a resolvable uid);
* the push leg against stub system tools (never root, never a real account);
* the wiring: guard files, the apply order, the quota units free of fleetbackup.
"""
import errno
import io
import os
import pwd
import re
import shutil
import stat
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
            self.assertEqual(log, ["py -I %s -ro %s :: %s . %s :: home=unset me=unset"
                                   % (fbm.RRSYNC_PATH, self.accounts, LIST, path)])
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


def _setfacl(*args):
    subprocess.run(["setfacl", *args], check=True, capture_output=True)


def _acl(path, default=False):
    try:
        return acl.parse(os.getxattr(path, acl.DEFAULT if default else acl.ACCESS,
                                     follow_symlinks=False))
    except OSError as e:
        if e.errno == errno.ENODATA:
            return None
        raise


class TestAclCleanup(unittest.TestCase):
    """What #1387's renderer wrote, rebuilt with the same setfacl calls, then
    removed; `nobody` stands in for fleetbackup."""

    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.addCleanup(self._td.cleanup)
        self.root = os.path.join(self._td.name, "home")
        self.h = os.path.join(self.root, "david3")
        for d in ("uploads/sub", ".claude/work-products/cycles", "devel/proj"):
            os.makedirs(os.path.join(self.h, d))
        fb = "u:nobody"
        self.files = {}
        for rel, mode in (("uploads/a", 0o644), ("uploads/sub/p", 0o600),
                          (".claude/work-products/cycles/c", 0o640), ("devel/proj/x", 0o644),
                          (".claude/settings.json", 0o644), ("notes.txt", 0o644)):
            p = os.path.join(self.h, rel)
            with open(p, "w") as f:
                f.write(rel)
            os.chmod(p, mode)
        for p in (self.h, os.path.join(self.h, ".claude")):          # fb_apply + fb_traverse
            _setfacl("-P", "-n", "-d", "-m", fb + ":---,g::---,o::---", p)
            _setfacl("-P", "-m", "g::r-x," + fb + ":--x", p)
        for rel in ("devel", "notes.txt", ".claude/settings.json"):     # fb_close_kids
            _setfacl("-P", "-n", "-m", fb + ":---", os.path.join(self.h, rel))
        for tree in ("uploads", ".claude/work-products"):              # fb_tree
            for d, dirs, files in os.walk(os.path.join(self.h, tree)):
                _setfacl("-P", "-m", "g::---," + fb + ":r-x,d:" + fb + ":r-x,d:g::---,d:o::---", d)
                for name in files:
                    _setfacl("-P", "-n", "-m", fb + ":r--", os.path.join(d, name))
        os.makedirs(os.path.join(self.h, "newdir", "deeper"))           # born under the closed default
        with open(os.path.join(self.h, "newdir", "deeper", "n"), "w") as f:
            f.write("n")

    def run_cleanup(self, uid=NOBODY, **kw):
        out = io.StringIO()
        rc = acl.Cleanup(uid, out=out, **kw).run(self.root)
        return rc, out.getvalue()

    def test_every_entry_naming_fleetbackup_is_gone(self):
        rc, out = self.run_cleanup()
        self.assertEqual(rc, 0, out)
        for d, dirs, files in os.walk(self.root):
            for name in [""] + dirs + files:
                p = os.path.join(d, name) if name else d
                for default in (False, True):
                    entries = _acl(p, default) or []
                    self.assertNotIn(NOBODY, [i for t, _p, i in entries if t == acl.USER], p)
        self.assertRegex(out, r"cleaned=\d+ left=0 skipped=0 errors=0 pending=0")

    def test_acls_collapse_back_to_mode_bits_never_wider(self):
        self.run_cleanup()
        for rel, mode in (("uploads/a", 0o644), ("uploads/sub/p", 0o600),
                          ("notes.txt", 0o644), (".claude/work-products/cycles/c", 0o640)):
            p = os.path.join(self.h, rel)
            self.assertIsNone(_acl(p), rel)
            self.assertEqual(stat.S_IMODE(os.stat(p).st_mode), mode, rel)
        for rel in ("", ".claude", "uploads", "newdir", "newdir/deeper"):
            self.assertIsNone(_acl(os.path.join(self.h, rel)), rel)
        for rel in ("", ".claude"):                    # #1387 created these defaults: gone
            self.assertIsNone(_acl(os.path.join(self.h, rel), default=True), rel)
        for rel in ("uploads", "newdir", "newdir/deeper"):
            # review round 1: elsewhere the base entries stay (a tenant may have
            # set them since); only ours and the mask go, nothing widens
            default = _acl(os.path.join(self.h, rel), default=True)
            self.assertEqual([t for t, _p, _i in default], [1, acl.GROUP_OBJ, 0x20], rel)
            self.assertEqual([p for t, p, _i in default if t != 1], [0, 0], rel)
        # the closed default had stripped group/other from what was born under it:
        # never re-opened (unknowable, the restrictive state stays)
        self.assertEqual(stat.S_IMODE(os.stat(os.path.join(self.h, "newdir", "deeper", "n")).st_mode)
                         & 0o077, 0)
        self.assertEqual(stat.S_IMODE(os.stat(os.path.join(self.h, "uploads")).st_mode) & 0o070, 0)

    def test_a_tree_dir_without_our_default_is_still_walked(self):
        """#1387 could not set its default on an immutable tree dir, but did
        grant the files below it: the trees are walked in full."""
        _setfacl("-k", os.path.join(self.h, "uploads", "sub"))
        self.run_cleanup()
        self.assertIsNone(_acl(os.path.join(self.h, "uploads", "sub", "p")))

    def test_a_home_default_the_tenant_changed_keeps_its_base(self):
        """Review round 2: the whole default goes only in #1387's exact shape;
        a tenant that opened it since keeps its own base entries."""
        _setfacl("-d", "-m", "o::r-x", self.h)
        self.run_cleanup()
        default = _acl(self.h, default=True)
        self.assertEqual([(t, p) for t, p, _i in default if t != 1], [(acl.GROUP_OBJ, 0), (acl.OTHER, 5)])

    def test_a_narrowed_mask_is_never_widened(self):
        p = os.path.join(self.h, "uploads", "a")
        os.chmod(p, 0o604)                       # with an ACL, chmod narrows the MASK only
        self.run_cleanup()
        self.assertEqual(stat.S_IMODE(os.stat(p).st_mode), 0o604)

    def test_a_foreign_acl_is_never_touched(self):
        q = os.path.join(self.h, "devel", "proj", "x")               # never named fleetbackup
        _setfacl("-m", "u:daemon:rw-", q)
        before = os.getxattr(q, acl.ACCESS)
        p = os.path.join(self.h, "uploads", "a")                     # a foreign entry next to ours
        _setfacl("-n", "-m", "u:daemon:rw-,m::r--", p)
        d = os.path.join(self.h, "uploads", "sub")
        _setfacl("-m", "d:u:daemon:r-x", d)
        self.run_cleanup()
        self.assertEqual(os.getxattr(q, acl.ACCESS), before)
        entries = _acl(p)
        self.assertIn((acl.USER, 6, pwd.getpwnam("daemon").pw_uid), entries)
        self.assertIn((acl.MASK, 4, 0xFFFFFFFF), entries)            # mask kept: daemon stays r--
        self.assertNotIn(NOBODY, [i for _t, _p, i in entries])
        default = _acl(d, default=True)
        self.assertIn(pwd.getpwnam("daemon").pw_uid, [i for _t, _p, i in default])
        self.assertNotIn(NOBODY, [i for _t, _p, i in default])

    def test_a_dir_outside_the_inheritance_is_not_walked(self):
        """devel was closed by #1387 but kept no default: nothing below it can
        carry an entry of ours, and a tenant's big tree is never walked."""
        x = os.path.join(self.h, "devel", "proj", "x")
        _setfacl("-m", "u:nobody:r--", x)        # not #1387's: devel/proj was never touched
        self.run_cleanup()
        self.assertIn(NOBODY, [i for _t, _p, i in _acl(x)])
        self.assertIsNone(_acl(os.path.join(self.h, "devel")))

    def test_symlinks_are_never_followed(self):
        outside = os.path.join(self._td.name, "outside")
        os.makedirs(outside)
        target = os.path.join(outside, "t")
        with open(target, "w") as f:
            f.write("t")
        _setfacl("-m", "u:nobody:r--", target, outside)
        os.symlink(outside, os.path.join(self.h, "uploads", "link"))
        os.symlink(target, os.path.join(self.h, "uploads", "flink"))
        self.run_cleanup()
        self.assertIn(NOBODY, [i for _t, _p, i in _acl(target)])
        self.assertIn(NOBODY, [i for _t, _p, i in _acl(outside)])

    def test_an_immutable_inode_is_counted_never_a_failure(self):
        cycles = os.path.join(self.h, ".claude", "work-products", "cycles")
        ino = os.stat(cycles).st_ino

        def refusing(real):
            def call(path, *a, **kw):
                if os.stat(path).st_ino == ino:       # the kernel's answer for an `i` inode
                    raise PermissionError(errno.EPERM, "Operation not permitted")
                return real(path, *a, **kw)
            return call
        with mock.patch.object(acl.os, "setxattr", refusing(os.setxattr)), \
                mock.patch.object(acl.os, "removexattr", refusing(os.removexattr)):
            rc, out = self.run_cleanup()
        self.assertEqual(rc, 0, out)
        self.assertIn("left=2 ", out)                  # its access and its default ACL
        self.assertIn("left %r" % cycles, out)
        self.assertIsNone(_acl(os.path.join(cycles, "c")))           # what is below still cleaned

    def test_an_unexpected_write_error_fails(self):
        def broken(path, *a, **kw):
            raise OSError(errno.EIO, "Input/output error")
        with mock.patch.object(acl.os, "setxattr", broken):
            rc, out = self.run_cleanup()
        self.assertEqual(rc, 1)
        self.assertRegex(out, r"errors=[1-9]")

    def test_a_second_run_changes_nothing(self):
        self.run_cleanup()
        rc, out = self.run_cleanup()
        self.assertEqual(rc, 0)
        self.assertIn("cleaned=0 left=0 skipped=0 errors=0 pending=0", out)

    def test_the_root_listing_and_other_entries(self):
        other = os.path.join(self.root, "ghalarm")                   # fb_foreign_homes' deny
        os.makedirs(other)
        _setfacl("-n", "-m", "u:nobody:---", other)
        loose = os.path.join(self.root, "file")
        with open(loose, "w") as f:
            f.write("x")
        _setfacl("-n", "-m", "u:nobody:---", loose)
        self.run_cleanup()
        self.assertIsNone(_acl(other))
        self.assertIsNone(_acl(loose))

    def test_a_swapped_inode_is_never_written(self):
        """The walk opens relative to the parent fd and checks the inode it
        chose: a path renamed between lstat and open is skipped."""
        c = acl.Cleanup(NOBODY, out=io.StringIO())
        real_open = acl.os.open
        a = os.path.join(self.h, "uploads", "a")
        side = os.path.join(self._td.name, "side")
        with open(side, "w") as f:
            f.write("s")
        _setfacl("-m", "u:nobody:r--", side)

        def swapping_open(name, flags, *args, **kw):
            if name == "a":
                os.rename(a, a + ".old")
                os.link(side, a)
            return real_open(name, flags, *args, **kw)
        with mock.patch.object(acl.os, "open", swapping_open):
            c.run(self.root)
        self.assertIn(NOBODY, [i for _t, _p, i in _acl(side)])

    def test_the_script_runs_standalone(self):
        state = os.path.join(self._td.name, "state")
        os.makedirs(state)
        r = subprocess.run([sys.executable, "-I", "-S", acl.__file__, self.root, str(NOBODY), state, "30"],
                           capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertRegex(r.stdout, r"fleetbackup-acl-cleanup: cleaned=[1-9]\d* left=0")
        self.assertIsNone(_acl(self.h))
        self.assertEqual(os.listdir(state), ["david3"])
        for bad in ([self.root, "0", state, "30"], [self.root, str(NOBODY)]):
            r = subprocess.run([sys.executable, "-I", "-S", acl.__file__, *bad],
                               capture_output=True, text=True, timeout=60)
            self.assertNotEqual(r.returncode, 0, bad)

    def test_a_finished_home_is_never_walked_again(self):
        state = os.path.join(self._td.name, "state")
        os.makedirs(state)
        self.run_cleanup(state=state, budget=30)
        self.assertEqual(os.listdir(state), ["david3"])
        _setfacl("-m", "u:nobody:r--", os.path.join(self.h, "uploads", "a"))
        rc, out = self.run_cleanup(state=state, budget=30)
        self.assertIn("cleaned=0 ", out)
        self.assertIn(NOBODY, [i for _t, _p, i in _acl(os.path.join(self.h, "uploads", "a"))])

    def test_every_home_gets_its_share_of_the_budget(self):
        """Review round 1: one tenant's huge (or growing) tree starved every home
        sorted after it, run after run."""
        other = os.path.join(self.root, "zzz")
        os.makedirs(other)
        _setfacl("-m", "u:nobody:--x", other)
        state = os.path.join(self._td.name, "state")
        os.makedirs(state)
        ticks = iter(range(0, 10 ** 6))

        def clock():                     # david3's walk costs one tick per inode visit
            return next(ticks)
        rc, out = self.run_cleanup(state=state, budget=20, clock=clock)
        self.assertEqual(rc, 0, out)
        self.assertIn("pending=1", out)
        self.assertNotIn("david3", os.listdir(state))
        self.assertIsNone(_acl(other))
        self.assertEqual(os.listdir(state), ["zzz"])
        self.assertIsNone(_acl(self.h))          # the home's own entries go first anyway
        self.assertIsNone(_acl(self.h, default=True))

    def test_a_walk_stops_at_the_depth_cap_and_keeps_the_inheritance(self):
        d = os.path.join(self.h, "newdir")
        for _ in range(acl.MAX_DEPTH + 3):
            d = os.path.join(d, "d")
            os.mkdir(d)
        state = os.path.join(self._td.name, "state")
        os.makedirs(state)
        rc, out = self.run_cleanup(state=state, budget=30)
        self.assertEqual(rc, 0, out)
        self.assertIn("deeper than %d" % acl.MAX_DEPTH, out)
        self.assertEqual(os.listdir(state), [])                       # retried next push
        self.assertIn(NOBODY, [i for _t, _p, i in _acl(os.path.join(self.h, "newdir"), default=True)])
        self.assertIsNone(_acl(os.path.join(self.h, "uploads", "a")))

    def test_another_filesystem_is_never_entered(self):
        real = os.stat
        mnt = os.path.join(self.h, "uploads", "sub")

        def other_dev(path, *a, **kw):
            st = real(path, *a, **kw)
            if path == "sub" and kw.get("dir_fd") is not None:
                return type("S", (), {"st_mode": st.st_mode, "st_dev": st.st_dev + 1,
                                      "st_ino": st.st_ino})()
            return st
        with mock.patch.object(acl.os, "stat", other_dev):
            self.run_cleanup()
        self.assertIn(NOBODY, [i for _t, _p, i in _acl(mnt)])
        self.assertIn(NOBODY, [i for _t, _p, i in _acl(os.path.join(mnt, "p"))])

    def test_a_path_swapped_for_a_symlink_is_never_followed(self):
        outside = os.path.join(self._td.name, "victim")
        with open(outside, "w") as f:
            f.write("v")
        _setfacl("-m", "u:nobody:r--", outside)
        a = os.path.join(self.h, "uploads", "a")
        real_open = acl.os.open

        def swapping_open(name, flags, *args, **kw):
            if name == "a":
                os.rename(a, a + ".old")
                os.symlink(outside, a)
            return real_open(name, flags, *args, **kw)
        with mock.patch.object(acl.os, "open", swapping_open):
            self.run_cleanup()
        self.assertIn(NOBODY, [i for _t, _p, i in _acl(outside)])

    def test_an_inode_that_vanished_is_not_an_error(self):
        def gone(path, *a, **kw):
            raise FileNotFoundError(errno.ENOENT, "No such file or directory")
        with mock.patch.object(acl.os, "setxattr", gone), mock.patch.object(acl.os, "removexattr", gone):
            rc, out = self.run_cleanup()
        self.assertEqual(rc, 0, out)
        self.assertIn("errors=0", out)

    def test_a_long_path_is_cut_in_the_log(self):
        d = os.path.join(self.h, "uploads", "x" * 250)
        os.mkdir(d)
        _setfacl("-m", "u:nobody:r-x", d)
        with mock.patch.object(acl.os, "setxattr", side_effect=PermissionError(errno.EPERM, "x")):
            rc, out = self.run_cleanup()
        self.assertTrue(all(len(ln) < 400 for ln in out.splitlines()), out)


class TestAclFormat(unittest.TestCase):
    def test_parse_refuses_anything_but_a_version_2_acl(self):
        for raw in (b"", b"\x02\x00\x00", b"\x01\x00\x00\x00" + b"\x01\x00\x06\x00\xff\xff\xff\xff",
                    b"\x02\x00\x00\x00\x01"):
            with self.assertRaises(ValueError):
                acl.parse(raw)

    def test_without_fb(self):
        base = [(1, 7, 0xFFFFFFFF), (acl.GROUP_OBJ, 5, 0xFFFFFFFF), (0x20, 5, 0xFFFFFFFF)]
        ours = base[:1] + [(acl.USER, 5, 99)] + base[1:2] + [(acl.MASK, 1, 0xFFFFFFFF)] + base[2:]
        self.assertIsNone(acl.without_fb(base, 99, False))
        self.assertEqual(acl.without_fb(ours, 99, False),
                         [(1, 7, 0xFFFFFFFF), (acl.GROUP_OBJ, 1, 0xFFFFFFFF), (0x20, 5, 0xFFFFFFFF)])
        self.assertEqual(acl.without_fb(ours, 99, True, whole=True),     # group:: r-x: not #1387's
                         [(1, 7, 0xFFFFFFFF), (acl.GROUP_OBJ, 5, 0xFFFFFFFF), (0x20, 5, 0xFFFFFFFF)])
        closed = [(1, 7, 0xFFFFFFFF), (acl.USER, 0, 99), (acl.GROUP_OBJ, 0, 0xFFFFFFFF),
                  (acl.MASK, 0, 0xFFFFFFFF), (0x20, 0, 0xFFFFFFFF)]
        self.assertEqual(acl.without_fb(closed, 99, True, whole=True), [])
        self.assertEqual(acl.without_fb(ours, 99, True),              # base entries kept
                         [(1, 7, 0xFFFFFFFF), (acl.GROUP_OBJ, 5, 0xFFFFFFFF), (0x20, 5, 0xFFFFFFFF)])
        foreign = ours[:2] + [(acl.USER, 4, 7)] + ours[2:]
        self.assertEqual(acl.without_fb(foreign, 99, False), [e for e in foreign if e[2] != 99])
        self.assertEqual(acl.without_fb(foreign, 99, True, whole=True), [e for e in foreign if e[2] != 99])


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
        self.assertEqual(confine.handled_rights(1), (1 << 13) - 1)
        self.assertEqual(confine.handled_rights(3), (1 << 15) - 1)
        self.assertEqual(confine.handled_rights(5), (1 << 16) - 1)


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
              '[ "$1" != show ] || echo "${FBT_ACTIVE:-inactive}"' % log)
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
