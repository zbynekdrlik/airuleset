"""#1491 — pre-push-lint.sh killed the david7@subdev session with a 12 MB deny reason.

Three defects, each locked here against the REAL hook:
1. The push command was `cd <worktree> && git push …`, but the hook ran its git
   calls in the SESSION cwd (the main checkout, another branch). It has to lint
   the directory the push actually runs in (`cd X`, `git -C X push`).
2. On `develop` the hook took `origin/staging`. On a fork stream `origin` is the
   developer's stale fork; `upstream/staging` has to win when both exist (#847).
3. Every linter line went into the deny reason. It has to be capped.
"""
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from unittest import TestCase, main

from _hook_state_cleanup import MODULE_HOOK_HOME  # noqa: E402  (#1046 hermetic HOME)

ROOT = Path(__file__).resolve().parent.parent
HOOK = ROOT / "hooks" / "pre-push-lint.sh"

_GIT_ENV = {
    "GIT_AUTHOR_NAME": "test",
    "GIT_AUTHOR_EMAIL": "test@example.invalid",
    "GIT_COMMITTER_NAME": "test",
    "GIT_COMMITTER_EMAIL": "test@example.invalid",
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_CONFIG_SYSTEM": os.devnull,
}

BAD = "import os\nimport sys\n"          # F401 x2
GOOD = "X = 1\n"


def _git(repo, *args):
    env = {**os.environ, **_GIT_ENV}
    return subprocess.run(["git", "-C", str(repo)] + list(args),
                          check=True, capture_output=True, text=True, env=env)


def _commit(repo, name, body, msg):
    p = Path(repo) / name
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(body)
    _git(repo, "add", name)
    _git(repo, "commit", "-q", "-m", msg)


def _hook(cwd, command):
    payload = {"tool_input": {"command": command}, "cwd": str(cwd)}
    env = {**os.environ, "HOME": MODULE_HOOK_HOME, **_GIT_ENV}
    return subprocess.run(["bash", str(HOOK)], input=json.dumps(payload), cwd=str(cwd),
                          capture_output=True, text=True, env=env, timeout=120)


class _Repo(TestCase):
    def setUp(self):
        if not shutil.which("ruff"):
            self.fail("ruff is required for this test (it is the linter the hook runs)")
        self.tmp = Path(tempfile.mkdtemp(prefix="ppl1491-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.origin = self.tmp / "origin.git"
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(self.origin)],
                       check=True, env={**os.environ, **_GIT_ENV})
        self.main = self.tmp / "main"
        subprocess.run(["git", "clone", "-q", str(self.origin), str(self.main)],
                       check=True, capture_output=True, env={**os.environ, **_GIT_ENV})
        _commit(self.main, "pyproject.toml", "[project]\nname='x'\nversion='0'\n", "init")
        _commit(self.main, "base.py", GOOD, "base")
        _git(self.main, "push", "-q", "origin", "main")
        _git(self.main, "checkout", "-q", "-b", "develop")
        _git(self.main, "push", "-q", "-u", "origin", "develop")


class TestPushDirectory(_Repo):
    """`cd <worktree> && git push` lints the worktree's branch, not the session cwd."""

    def setUp(self):
        super().setUp()
        # The session cwd (main checkout, develop) carries a lint-dirty file of
        # its own that the push in the worktree has nothing to do with.
        _commit(self.main, "dirty_on_develop.py", BAD, "dirty develop")
        self.wt = self.main / ".claude" / "worktrees" / "7114"
        _git(self.main, "worktree", "add", "-q", "-b", "feature", str(self.wt), "origin/develop")
        _commit(self.wt, "feature_clean.py", GOOD, "clean feature")

    def test_cd_into_a_clean_worktree_is_not_blocked_by_the_session_checkout(self):
        r = _hook(self.main, f"cd {self.wt} && git push -q origin feature")
        self.assertEqual(r.returncode, 0, r.stderr[-800:])
        self.assertNotIn("dirty_on_develop.py", r.stderr)

    def test_git_dash_c_into_a_clean_worktree_is_not_blocked(self):
        r = _hook(self.main, f"git -C {self.wt} push -q origin feature")
        self.assertEqual(r.returncode, 0, r.stderr[-800:])

    def test_git_dash_c_into_a_dirty_worktree_blocks(self):
        # Before #1491 the push regex never matched `git -C <path> push`: no lint at all.
        _commit(self.wt, "feature_dirty.py", BAD, "dirty feature")
        r = _hook(self.main, f"git -C {self.wt} push -q origin feature")
        self.assertEqual(r.returncode, 2, r.stderr[-800:])
        self.assertIn("feature_dirty.py", r.stderr)

    def test_cd_into_a_dirty_worktree_still_blocks(self):
        _commit(self.wt, "feature_dirty.py", BAD, "dirty feature")
        r = _hook(self.main, f"cd {self.wt} && git push -q origin feature")
        self.assertEqual(r.returncode, 2, r.stderr[-800:])
        self.assertIn("feature_dirty.py", r.stderr)


class TestForkDevelopBase(_Repo):
    """On `develop`, upstream/staging beats the fork's stale origin/staging."""

    def setUp(self):
        super().setUp()
        # origin/staging = an OLD tip (the stale fork); upstream/staging = current.
        _git(self.main, "push", "-q", "origin", "main:staging")
        for i in range(5):
            _commit(self.main, f"old_debt_{i}.py", BAD, f"debt {i}")   # already upstream
        self.up = self.tmp / "upstream.git"
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(self.up)],
                       check=True, env={**os.environ, **_GIT_ENV})
        _git(self.main, "remote", "add", "upstream", str(self.up))
        _git(self.main, "push", "-q", "upstream", "develop:staging")
        _git(self.main, "fetch", "-q", "upstream")
        _commit(self.main, "mine.py", GOOD, "my clean change")

    def test_develop_lints_against_upstream_staging(self):
        r = _hook(self.main, "git push -q upstream develop")
        self.assertEqual(r.returncode, 0, r.stderr[-800:])
        self.assertIn("ruff on 1 changed Python file(s)", r.stderr)


class TestOutputCap(_Repo):
    """A huge linter failure never becomes a multi-MB deny reason."""

    def test_deny_reason_is_capped(self):
        _git(self.main, "checkout", "-q", "-b", "feature", "origin/develop")
        for i in range(60):
            _commit(self.main, f"pkg/m{i}.py", BAD * 20, f"bad {i}")
        r = _hook(self.main, "git push -q origin feature")
        self.assertEqual(r.returncode, 2)
        self.assertLess(len(r.stderr), 12000, "deny reason must be capped")
        self.assertIn("BLOCKED", r.stderr)
        self.assertRegex(r.stderr, r"\d+ more lines")


if __name__ == "__main__":
    main()
