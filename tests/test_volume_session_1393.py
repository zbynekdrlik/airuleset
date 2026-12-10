"""#1393 — Claude Code session data on the box's data volume.

The gk root disk filled with LIVE session data: each session's scratch
(`/tmp/claude-<uid>`) and `~/.claude/projects`. The fix (design on #1393):

  * the managed launcher exports `CLAUDE_CODE_TMPDIR=<mount>/tmp-<user>` at
    EVERY launch, only when the declared volume is mounted and the dir is a
    real, own, writable directory (Claude Code aborts when its temp dir cannot
    be created, so a stale value would stop every new session);
  * `install` creates that dir (0700, owned by the account, `sudo -n`) only on
    a mounted volume;
  * ONE helper returns every per-uid scratch root of the account (legacy /tmp,
    the volume, `$CLAUDE_CODE_TMPDIR`) and every scratch reader walks them all;
  * `~/.claude/projects` joins the gk relocate list, and a `~/` relocation
    proceeds only while no `claude` process of the account runs.
"""

import os
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase, main, mock

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
import airuleset  # noqa: E402
import cli_claude_scripts  # noqa: E402
import cli_disk_guard_root as dg  # noqa: E402
import cli_fleet  # noqa: E402
import cli_scratch_sweep  # noqa: E402
import cli_volume_session as vs  # noqa: E402

DAY = 86400
UUID_A = "aaaaaaaa-1111-2222-3333-444444444444"


def _tmp(tc, prefix="vs1393-"):
    d = tempfile.mkdtemp(prefix=prefix)
    tc.addCleanup(shutil.rmtree, d, True)
    return Path(d)


def _old_file(path, age_days, now):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x" * 1024)
    t = now - age_days * DAY
    os.utime(path, (t, t))


# --------------------------------------------------------------------------- #
# The one roots helper.
# --------------------------------------------------------------------------- #
class TestScratchRoots(TestCase):
    def test_legacy_volume_and_env_roots_in_order(self):
        roots = vs.claude_scratch_roots(
            uid=1234, decl={"mount": "/mnt/v"}, user="gk",
            environ={"CLAUDE_CODE_TMPDIR": "/x/t"})
        self.assertEqual([str(r) for r in roots],
                         ["/tmp/claude-1234", "/mnt/v/tmp-gk/claude-1234",
                          "/x/t/claude-1234"])

    def test_no_declaration_no_env_is_only_legacy(self):
        roots = vs.claude_scratch_roots(uid=7, decl=None, user="u", environ={})
        self.assertEqual([str(r) for r in roots], ["/tmp/claude-7"])

    def test_relative_env_ignored_and_duplicate_env_deduped(self):
        roots = vs.claude_scratch_roots(
            uid=7, decl={"mount": "/mnt/v/"}, user="u",
            environ={"CLAUDE_CODE_TMPDIR": "/mnt/v/tmp-u"})
        self.assertEqual([str(r) for r in roots],
                         ["/tmp/claude-7", "/mnt/v/tmp-u/claude-7"])
        roots = vs.claude_scratch_roots(uid=7, decl=None, user="u",
                                        environ={"CLAUDE_CODE_TMPDIR": "rel/x"})
        self.assertEqual([str(r) for r in roots], ["/tmp/claude-7"])

    def test_tmp_dir_seam_is_exactly_one_root(self):
        # every existing test passes tmp_dir= and expects exactly that root,
        # whatever the box declares or the environment says.
        with mock.patch.dict(os.environ, {"CLAUDE_CODE_TMPDIR": "/x/t"}):
            self.assertEqual(vs.scratch_roots(tmp_dir="/s", uid=5),
                             [Path("/s/claude-5")])
        self.assertEqual(vs.scratch_roots(roots=["/a", "/b"]),
                         [Path("/a"), Path("/b")])

    def test_production_default_walks_every_root(self):
        with mock.patch.object(vs, "claude_scratch_roots",
                               return_value=[Path("/r1"), Path("/r2")]) as m:
            self.assertEqual(vs.scratch_roots(), [Path("/r1"), Path("/r2")])
        m.assert_called_once()

    def test_volume_tmpdir_formula(self):
        self.assertEqual(vs.volume_tmpdir({"mount": "/mnt/gk-vol1"}, "gatekeeper"),
                         "/mnt/gk-vol1/tmp-gatekeeper")
        self.assertIsNone(vs.volume_tmpdir(None, "gatekeeper"))
        self.assertIsNone(vs.volume_tmpdir({"mount": ""}, "gatekeeper"))


# --------------------------------------------------------------------------- #
# Every scratch reader walks every root (a missing root is ignored).
# --------------------------------------------------------------------------- #
class TestReadersWalkAllRoots(TestCase):
    def setUp(self):
        self.base = _tmp(self)
        self.uid = os.getuid()
        self.now = time.time()
        self.legacy = self.base / "tmp" / ("claude-%d" % self.uid)
        self.volume = self.base / "vol" / "tmp-u" / ("claude-%d" % self.uid)
        self.missing = self.base / "gone" / ("claude-%d" % self.uid)
        self.roots = [self.legacy, self.volume, self.missing]
        (self.base / "noproc").mkdir()   # an empty, READABLE /proc: no live holder

    def test_scratch_sweep_discovers_both_roots(self):
        _old_file(self.legacy / "old-a.txt", 10, self.now)
        _old_file(self.volume / "old-b.txt", 10, self.now)
        rows = cli_scratch_sweep.discover_claude_scratch_candidates(
            uid=self.uid, now=self.now, min_age_days=7, roots=self.roots,
            proc_dir=str(self.base / "noproc"))
        found = {Path(r["path"]).name: r for r in rows if r.get("path")}
        self.assertIn("old-a.txt", found)
        self.assertIn("old-b.txt", found)
        self.assertIsNone(found["old-a.txt"]["reason"])
        self.assertIsNone(found["old-b.txt"]["reason"])

    def test_scratch_sweep_deletes_from_the_volume_root(self):
        _old_file(self.volume / "old-b.txt", 10, self.now)
        res = cli_scratch_sweep.sweep_claude_scratch(
            uid=self.uid, now=self.now, min_age_days=7, force=True,
            log_path=self.base / "log", state_path=self.base / "state",
            proc_dir=str(self.base / "noproc"),
            candidates=cli_scratch_sweep.discover_claude_scratch_candidates(
                uid=self.uid, now=self.now, min_age_days=7, roots=self.roots,
                proc_dir=str(self.base / "noproc")))
        self.assertTrue(any(r.get("removed") for r in res))
        self.assertFalse((self.volume / "old-b.txt").exists())

    def test_scratch_sweep_default_uses_the_roots_helper(self):
        _old_file(self.volume / "old-b.txt", 10, self.now)
        with mock.patch.object(vs, "claude_scratch_roots", return_value=self.roots):
            rows = cli_scratch_sweep.discover_claude_scratch_candidates(
                uid=self.uid, now=self.now, min_age_days=7,
                proc_dir=str(self.base / "noproc"))
        self.assertIn("old-b.txt", {Path(r["path"]).name for r in rows if r.get("path")})

    def test_session_scratch_rung_walks_both_roots(self):
        from watchdog.disk_guard_runner import discover_session_scratch
        for root in (self.legacy, self.volume):
            (root / "ck" / UUID_A / "scratchpad").mkdir(parents=True)
        rows = discover_session_scratch(
            uid=self.uid, now=self.now, proc_dir=str(self.base / "noproc"),
            transcript_age_hours=24, home=str(self.base / "home"),
            roots=self.roots)
        paths = {r.get("path") for r in rows}
        self.assertIn(str(self.legacy / "ck" / UUID_A), paths)
        self.assertIn(str(self.volume / "ck" / UUID_A), paths)

    def test_session_scratch_default_uses_the_roots_helper(self):
        from watchdog.disk_guard_runner import discover_session_scratch
        (self.volume / "ck" / UUID_A / "scratchpad").mkdir(parents=True)
        with mock.patch.object(vs, "claude_scratch_roots", return_value=self.roots):
            rows = discover_session_scratch(
                uid=self.uid, now=self.now, proc_dir=str(self.base / "noproc"),
                home=str(self.base / "home"))
        self.assertIn(str(self.volume / "ck" / UUID_A), {r.get("path") for r in rows})

    def test_scratch_worktrees_walk_both_roots(self):
        from watchdog.disk_guard_shared_stream import discover_scratch_worktrees
        for root in (self.legacy, self.volume):
            (root / "ck" / UUID_A / "scratchpad" / "wt1").mkdir(parents=True)
        rows = discover_scratch_worktrees(uid=self.uid, now=self.now,
                                          roots=self.roots)
        paths = {r.get("path") for r in rows}
        self.assertIn(str(self.legacy / "ck" / UUID_A / "scratchpad" / "wt1"), paths)
        self.assertIn(str(self.volume / "ck" / UUID_A / "scratchpad" / "wt1"), paths)

    def test_quota_drift_du_covers_existing_roots_only(self):
        from watchdog import disk_guard_quota as dq
        self.legacy.mkdir(parents=True)
        self.volume.mkdir(parents=True)
        seen = []

        def du(paths):
            seen.append(list(paths))
            return 1024
        status = {"quota_drift": {"ts": self.now - 10 * dq.QUOTA_DRIFT_INTERVAL_S}}
        q = SimpleNamespace(usage=(4096, 0, 0))
        dq.maybe_update_quota_drift(status, self.base / "home", self.now, q,
                                    du_fn=du, scratch_roots=self.roots)
        self.assertEqual(seen, [[str(self.base / "home"), str(self.legacy),
                                 str(self.volume)]])


# --------------------------------------------------------------------------- #
# The launcher decides at EVERY launch.
# --------------------------------------------------------------------------- #
def _stub_mountpoint(binp, rc):
    binp.mkdir(parents=True, exist_ok=True)
    p = binp / "mountpoint"
    p.write_text("#!/bin/bash\nexit %d\n" % rc)
    p.chmod(0o755)


class TestLauncherBlock(TestCase):
    def setUp(self):
        self.base = _tmp(self)
        self.mount = self.base / "mnt"
        self.mount.mkdir()
        self.decl = {"mount": str(self.mount)}
        self.dir = Path(vs.volume_tmpdir(self.decl, "u"))

    def _run(self, mounted=True, preset=None):
        binp = self.base / ("bin%d" % int(mounted))
        _stub_mountpoint(binp, 0 if mounted else 1)
        script = ("set -euo pipefail\n" + vs.launcher_block(self.decl, "u")
                  + '\nprintf "%s" "${CLAUDE_CODE_TMPDIR:-}"\n')
        env = {"PATH": "%s:/usr/bin:/bin" % binp, "HOME": str(self.base)}
        if preset is not None:
            env["CLAUDE_CODE_TMPDIR"] = preset
        r = subprocess.run(["bash", "-c", script], capture_output=True,
                           text=True, env=env, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout

    def test_exports_when_mounted_and_dir_is_own(self):
        self.dir.mkdir(mode=0o700)
        self.assertEqual(self._run(), str(self.dir))

    def test_keeps_tmp_when_not_mounted(self):
        self.dir.mkdir(mode=0o700)
        self.assertEqual(self._run(mounted=False), "")

    def test_keeps_tmp_when_dir_missing(self):
        self.assertEqual(self._run(), "")

    def test_keeps_tmp_when_dir_is_a_symlink(self):
        real = self.base / "elsewhere"
        real.mkdir()
        os.symlink(real, self.dir)
        self.assertEqual(self._run(), "")

    def test_keeps_tmp_when_dir_not_writable_or_not_own(self):
        # non-root: a 0500 own dir fails `-w`. root (the CI container) ignores
        # the mode, so there the dir is handed to another uid: `-O` fails.
        self.dir.mkdir(mode=0o500)
        self.addCleanup(os.chmod, self.dir, 0o700)
        if os.geteuid() == 0:
            os.chown(self.dir, 65534, 65534)
        self.assertEqual(self._run(), "")

    def test_owner_check_is_rendered(self):
        # `-O` cannot fail for a non-root test's own dir; pin it in the block.
        self.assertIn("[ -O %s ]" % self.dir, vs.launcher_block(self.decl, "u"))

    def test_a_preset_value_is_kept(self):
        self.dir.mkdir(mode=0o700)
        self.assertEqual(self._run(preset="/own/choice"), "/own/choice")

    def test_no_declaration_renders_nothing(self):
        self.assertEqual(vs.launcher_block(None, "u"), "")

    def test_rendered_launcher_carries_the_block_only_with_a_declaration(self):
        with mock.patch.object(vs, "_box_decl", return_value=self.decl), \
                mock.patch.object(vs, "account_name", return_value="u"):
            with_decl = cli_claude_scripts.render_claude_launch_script()
        with mock.patch.object(vs, "_box_decl", return_value=None):
            without = cli_claude_scripts.render_claude_launch_script()
        self.assertIn("export CLAUDE_CODE_TMPDIR=%s" % self.dir, with_decl)
        self.assertNotIn("CLAUDE_CODE_TMPDIR", without)
        self.assertNotIn("{{", with_decl)
        # the block sits before the first exec (it must reach every mode)
        self.assertLess(with_decl.index("CLAUDE_CODE_TMPDIR"),
                        with_decl.index('case "$mode" in'))
        for text in (with_decl, without):
            r = subprocess.run(["bash", "-n"], input=text, text=True,
                               capture_output=True)
            self.assertEqual(r.returncode, 0, r.stderr)


# --------------------------------------------------------------------------- #
# install creates the dir only on a mounted volume.
# --------------------------------------------------------------------------- #
class _Run:
    def __init__(self, make=None, rc=0):
        self.calls, self.make, self.rc = [], make, rc

    def __call__(self, argv, **kw):
        self.calls.append(list(argv))
        if "install" in argv and self.make is not None and self.rc == 0:
            self.make.mkdir(mode=0o700)
        return SimpleNamespace(returncode=self.rc if "install" in argv else 0,
                               stdout="", stderr="")


class TestEnsureVolumeTmpdir(TestCase):
    def setUp(self):
        self.base = _tmp(self)
        self.decl = {"mount": str(self.base)}
        self.dir = Path(vs.volume_tmpdir(self.decl, "u"))

    def test_no_declaration_is_none(self):
        run = _Run()
        self.assertIsNone(vs.ensure_volume_tmpdir(decl=None, user="u", run=run))
        self.assertEqual(run.calls, [])

    def test_unmounted_volume_never_creates(self):
        run = _Run(make=self.dir)
        msg = vs.ensure_volume_tmpdir(decl=self.decl, user="u", run=run,
                                      ismount=lambda p: False)
        self.assertEqual(run.calls, [])
        self.assertIn("not mounted", msg)
        self.assertFalse(self.dir.exists())

    def test_mounted_missing_dir_is_created_0700_own(self):
        run = _Run(make=self.dir)
        msg = vs.ensure_volume_tmpdir(decl=self.decl, user="u", run=run,
                                      ismount=lambda p: True)
        install = [c for c in run.calls if "install" in c]
        self.assertEqual(install, [["sudo", "-n", "install", "-d", "-m", "0700",
                                    "-o", str(os.getuid()), "-g", str(os.getgid()),
                                    str(self.dir)]])
        self.assertIn("created", msg)

    def test_existing_own_dir_is_ready_without_sudo(self):
        self.dir.mkdir(mode=0o700)
        run = _Run()
        msg = vs.ensure_volume_tmpdir(decl=self.decl, user="u", run=run,
                                      ismount=lambda p: True)
        self.assertEqual(run.calls, [])
        self.assertIn("ready", msg)

    def test_a_symlink_in_place_is_refused(self):
        os.symlink(self.base, self.dir)
        run = _Run()
        msg = vs.ensure_volume_tmpdir(decl=self.decl, user="u", run=run,
                                      ismount=lambda p: True)
        self.assertEqual(run.calls, [])
        self.assertIn("WARN", msg)

    def test_failed_sudo_is_a_non_fatal_line(self):
        run = _Run(make=self.dir, rc=1)
        msg = vs.ensure_volume_tmpdir(decl=self.decl, user="u", run=run,
                                      ismount=lambda p: True)
        self.assertIn("WARN", msg)
        self.assertFalse(self.dir.exists())

    def test_install_prints_the_tmpdir_line_through_the_leaf(self):
        import inspect
        src = inspect.getsource(airuleset.cmd_install)
        self.assertIn("from cli_volume_session import volume_install_step", src)
        with mock.patch.object(vs, "ensure_volume_tmpdir", return_value="volume tmpdir: X"), \
                mock.patch.object(dg, "volume_install_status", return_value="volume: Y"):
            self.assertEqual(vs.volume_install_step(), "volume tmpdir: X\n  volume: Y")
        with mock.patch.object(vs, "ensure_volume_tmpdir", return_value=None), \
                mock.patch.object(dg, "volume_install_status", return_value="volume: Y"):
            self.assertEqual(vs.volume_install_step(), "volume: Y")


# --------------------------------------------------------------------------- #
# ~/.claude/projects relocation with the live-use guard (rendered script run
# hermetically under a temp root with a stub `pgrep`).
# --------------------------------------------------------------------------- #
HOME = "/home/gatekeeper"
DECL = {"by_id": "scsi-x", "mount": "/mnt/gk-vol1",
        "relocate": ["~/.claude/projects", "/srv/data"]}


class TestProjectsRelocationGuard(TestCase):
    def _setup(self, pgrep_rcs):
        d = _tmp(self)
        self.root = str(d / "root")
        os.makedirs(self.root + "/etc")
        Path(self.root + "/etc/fstab").write_text("# fstab\n")
        for p in (HOME + "/.claude/projects/-k/s.jsonl", "/srv/data/f"):
            Path(self.root + p).parent.mkdir(parents=True, exist_ok=True)
            Path(self.root + p).write_text("line\n")
        binp = d / "bin"
        binp.mkdir()
        self.log = d / "calls.log"
        rcs = d / "pgrep.rcs"
        rcs.write_text("".join("%d\n" % rc for rc in pgrep_rcs))

        def w(name, body):
            (binp / name).write_text("#!/bin/bash\n" + body)
            (binp / name).chmod(0o755)
        w("findmnt", "exit 0\n")
        w("mount", "exit 0\n")
        w("rsync", 'echo "rsync $*" >> "%s"\nmkdir -p "${@: -1}"\n'
          'cp -a "${@: -2:1}". "${@: -1}"\n' % self.log)
        # pops the first queued rc per call; an empty queue means "no session"
        w("pgrep", 'echo "pgrep $*" >> "%s"\nrc=$(head -n1 "%s")\n'
          'sed -i 1d "%s"\nexit "${rc:-1}"\n' % (self.log, rcs, rcs))
        script = dg.render_volume_setup_script(DECL, home=HOME, root=self.root,
                                               user="gatekeeper")
        sp = d / "s.sh"
        sp.write_text(script)
        env = dict(os.environ, PATH="%s:%s" % (binp, os.environ["PATH"]))
        r = subprocess.run(["bash", str(sp)], capture_output=True, text=True,
                           env=env, timeout=60)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.orig = Path(self.root + HOME + "/.claude/projects")
        self.target = Path(self.root + "/mnt/gk-vol1/projects")
        return r.stdout, (self.log.read_text() if self.log.exists() else "")

    def _aside(self):
        return [p for p in self.orig.parent.iterdir()
                if p.name.startswith("projects.relocated-")]

    def test_running_session_skips_and_keeps_the_original(self):
        out, calls = self._setup([0])
        self.assertIn("projects relocation SKIPPED", out)
        self.assertFalse(self.orig.is_symlink())
        self.assertTrue((self.orig / "-k" / "s.jsonl").is_file())
        self.assertEqual(self._aside(), [])
        self.assertNotIn("/.claude/projects/", calls.replace("pgrep", ""))
        self.assertIn("pgrep -u gatekeeper -x claude", calls)

    def test_pgrep_error_is_not_a_green_light(self):
        out, _ = self._setup([2])
        self.assertIn("projects relocation SKIPPED", out)
        self.assertFalse(self.orig.is_symlink())

    def test_no_session_relocates(self):
        out, calls = self._setup([1, 1, 1])
        self.assertIn("projects relocated", out)
        self.assertTrue(self.orig.is_symlink())
        self.assertEqual(os.readlink(self.orig), str(self.target))
        self.assertTrue((self.target / "-k" / "s.jsonl").is_file())
        self.assertEqual(len(self._aside()), 1)
        self.assertEqual(calls.count("pgrep"), 3)   # before, after, after the catch-up copy

    def test_session_started_during_copy_aborts_before_the_move(self):
        out, _ = self._setup([1, 0])
        self.assertIn("projects relocation ABORTED", out)
        self.assertFalse(self.orig.is_symlink())
        self.assertTrue((self.orig / "-k" / "s.jsonl").is_file())
        self.assertEqual(self._aside(), [])

    def test_absolute_entry_keeps_the_unguarded_path(self):
        out, calls = self._setup([0])
        self.assertIn("data relocated", out)
        self.assertTrue(Path(self.root + "/srv/data").is_symlink())
        self.assertEqual(calls.count("pgrep"), 1)   # only the projects entry

    def test_render_defaults_user_to_the_invoking_account(self):
        import pwd
        me = pwd.getpwuid(os.getuid()).pw_name
        s = dg.render_volume_setup_script(DECL, home=HOME, root="/r")
        self.assertIn("pgrep -u %s -x claude" % me, s)


class TestGatekeeperDeclaration(TestCase):
    def test_projects_joins_the_gk_relocate_list(self):
        gk = [h for h in cli_fleet.REMOTE_HOSTS if h.get("name") == "gatekeeper"][0]
        self.assertIn("~/.claude/projects", gk["volume"]["relocate"])


class TestLeafHygiene(TestCase):
    def test_leaf_imports_no_facade(self):
        src = (REPO / "cli_volume_session.py").read_text()
        self.assertNotIn("import airuleset", src)
        self.assertTrue(stat.S_ISREG(os.stat(REPO / "cli_volume_session.py").st_mode))


if __name__ == "__main__":
    main()
