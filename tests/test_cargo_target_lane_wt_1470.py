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
