"""The repositories of an account and the pace of a sweep over them (`watchdog/repos.py`)."""

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import watchdog as wd                                    # noqa: E402
from watchdog.repos import REPO_SWEEP_BATCH_MAX           # noqa: E402

DAY = 86400
NOW = 1785200000.0          # fixed; never time.time() (hour-bucket jitter rule)


def _git(repo, *args, ts=None):
    env = dict(os.environ)
    env.update({"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
                "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid",
                "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_SYSTEM": os.devnull})
    if ts is not None:
        stamp = "%d +0000" % int(ts)
        env["GIT_AUTHOR_DATE"] = stamp
        env["GIT_COMMITTER_DATE"] = stamp
    return subprocess.run(["git", "-C", str(repo)] + list(args), check=True,
                          capture_output=True, text=True, env=env)


def _make_repo(root, name="proj", base_ts=NOW - 20 * DAY, work_ts=NOW - 3600,
              undelivered=0, base_name="main", origin_url=None):
    """Same shape as test_delivery_stall.py's `repo()` helper: a base branch
    that last moved at `base_ts`, plus `undelivered` extra commits on a
    `dev` branch dated `work_ts`. `undelivered=0` leaves HEAD ON base."""
    r = root / name
    r.mkdir()
    _git(r, "init", "-q", "-b", base_name)
    (r / "f").write_text("0\n")
    _git(r, "add", "-A")
    _git(r, "commit", "-qm", "base", ts=base_ts)
    _git(r, "update-ref", "refs/remotes/origin/" + base_name, "HEAD")
    _git(r, "symbolic-ref", "refs/remotes/origin/HEAD",
        "refs/remotes/origin/" + base_name)
    if origin_url:
        _git(r, "remote", "add", "origin", origin_url)
    if undelivered:
        _git(r, "checkout", "-qb", "dev")
        for i in range(undelivered):
            (r / "f").write_text("%d\n" % (i + 1))
            _git(r, "add", "-A")
            _git(r, "commit", "-qm", "work %d" % i, ts=work_ts)
    return r


class TestDiscoverManagedRepos(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="airuleset-discover-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def test_finds_real_git_repos(self):
        _make_repo(self.tmp, "a")
        _make_repo(self.tmp, "b")
        found = wd.discover_managed_repos(home=str(self.tmp))
        self.assertEqual(sorted(os.path.basename(f) for f in found), ["a", "b"])

    def test_excludes_node_modules_and_similar_noise(self):
        _make_repo(self.tmp, "real")
        noise = self.tmp / "real" / "node_modules" / "some-dep"
        noise.mkdir(parents=True)
        _git(noise, "init", "-q")
        found = wd.discover_managed_repos(home=str(self.tmp))
        self.assertEqual([os.path.basename(f) for f in found], ["real"])

    def test_respects_max_depth(self):
        deep = self.tmp / "a" / "b" / "c" / "d" / "e"
        deep.mkdir(parents=True)
        _git(deep, "init", "-q")
        found_shallow = wd.discover_managed_repos(home=str(self.tmp), max_depth=2)
        self.assertEqual(found_shallow, [])
        found_deep = wd.discover_managed_repos(home=str(self.tmp), max_depth=8)
        self.assertEqual(len(found_deep), 1)

    def test_no_repos_returns_empty_list(self):
        self.assertEqual(wd.discover_managed_repos(home=str(self.tmp)), [])


class TestSweepDue(unittest.TestCase):
    def test_first_call_is_due(self):
        self.assertTrue(wd._sweep_due({}, "k", NOW, 3600))

    def test_immediate_repeat_is_not_due(self):
        state = {"k": NOW}
        self.assertFalse(wd._sweep_due(state, "k", NOW + 1, 3600))

    def test_due_again_after_interval(self):
        state = {"k": NOW}
        self.assertTrue(wd._sweep_due(state, "k", NOW + 3601, 3600))

    def test_unusable_stamp_is_due(self):
        state = {"k": "not-a-number"}
        self.assertTrue(wd._sweep_due(state, "k", NOW, 3600))


class TestRepoSweepBatch172(unittest.TestCase):
    """#172 fix (2): bound how many repos ONE sweep touches, with a
    round-robin cursor in state so coverage still rotates over successive
    sweeps instead of either sweeping ALL repos (the original 40-repo
    livelock trigger) or arbitrarily few forever."""

    def test_small_repo_list_is_untouched(self):
        repos = ["/r/a", "/r/b"]
        state = {}
        batch = wd._repo_sweep_batch(repos, state, "k", max_repos=5)
        self.assertEqual(batch, repos)

    def test_large_repo_list_is_bounded(self):
        repos = ["/r/%d" % i for i in range(10)]
        state = {}
        batch = wd._repo_sweep_batch(repos, state, "k", max_repos=3)
        self.assertEqual(len(batch), 3)

    def test_cursor_rotates_across_successive_calls(self):
        repos = ["/r/%d" % i for i in range(10)]
        state = {}
        seen = []
        for _ in range(4):
            seen.extend(wd._repo_sweep_batch(repos, state, "k", max_repos=3))
        # 4 batches of 3 = 12 slots over 10 repos -- every repo reached at
        # least once, and the first two repeat (wrap-around).
        self.assertEqual(set(seen), set(repos))
        self.assertEqual(seen[:3], repos[0:3])
        self.assertEqual(seen[3:6], repos[3:6])
        self.assertEqual(seen[6:9], repos[6:9])
        self.assertEqual(seen[9:12], repos[9:10] + repos[0:2])

    def test_env_override(self):
        repos = ["/r/%d" % i for i in range(10)]
        state = {}
        with unittest.mock.patch.dict(os.environ,
                                      {"AIRULESET_REPO_SWEEP_BATCH": "2"}):
            batch = wd._repo_sweep_batch(repos, state, "k")
        self.assertEqual(len(batch), 2)

    def test_env_override_of_zero_clamps_to_the_default_not_all_repos(self):
        """#172 (reopened) finding 2: `AIRULESET_REPO_SWEEP_BATCH=0` (the
        obvious spelling for "disable batching") must NOT silently sweep
        the FULL repo list -- that re-arms the exact 40-repo-in-one-sweep
        cost the cap exists to prevent, via the knob an operator disabling
        batching is most likely to reach for."""
        repos = ["/r/%d" % i for i in range(10)]
        state = {}
        with unittest.mock.patch.dict(os.environ,
                                      {"AIRULESET_REPO_SWEEP_BATCH": "0"}):
            batch = wd._repo_sweep_batch(repos, state, "k")
        self.assertEqual(len(batch), REPO_SWEEP_BATCH_MAX)

    def test_env_override_of_negative_also_clamps(self):
        repos = ["/r/%d" % i for i in range(10)]
        state = {}
        with unittest.mock.patch.dict(os.environ,
                                      {"AIRULESET_REPO_SWEEP_BATCH": "-5"}):
            batch = wd._repo_sweep_batch(repos, state, "k")
        self.assertEqual(len(batch), REPO_SWEEP_BATCH_MAX)

    def test_explicit_max_repos_zero_also_clamps(self):
        repos = ["/r/%d" % i for i in range(10)]
        state = {}
        batch = wd._repo_sweep_batch(repos, state, "k", max_repos=0)
        self.assertEqual(len(batch), REPO_SWEEP_BATCH_MAX)

    def test_short_list_fast_path_does_not_reset_the_cursor(self):
        """#172 (reopened) smaller item: a short repo list (batch >= repo
        count -- here because max_repos is large, but the same branch a
        TRANSIENT short `discover_managed_repos` result would also take)
        must leave the cursor untouched, not rewind it to 0. A mount
        hiccup that makes one sweep see only 2 repos instead of 40 must
        not restart the whole rotation once the real count returns."""
        state = {"k": 7}
        wd._repo_sweep_batch(["/r/a", "/r/b"], state, "k", max_repos=5)
        self.assertEqual(
            state.get("k"), 7,
            "the short-list fast path must not rewind an existing cursor")

    def test_n_zero_also_does_not_reset_an_existing_cursor(self):
        state = {"k": 3}
        wd._repo_sweep_batch([], state, "k", max_repos=5)
        self.assertEqual(state.get("k"), 3)


if __name__ == "__main__":
    unittest.main()
