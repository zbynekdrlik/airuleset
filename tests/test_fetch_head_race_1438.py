"""#1438: a watchdog background `git fetch` in the airuleset checkout must never
write .git/FETCH_HEAD. The deploy's `git pull --ff-only` writes it at the same
time; two writers interleave and the pull fails with "Cannot fast-forward to
multiple branches" (wall-songs@dev1, push 5.12.2026 15:43). Real git, real repos."""
import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import airuleset  # noqa: E402
import cli_remote  # noqa: E402
from watchdog import conformance, wip_ref_sweep  # noqa: E402

SENTINEL = "0000000000000000000000000000000000000000\t\tsentinel\n"


def _git(args, cwd):
    subprocess.run(["git"] + args, cwd=cwd, check=True, capture_output=True,
                   env=dict(os.environ, GIT_CONFIG_GLOBAL="/dev/null",
                            GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t",
                            GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t"))


class FetchHeadUntouched(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = self.tmp.name
        self.origin = os.path.join(base, "origin")
        os.makedirs(self.origin)
        _git(["init", "-q", "-b", "main"], self.origin)
        _git(["commit", "-q", "--allow-empty", "-m", "one"], self.origin)
        self.clone = os.path.join(base, "clone")
        _git(["clone", "-q", self.origin, self.clone], base)
        _git(["commit", "-q", "--allow-empty", "-m", "two"], self.origin)
        self.fh = os.path.join(self.clone, ".git", "FETCH_HEAD")
        with open(self.fh, "w") as f:
            f.write(SENTINEL)

    def tearDown(self):
        self.tmp.cleanup()

    def _assert_untouched_and_fetched(self):
        with open(self.fh) as f:
            self.assertEqual(f.read(), SENTINEL)
        out = subprocess.run(["git", "log", "-1", "--format=%s", "origin/main"],
                             cwd=self.clone, capture_output=True, text=True).stdout
        self.assertEqual(out.strip(), "two")  # the fetch itself still ran

    def test_job28_fetch(self):
        airuleset._watchdog_git_fetch(self.clone)
        self._assert_untouched_and_fetched()

    def test_job24_25_shared_fetch(self):
        res = airuleset._watchdog_shared_git_fetch(
            self.clone, "origin/main", run=lambda argv, label=None, **kw: subprocess.run(argv, **kw))
        self.assertIsNone(res)
        self._assert_untouched_and_fetched()

    def test_conformance_fetch(self):
        conformance.run_conformance_check(
            0, {}, dry_run=True, repo_root=self.clone, git_run=conformance._conf_git,
            timer_check=lambda: "active", persist=lambda: None)
        self._assert_untouched_and_fetched()

    def test_wip_ref_sweep_fetch(self):
        # a foreign tip only on origin: the sweep fetches that one ref
        _git(["update-ref", "refs/autopilot-wip/x", "HEAD"], self.origin)
        sha = subprocess.run(["git", "rev-parse", "HEAD"], cwd=self.origin,
                             capture_output=True, text=True).stdout.strip()
        calls = []

        def run(args, cwd):
            calls.append(args)
            if args[0] == "ls-remote":
                return 0, "%s\trefs/autopilot-wip/x\n" % sha
            return wip_ref_sweep._wip_git(args, cwd)

        wip_ref_sweep.discover_orphaned_wip_refs(self.clone, 10 ** 10, git_run=run)
        self.assertTrue(any(a[0] == "fetch" for a in calls))
        with open(self.fh) as f:
            self.assertEqual(f.read(), SENTINEL)


class TheReleasePullsWhileTheWatchdogFetches(unittest.TestCase):
    """#1628: tally@dev1 stayed on 1.16.0, its watchdog had moved origin/main between the
    pull's look at it and its lock ("cannot lock ref … is at … but expected …")."""

    def setUp(self):
        FetchHeadUntouched.setUp(self)
        os.remove(self.fh)
        hook = os.path.join(self.tmp.name, "meanwhile")     # runs once the pull has read its refs and waits for the pack
        with open(hook, "w") as f:
            f.write("#!/bin/sh\nif mkdir '%s.once' 2>/dev/null; then\n"
                    "  (unset GIT_DIR GIT_PROTOCOL; git -C '%s' fetch -q --no-write-fetch-head origin) >&2 < /dev/null\nfi\nexec \"$@\"\n"
                    % (hook, self.clone))
        os.chmod(hook, 0o755)
        conf = os.path.join(self.tmp.name, "gitconfig")
        with open(conf, "w") as f:
            f.write("[uploadpack]\n\tpackObjectsHook = %s\n[user]\n\tname = t\n\temail = t@t\n" % hook)
        self.env = dict(os.environ, GIT_CONFIG_GLOBAL=conf, LC_ALL="C")

    def tearDown(self):
        self.tmp.cleanup()

    def sh(self, command):
        return subprocess.run(["bash", "-c", command], cwd=self.clone, env=self.env, capture_output=True, text=True)

    def subject(self):
        return self.sh("git log -1 --format=%s").stdout.strip()

    def test_one_pull_alone_loses_the_race(self):
        r = self.sh("git pull --ff-only")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("cannot lock ref", r.stderr)

    def test_the_release_gets_the_new_version(self):
        r = self.sh(cli_remote.PULL)
        self.assertEqual((r.returncode, self.subject()), (0, "two"), r.stderr)

    def test_a_checkout_with_its_own_commit_still_fails(self):
        self.sh("git commit -q --allow-empty -m own")
        r = self.sh(cli_remote.PULL)
        self.assertNotEqual((r.returncode, self.subject()), (0, "two"))
        self.assertNotEqual(r.returncode, 0)


if __name__ == "__main__":
    unittest.main()
