"""#1393 review round 1 — the locks for every 🟡 a fresh-context review found.

  * a launcher-inherited `CLAUDE_CODE_TMPDIR` naming the volume dir is
    re-checked: unset when the volume is gone (else the new session aborts);
  * the root relocation of a `~/` entry: a `--delete` catch-up copy right
    before the move (a write during the long copy is not lost), a re-run after
    an abort does not bring back deleted files, a target owned by another
    account is refused, two entries never share a target, and the moved-aside
    original is named with its size;
  * `volume --apply` prints the script lines and an apply that skipped a step
    is INCOMPLETE (exit 1), never `applied`;
  * the script-failure hook exempts the volume scratch like /tmp, and the
    manual-drain hook guards a per-uid scratch root on any base.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase, main, mock

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
import airuleset  # noqa: E402
import cli_disk_guard_root as dg  # noqa: E402
import cli_volume_session as vs  # noqa: E402

HOME = "/home/gatekeeper"


def _tmp(tc):
    d = tempfile.mkdtemp(prefix="vsr1393-")
    tc.addCleanup(shutil.rmtree, d, True)
    return Path(d)


class TestInheritedTmpdir(TestCase):
    def setUp(self):
        self.base = _tmp(self)
        self.decl = {"mount": str(self.base / "mnt")}
        (self.base / "mnt").mkdir()
        self.dir = Path(vs.volume_tmpdir(self.decl, "u"))

    def _run(self, mounted, preset):
        binp = self.base / "bin"
        binp.mkdir(exist_ok=True)
        (binp / "mountpoint").write_text("#!/bin/bash\nexit %d\n" % (0 if mounted else 1))
        (binp / "mountpoint").chmod(0o755)
        script = ("set -euo pipefail\n" + vs.launcher_block(self.decl, "u")
                  + '\nprintf "%s|%s" "${CLAUDE_CODE_TMPDIR-UNSET}" ok\n')
        r = subprocess.run(["bash", "-c", script], capture_output=True, text=True,
                           env={"PATH": "%s:/usr/bin:/bin" % binp, "HOME": str(self.base),
                                "CLAUDE_CODE_TMPDIR": preset}, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout

    def test_inherited_own_value_is_unset_when_the_volume_is_gone(self):
        self.assertEqual(self._run(False, str(self.dir)), "UNSET|ok")

    def test_inherited_own_value_is_kept_when_ready(self):
        self.dir.mkdir(mode=0o700)
        self.assertEqual(self._run(True, str(self.dir)), "%s|ok" % self.dir)

    def test_unsafe_path_characters_disable_the_volume_dir(self):
        self.assertIsNone(vs.volume_tmpdir({"mount": "/mnt/a b"}, "u"))
        self.assertIsNone(vs.volume_tmpdir({"mount": "/mnt/x"}, "u'$(id)"))
        self.assertEqual(vs.launcher_block({"mount": "/mnt/a b"}, "u"), "")


class TestOwnDirUnreadable(TestCase):
    def test_permission_error_is_a_warn_line_not_a_crash(self):
        base = _tmp(self)
        decl = {"mount": str(base)}
        with mock.patch.object(vs.os, "lstat", side_effect=PermissionError("denied")):
            msg = vs.ensure_volume_tmpdir(decl=decl, user="u", run=lambda *a, **k: None,
                                          ismount=lambda p: True)
        self.assertIn("WARN", msg)


# --------------------------------------------------------------------------- #
# Root relocation: catch-up copy, --delete, foreign target, unique targets.
# --------------------------------------------------------------------------- #
class _Reloc(TestCase):
    DECL = {"by_id": "x", "mount": "/mnt/v", "relocate": ["~/.claude/projects"]}

    def setUp(self):
        self.d = _tmp(self)
        self.root = str(self.d / "root")
        os.makedirs(self.root + "/etc")
        Path(self.root + "/etc/fstab").write_text("# fstab\n")
        self.orig = Path(self.root + HOME + "/.claude/projects")
        self.target = Path(self.root + "/mnt/v/projects")
        (self.orig / "-k").mkdir(parents=True)
        (self.orig / "-k" / "s.jsonl").write_text("a1\n")
        self.binp = self.d / "bin"
        self.binp.mkdir()
        self.rcs = self.d / "pgrep.rcs"
        self.append_once = self.d / "append.once"
        self.foreign = self.d / "foreign.target"

        def w(name, body):
            (self.binp / name).write_text("#!/bin/bash\n" + body)
            (self.binp / name).chmod(0o755)
        w("findmnt", "exit 0\n")
        w("mount", "exit 0\n")
        # rsync: honours --delete; on the FIRST call with append.once present it
        # appends to the ORIGINAL after copying (a write during the long copy).
        w("rsync", (
            'src="${@: -2:1}"; dst="${@: -1}"; mkdir -p "$dst"\n'
            'case " $* " in *" --delete "*) find "$dst" -mindepth 1 -delete;; esac\n'
            'cp -a "$src". "$dst"\n'
            'if [ -f "%s" ]; then rm -f "%s"; echo a2 >> "$src/-k/s.jsonl"; fi\n'
            % (self.append_once, self.append_once)))
        w("pgrep", 'rc=$(head -n1 "%s"); sed -i 1d "%s"; exit "${rc:-1}"\n'
          % (self.rcs, self.rcs))
        # stat -c %u: the target reads as another account's when foreign.target exists
        w("stat", 'if [ -f "%s" ] && [ "${@: -1}" = "%s" ]; then echo 4242; exit 0; fi\n'
          'exec /usr/bin/stat "$@"\n' % (self.foreign, self.target))

    def run_script(self, rcs, decl=None):
        self.rcs.write_text("".join("%d\n" % rc for rc in rcs))
        script = dg.render_volume_setup_script(decl or self.DECL, home=HOME,
                                               root=self.root, user="gatekeeper")
        sp = self.d / "s.sh"
        sp.write_text(script)
        env = dict(os.environ, PATH="%s:%s" % (self.binp, os.environ["PATH"]))
        r = subprocess.run(["bash", str(sp)], capture_output=True, text=True,
                           env=env, timeout=60)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return r.stdout


class TestRelocationReview(_Reloc):
    def test_a_write_during_the_copy_reaches_the_relocated_copy(self):
        self.append_once.write_text("x")
        out = self.run_script([1, 1, 1])
        self.assertIn("projects relocated", out)
        self.assertEqual((self.orig / "-k" / "s.jsonl").read_text(), "a1\na2\n")

    def test_a_rerun_after_an_abort_does_not_bring_back_deleted_files(self):
        (self.orig / "-k" / "old.jsonl").write_text("x\n")
        self.assertIn("ABORTED", self.run_script([1, 0]))
        (self.orig / "-k" / "old.jsonl").unlink()
        self.assertIn("projects relocated", self.run_script([1, 1, 1]))
        self.assertEqual(sorted(os.listdir(self.target / "-k")), ["s.jsonl"])

    def test_a_session_before_the_catch_up_move_aborts(self):
        out = self.run_script([1, 1, 0])
        self.assertIn("ABORTED", out)
        self.assertFalse(self.orig.is_symlink())

    def test_a_target_of_another_account_is_refused(self):
        self.target.mkdir(parents=True)
        self.foreign.write_text("x")
        out = self.run_script([1, 1, 1])
        self.assertIn("projects relocation REFUSED", out)
        self.assertFalse(self.orig.is_symlink())
        self.assertEqual(os.listdir(self.target), [])

    def test_the_moved_aside_original_is_named_with_its_size(self):
        out = self.run_script([1, 1, 1])
        self.assertRegex(out, r"original kept at \S+projects\.relocated-\S+ \(\S+\)")
        self.assertIn("delete it after checking", out)

    def test_two_entries_never_share_a_target(self):
        Path(self.root + HOME + "/work/projects").mkdir(parents=True)
        decl = dict(self.DECL, relocate=["~/.claude/projects", "~/work/projects"])
        out = self.run_script([1, 1, 1], decl=decl)
        self.assertIn("projects relocated", out)
        self.assertIn("projects relocation REFUSED", out)
        self.assertFalse(Path(self.root + HOME + "/work/projects").is_symlink())


class TestApplySummary(TestCase):
    def _r(self, rc, out):
        return SimpleNamespace(returncode=rc, stdout=out, stderr="boom")

    def test_lines_are_printed_and_a_skip_is_incomplete(self):
        with mock.patch("builtins.print") as p:
            msg = vs.summarize_apply(self._r(0, "volume: m mounted\nvolume: projects "
                                             "relocation SKIPPED — x\n"), "/m")
        self.assertTrue(msg.startswith("volume: INCOMPLETE"), msg)
        printed = " ".join(str(c.args[0]) for c in p.call_args_list)
        self.assertIn("SKIPPED", printed)

    def test_clean_run_is_applied_and_a_failure_is_failed(self):
        with mock.patch("builtins.print"):
            self.assertEqual(vs.summarize_apply(self._r(0, "volume: x relocated\n"), "/m"),
                             "volume: applied (/m)")
            self.assertTrue(vs.summarize_apply(self._r(1, ""), "/m").startswith("volume: FAILED"))

    def test_volume_apply_exits_nonzero_on_a_skipped_step(self):
        def run(argv, **kw):
            out = "volume: projects relocation SKIPPED — session\n" if "bash" in argv else ""
            return SimpleNamespace(returncode=0, stdout=out, stderr="")
        with mock.patch("builtins.print"):
            rc = airuleset.cmd_volume(SimpleNamespace(apply=True), run=run,
                                      decl={"by_id": "x", "mount": "/m", "relocate": []})
        self.assertEqual(rc, 1)


# --------------------------------------------------------------------------- #
# Hooks: the script-failure exemption and the manual-drain target.
# --------------------------------------------------------------------------- #
class TestHooks(TestCase):
    def setUp(self):
        self.home = _tmp(self)

    def _hook(self, name, tool_input, extra=None):
        env = dict(os.environ, HOME=str(self.home), **(extra or {}))
        return subprocess.run(["bash", str(REPO / "hooks" / name)],
                              input=json.dumps({"tool_input": tool_input}),
                              text=True, capture_output=True, timeout=30, env=env)

    def test_volume_scratch_is_exempt_like_tmp(self):
        base = "/mnt/gk-vol1/tmp-gatekeeper"
        inside = "%s/claude-%d/-k/s/scratchpad/x.sh" % (base, os.getuid())
        r = self._hook("pre-write-script-check.sh",
                       {"file_path": inside, "content": "#!/bin/bash\necho hi\n"},
                       {"CLAUDE_CODE_TMPDIR": base})
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_outside_the_per_uid_root_is_still_checked(self):
        base = "/mnt/gk-vol1/tmp-gatekeeper"
        r = self._hook("pre-write-script-check.sh",
                       {"file_path": base + "/other/x.sh", "content": "#!/bin/bash\necho hi\n"},
                       {"CLAUDE_CODE_TMPDIR": base})
        self.assertEqual(r.returncode, 2, r.stdout)

    def test_manual_drain_of_a_volume_scratch_root_is_blocked(self):
        cmd = "ssh gk 'rm -rf /mnt/gk-vol1/tmp-gatekeeper/claude-1000/-k'"
        r = self._hook("block-manual-remote-drain.sh", {"command": cmd})
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)


# --------------------------------------------------------------------------- #
# Review B: the root filters, the production wiring, the watched mounts.
# --------------------------------------------------------------------------- #
UUID = "bbbbbbbb-1111-2222-3333-444444444444"


class TestOwnRootsFilter(TestCase):
    def setUp(self):
        self.base = _tmp(self)
        self.uid = os.getuid()
        self.populated = self.base / "real" / ("claude-%d" % self.uid)
        (self.populated / "ck" / UUID / "scratchpad" / "wt1").mkdir(parents=True)

    def _readers(self, roots):
        from watchdog.disk_guard_runner import discover_session_scratch
        from watchdog.disk_guard_shared_stream import discover_scratch_worktrees
        (self.base / "proc").mkdir(exist_ok=True)
        a = discover_session_scratch(uid=self.uid, proc_dir=str(self.base / "proc"),
                                     home=str(self.base / "h"), roots=roots)
        b = discover_scratch_worktrees(uid=self.uid, roots=roots)
        return a + b

    def test_a_symlinked_root_is_never_walked(self):
        link = self.base / "l" / ("claude-%d" % self.uid)
        link.parent.mkdir()
        os.symlink(self.populated, link)
        self.assertEqual(vs.own_scratch_roots(roots=[link]), [])
        self.assertEqual(self._readers([link]), [])

    def test_a_foreign_name_is_never_walked(self):
        other = self.base / "real" / ("claude-%d" % (self.uid + 1))
        os.rename(self.populated, other)
        self.assertEqual(vs.own_scratch_roots(roots=[other]), [])
        self.assertEqual(self._readers([other]), [])

    def test_a_foreign_owner_is_never_walked(self):
        real_lstat = os.lstat

        def lstat(path, *a, **k):
            st = real_lstat(path, *a, **k)
            if str(path) == str(self.populated):
                return os.stat_result((st.st_mode, st.st_ino, st.st_dev, st.st_nlink,
                                       self.uid + 1) + tuple(st)[5:])
            return st
        with mock.patch.object(vs.os, "lstat", side_effect=lstat):
            self.assertEqual(vs.own_scratch_roots(roots=[self.populated]), [])
        self.assertEqual(vs.own_scratch_roots(roots=[self.populated]), [self.populated])

    def test_an_empty_tmp_dir_means_every_root(self):
        with mock.patch.object(vs, "claude_scratch_roots", return_value=[Path("/r")]):
            self.assertEqual(vs.scratch_roots(tmp_dir=""), [Path("/r")])


class TestProductionWiring(TestCase):
    def test_default_roots_resolve_the_box_declaration(self):
        with mock.patch.object(vs, "_box_decl", return_value={"mount": "/mnt/v"}), \
                mock.patch.object(vs, "account_name", return_value="u"):
            roots = vs.claude_scratch_roots(uid=9, environ={})
        self.assertIn(Path("/mnt/v/tmp-u/claude-9"), roots)

    def test_volume_mounts(self):
        with mock.patch.object(vs, "_box_decl", return_value={"mount": "/mnt/v"}):
            self.assertEqual(vs.volume_mounts(), ("/mnt/v",))
        with mock.patch.object(vs, "_box_decl", return_value=None):
            self.assertEqual(vs.volume_mounts(), ())

    def test_disk_guard_measures_the_volume_by_default(self):
        from watchdog import disk_guard as dgd
        seen = []

        def status(**kw):
            seen.append(kw.get("mounts"))
            raise RuntimeError("stop here")
        home = _tmp(self)
        with mock.patch.object(vs, "volume_mounts", return_value=("/mnt/v",)), \
                mock.patch.object(dgd, "disk_status", side_effect=status):
            logs = dgd.run_disk_guard(home=str(home), dry_run=True)
        self.assertEqual(seen, [dgd.MOUNTS + ("/mnt/v",)])
        self.assertTrue(any("status error" in ln for ln in logs))

    def test_quota_du_skips_a_root_on_another_filesystem(self):
        from watchdog import disk_guard_quota as dq
        base = _tmp(self)
        home = base / "home"
        same = base / "a" / ("claude-%d" % os.getuid())
        other = base / "b" / ("claude-%d" % os.getuid())
        for d in (home, same, other):
            d.mkdir(parents=True)
        real_stat = os.stat

        def fake_stat(path, *a, **k):
            st = real_stat(path, *a, **k)
            if str(path) == str(other):
                return os.stat_result(tuple(st)[:2] + (st.st_dev + 1,) + tuple(st)[3:])
            return st
        seen = []
        status = {"quota_drift": {"ts": 0}}
        with mock.patch.object(dq.os, "stat", side_effect=fake_stat):
            dq.maybe_update_quota_drift(status, home, 10 * dq.QUOTA_DRIFT_INTERVAL_S,
                                        SimpleNamespace(usage=(4096, 0, 0)),
                                        du_fn=lambda p: seen.append(p) or 1,
                                        scratch_roots=[same, other])
        self.assertEqual(seen, [[str(home), str(same)]])


class TestTargetMode(_Reloc):
    def test_the_relocated_dir_is_private(self):
        (self.orig).chmod(0o770)
        self.run_script([1, 1, 1])
        self.assertEqual(self.target.stat().st_mode & 0o777, 0o700)


if __name__ == "__main__":
    main()
