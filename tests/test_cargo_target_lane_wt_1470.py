"""#1470: Cargo output inside a lane worktree is visible to the Cargo rungs.

dev2 (10.12.2026): 53 G under ``presenter-dev2/.claude/worktrees/agent-*``,
mostly ``crates/presenter-ui/target``. ``_cargo_targets`` skipped every hidden
dir, so stale-build, build-incremental, stale-target-artifacts and target-cap
never saw a lane's target, and the guard reported ``drain_exhausted``.
"""
import json
import os
import tempfile
import unittest
from pathlib import Path

from watchdog import disk_guard_stale_build as sb

RUSTC_INFO = {"rustc_fingerprint": 6458761324195024449, "outputs": {}, "successes": {}}


def _target(parent):
    d = Path(parent) / "target"
    prof = d / "debug"
    (prof / "deps").mkdir(parents=True)
    (prof / ".cargo-lock").write_bytes(b"")
    (d / ".rustc_info.json").write_text(json.dumps(RUSTC_INFO))
    return d


class TestLaneWorktreeTargets(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name) / "home"
        self.outside = Path(tmp.name) / "outside"     # not under home
        self.repo = self.home / "devel" / "presenter" / "presenter-dev2"

    def found(self):
        return sorted(sb._cargo_targets(str(self.home)))

    def test_a_lane_target_is_found(self):
        lane = self.repo / ".claude" / "worktrees" / "agent-a8b206b15241b1199"
        nested = _target(lane / "crates" / "presenter-ui")
        top = _target(lane)
        main = _target(self.repo)
        self.assertEqual(self.found(), sorted([str(nested), str(top), str(main)]))

    def test_a_symlinked_worktrees_dir_is_not_followed(self):
        real = self.outside / "agent-x"
        _target(real)
        (self.repo / ".claude").mkdir(parents=True)
        os.symlink(real.parent, self.repo / ".claude" / "worktrees")
        self.assertEqual(self.found(), [])

    def test_a_symlinked_lane_is_not_followed(self):
        real = self.outside / "agent-x"
        _target(real)
        (self.repo / ".claude" / "worktrees").mkdir(parents=True)
        os.symlink(real, self.repo / ".claude" / "worktrees" / "agent-x")
        self.assertEqual(self.found(), [])

    def test_other_dot_dirs_stay_skipped(self):
        _target(self.repo / ".cache" / "x")
        _target(self.repo / ".claude" / "other" / "agent-x")
        self.assertEqual(self.found(), [])

    def test_a_lane_in_a_lane_is_found(self):
        inner = (self.repo / ".claude" / "worktrees" / "agent-a" / ".claude"
                 / "worktrees" / "agent-b")
        t = _target(inner)
        self.assertEqual(self.found(), [str(t)])

    def test_lane_nesting_is_bounded(self):
        # Review round 1: every lane resets the depth, so a bind-mount loop
        # would recurse until the path is too long. Two lane levels are walked.
        root = self.repo
        for name in ("agent-a", "agent-b", "agent-c"):
            root = root / ".claude" / "worktrees" / name
        _target(root)
        self.assertEqual(self.found(), [])

    def test_a_lane_on_another_device_is_skipped(self):
        lane = self.repo / ".claude" / "worktrees" / "agent-x"
        _target(lane)
        real_lstat = os.lstat

        class _St:
            def __init__(self, st, dev):
                self._st, self.st_dev = st, dev

            def __getattr__(self, k):
                return getattr(self._st, k)

        def fake(p, *a, **kw):
            st = real_lstat(p, *a, **kw)
            return _St(st, st.st_dev + 1) if str(p) == str(lane) else st

        from unittest import mock
        with mock.patch.object(sb.os, "lstat", fake):
            self.assertEqual(self.found(), [])

    def test_a_symlinked_claude_dir_is_not_followed(self):
        # Review round 2: the islink(claude_dir) guard is the only stop here.
        _target(self.outside / "worktrees" / "agent-x")
        self.repo.mkdir(parents=True)
        os.symlink(self.outside, self.repo / ".claude")
        self.assertEqual(self.found(), [])

    def test_a_vanishing_lane_skips_only_itself(self):
        # Review round 2: a lane removed between scandir and lstat hid its
        # siblings for the pass.
        wt = self.repo / ".claude" / "worktrees"
        _target(wt / "agent-a")
        b = _target(wt / "agent-b")
        real_lstat = os.lstat

        def fake(p, *a, **kw):
            if str(p) == str(wt / "agent-a"):
                raise FileNotFoundError(p)
            return real_lstat(p, *a, **kw)

        from unittest import mock
        with mock.patch.object(sb.os, "lstat", fake):
            self.assertEqual(self.found(), [str(b)])
