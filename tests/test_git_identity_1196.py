"""#1196 — public repos commit under the owner's GitHub noreply identity by
default; the old history stays.

Origin: 22 public fohmixer commits went out under a dev box's personal global
identity (fohmixer#3), and several project sessions asked the owner what to do
about it. Owner, 30.9.2026: keep the old history, noreply from now on, and
"netreba z toho robit vedu".

Offline: git runs for real on temp repos; every `gh` call goes through the
injected `FakeGh` runner, so no real GitHub account, repo or config is read or
written. `GIT_CONFIG_GLOBAL` points at a temp file so a write to global config
would be seen (and fails the test) instead of landing in the box's real one.
"""

import ast
import inspect
import io
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock as m

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import airuleset  # noqa: E402

REPO = Path(__file__).resolve().parent.parent

USER = {"id": 26905282, "login": "zbynekdrlik", "name": None}
NOREPLY = "26905282+zbynekdrlik@users.noreply.github.com"


class FakeGh:
    """`gh` answered from a fixture; git and everything else run for real."""

    def __init__(self, visibility=None, user=USER, user_rc=0, repo_rc=0,
                 gh_raises=None):
        self.visibility = visibility or {}
        self.user = user
        self.user_rc = user_rc
        self.repo_rc = repo_rc
        self.gh_raises = gh_raises
        self.calls = []
        self.gh_calls = []
        self.gh_kwargs = []

    def __call__(self, argv, **kw):
        self.calls.append(list(argv))
        if argv and argv[0] == "gh":
            self.gh_calls.append(list(argv))
            self.gh_kwargs.append(kw)
            if self.gh_raises is not None:
                raise self.gh_raises
            if argv[1:3] == ["api", "user"]:
                if self.user_rc:
                    return subprocess.CompletedProcess(
                        argv, self.user_rc, "", "HTTP 401: Bad credentials")
                return subprocess.CompletedProcess(
                    argv, 0, json.dumps(self.user), "")
            if argv[1:3] == ["repo", "view"]:
                if self.repo_rc:
                    return subprocess.CompletedProcess(
                        argv, self.repo_rc, "", "HTTP 502")
                vis = self.visibility.get(argv[3], "PRIVATE")
                return subprocess.CompletedProcess(argv, 0, vis + "\n", "")
            return subprocess.CompletedProcess(argv, 1, "", "unexpected gh")
        return subprocess.run(argv, **kw)

    def config_writes(self):
        """Every `git config` call that WRITES (not a --get read)."""
        out = []
        for c in self.calls:
            if c[:1] == ["git"] and "config" in c and "--get" not in c:
                out.append(c)
        return out


def _git(path, *args):
    return subprocess.run(["git", "-C", str(path), *args],
                          capture_output=True, text=True)


def make_repo(root, name, origin):
    path = Path(root) / name
    path.mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(path)], check=True)
    if origin:
        subprocess.run(["git", "-C", str(path), "remote", "add", "origin",
                        origin], check=True)
    return str(path)


def local(path, key):
    return _git(path, "config", "--local", "--get", key).stdout.strip()


class _Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="gitid-1196-")
        self.addCleanup(subprocess.run, ["rm", "-rf", self.tmp])
        self.home = os.path.join(self.tmp, "home")
        os.makedirs(os.path.join(self.home, ".claude"))
        self.global_cfg = os.path.join(self.tmp, "global.gitconfig")
        env = m.patch.dict(os.environ, {"GIT_CONFIG_GLOBAL": self.global_cfg,
                                        "GIT_CONFIG_NOSYSTEM": "1"})
        env.start()
        self.addCleanup(env.stop)
        import cli_git_identity
        self.gi = cli_git_identity

    def install(self, roots, run):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            result = self.gi.install_step(home=self.home, roots=roots, run=run,
                                          app_shim=lambda: False)
        return result, out.getvalue(), err.getvalue()


class TestInstallStep(_Base):
    def test_public_repo_without_identity_gets_noreply(self):
        pub = make_repo(self.tmp, "fohmixer",
                        "https://github.com/zbynekdrlik/fohmixer.git")
        run = FakeGh({"zbynekdrlik/fohmixer": "PUBLIC"})
        _, out, _ = self.install([pub], run)
        self.assertEqual(local(pub, "user.email"), NOREPLY)
        # name null on the GitHub account → the login
        self.assertEqual(local(pub, "user.name"), "zbynekdrlik")
        self.assertIn("Git identity", out)

    def test_public_repo_with_different_identity_is_corrected(self):
        pub = make_repo(self.tmp, "iemmixer",
                        "git@github.com:zbynekdrlik/iemmixer.git")
        _git(pub, "config", "user.name", "Some Person")
        _git(pub, "config", "user.email", "student@school.example")
        run = FakeGh({"zbynekdrlik/iemmixer": "PUBLIC"})
        self.install([pub], run)
        self.assertEqual(local(pub, "user.email"), NOREPLY)
        self.assertEqual(local(pub, "user.name"), "zbynekdrlik")

    def test_name_from_account_when_set(self):
        pub = make_repo(self.tmp, "p", "https://github.com/o/p")
        user = {"id": 7, "login": "octo", "name": "Octo Cat"}
        self.install([pub], FakeGh({"o/p": "PUBLIC"}, user=user))
        self.assertEqual(local(pub, "user.email"),
                         "7+octo@users.noreply.github.com")
        self.assertEqual(local(pub, "user.name"), "Octo Cat")

    def test_private_repo_is_untouched(self):
        priv = make_repo(self.tmp, "secret",
                         "https://github.com/zbynekdrlik/secret.git")
        run = FakeGh({"zbynekdrlik/secret": "PRIVATE"})
        self.install([priv], run)
        self.assertEqual(local(priv, "user.email"), "")
        self.assertEqual(local(priv, "user.name"), "")
        self.assertEqual(run.config_writes(), [])

    def test_global_config_is_never_written(self):
        pub = make_repo(self.tmp, "pub", "https://github.com/zbynekdrlik/pub")
        priv = make_repo(self.tmp, "priv", "https://github.com/zbynekdrlik/priv")
        run = FakeGh({"zbynekdrlik/pub": "PUBLIC"})
        self.install([pub, priv], run)
        self.assertFalse(os.path.exists(self.global_cfg),
                         "the global git config was written")
        for c in run.calls:
            self.assertNotIn("--global", c)
            self.assertNotIn("--system", c)

    def test_already_correct_repo_is_a_noop(self):
        pub = make_repo(self.tmp, "ok", "https://github.com/zbynekdrlik/ok")
        run = FakeGh({"zbynekdrlik/ok": "PUBLIC"})
        self.install([pub], run)
        # second install: identity cached, repo already correct
        run2 = FakeGh({"zbynekdrlik/ok": "PUBLIC"})
        self.install([pub], run2)
        self.assertEqual(run2.gh_calls, [], "a no-op box must cost zero gh calls")
        self.assertEqual(run2.config_writes(), [])
        self.assertEqual(local(pub, "user.email"), NOREPLY)

    def test_non_github_origin_is_untouched(self):
        other = make_repo(self.tmp, "gl", "https://gitlab.com/x/y.git")
        bare = make_repo(self.tmp, "noorigin", None)
        run = FakeGh()
        self.install([other, bare], run)
        self.assertEqual(run.gh_calls, [])
        self.assertEqual(run.config_writes(), [])

    def test_private_visibility_is_cached(self):
        priv = make_repo(self.tmp, "priv", "https://github.com/zbynekdrlik/priv")
        self.install([priv], FakeGh())
        run2 = FakeGh()
        self.install([priv], run2)
        self.assertEqual(
            [c for c in run2.gh_calls if c[1:3] == ["repo", "view"]], [],
            "a private repo's visibility is re-queried on every install")

    def test_gh_user_failure_is_loud_and_not_fatal(self):
        pub = make_repo(self.tmp, "pub", "https://github.com/zbynekdrlik/pub")
        run = FakeGh({"zbynekdrlik/pub": "PUBLIC"}, user_rc=1)
        result, _, err = self.install([pub], run)   # must not raise
        self.assertIn("WARNING", err)
        self.assertIn("gh api user", err)
        self.assertEqual(local(pub, "user.email"), "")
        # one failing identity lookup is reported once, not per checkout
        self.assertEqual(len([c for c in run.gh_calls
                              if c[1:3] == ["api", "user"]]), 1)
        self.assertIsNotNone(result)

    def test_gh_visibility_failure_is_loud_and_not_fatal(self):
        pub = make_repo(self.tmp, "pub", "https://github.com/zbynekdrlik/pub")
        run = FakeGh(repo_rc=1)
        _, _, err = self.install([pub], run)
        self.assertIn("WARNING", err)
        self.assertEqual(local(pub, "user.email"), "")

    def test_unexpected_exception_never_breaks_install(self):
        def boom():
            raise RuntimeError("walk exploded")
        _, _, err = self.install(boom, FakeGh())
        self.assertIn("FAILED", err)

    def test_roots_may_be_a_callable(self):
        pub = make_repo(self.tmp, "pub", "https://github.com/zbynekdrlik/pub")
        self.install(lambda: [pub], FakeGh({"zbynekdrlik/pub": "PUBLIC"}))
        self.assertEqual(local(pub, "user.email"), NOREPLY)

    def test_real_runner_under_test_touches_nothing(self):
        called = []

        def roots():
            called.append(1)
            return []
        out = io.StringIO()
        with redirect_stdout(out), \
                m.patch.dict(os.environ, {"PYTEST_CURRENT_TEST": "x"}):
            self.gi.install_step(home=self.home, roots=roots, run=None)
        self.assertEqual(called, [], "the real runner walked checkouts under test")
        self.assertIn("skipped under test", out.getvalue())


class TestReviewFixes(_Base):
    """Round-1 review findings on #1196 (F3–F7)."""

    def test_app_token_shim_box_is_skipped_quietly(self):
        pub = make_repo(self.tmp, "pub", "https://github.com/zbynekdrlik/pub")
        run = FakeGh({"zbynekdrlik/pub": "PUBLIC"})
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            self.gi.install_step(home=self.home, roots=[pub], run=run,
                                 app_shim=lambda: True,
                                 project_account=lambda: False)
        self.assertEqual(run.gh_calls, [])
        self.assertEqual(local(pub, "user.email"), "")
        self.assertIn("app-token", out.getvalue())
        self.assertNotIn("WARNING", err.getvalue())

    def test_onboard_step_with_real_home_is_inert_under_test(self):
        pub = make_repo(self.tmp, "proj", "https://github.com/zbynekdrlik/proj")
        run = FakeGh({"zbynekdrlik/proj": "PUBLIC"})
        with m.patch.dict(os.environ, {"PYTEST_CURRENT_TEST": "x"}):
            step = self.gi.onboard_step(pub, run=run)       # no home given
        self.assertEqual(run.gh_calls, [])
        self.assertEqual(step["status"], "skipped")
        self.assertIn("under test", step["detail"])
        self.assertEqual(local(pub, "user.email"), "")

    def test_claude_code_plugin_clones_are_never_touched(self):
        plug = make_repo(os.path.join(self.home, ".claude", "plugins",
                                      "marketplaces"), "caveman",
                         "https://github.com/JuliusBrussee/caveman.git")
        run = FakeGh({"JuliusBrussee/caveman": "PUBLIC"})
        self.install([plug], run)
        self.assertEqual(run.gh_calls, [])
        self.assertEqual(local(plug, "user.email"), "")

    def test_origin_regex_edge_cases(self):
        cases = {
            "ssh://git@github.com:22/o/r.git": "o/r",
            "ssh://git@github.com/o/r": "o/r",
            "git@github.com:o/r.git": "o/r",
            "https://github.com/o/r/": "o/r",
            "https://token@github.com/o/r.git": "o/r",
            "https://notgithub.com/o/r": None,
            "https://github.company.example/o/r": None,
        }
        for i, (url, want) in enumerate(cases.items()):
            path = make_repo(self.tmp, "edge%d" % i, url)
            self.assertEqual(self.gi.origin_slug(path), want, url)

    def test_identity_cache_expires(self):
        pub = make_repo(self.tmp, "pub", "https://github.com/zbynekdrlik/pub")
        old = {"identity": {"name": "stale", "email": "1+stale@x", "ts": 0}}
        self.gi.save_cache(self.home, old)
        run = FakeGh({"zbynekdrlik/pub": "PUBLIC"})
        self.install([pub], run)
        self.assertEqual(len([c for c in run.gh_calls
                              if c[1:3] == ["api", "user"]]), 1)
        self.assertEqual(local(pub, "user.email"), NOREPLY)


class TestReviewRound2(_Base):
    """Round-2 review findings on #1196 (gh timeout, crash paths, TTL)."""

    def test_every_gh_call_is_bounded_by_a_timeout(self):
        pub = make_repo(self.tmp, "pub", "https://github.com/zbynekdrlik/pub")
        run = FakeGh({"zbynekdrlik/pub": "PUBLIC"})
        self.install([pub], run)
        self.assertTrue(run.gh_kwargs)
        for kw in run.gh_kwargs:
            self.assertIsInstance(kw.get("timeout"), (int, float), kw)

    def test_the_accounts_own_gh_is_asked_when_the_path_lacks_it(self):
        """An install over ssh has no ~/.local/bin in PATH, and a project account's /usr/bin/gh has no login."""
        import cli_git_identity as gi
        for folder, says in ((Path(self.tmp, ".local", "bin"), "own"), (Path(self.tmp, "sys"), "system")):
            folder.mkdir(parents=True)
            (folder / "gh").write_text("#!/bin/sh\necho %s\n" % says)
            (folder / "gh").chmod(0o755)
        with m.patch.dict(os.environ, {"HOME": str(self.tmp), "PATH": "%s/sys:/usr/bin:/bin" % self.tmp}):
            self.assertEqual(gi._gh(["repo", "view"]).stdout, "own\n")
            Path(self.tmp, ".local", "bin", "gh").unlink()
            self.assertEqual(gi._gh(["repo", "view"]).stdout, "system\n")

    def test_a_project_account_leaves_the_clones_of_others_alone(self):
        """~/.cargo/advisory-dbs holds a clone of RustSec: the owner's name has no business there."""
        ours = make_repo(self.tmp, "pub", "https://github.com/zbynekdrlik/pub")
        theirs = make_repo(self.tmp, "db", "https://github.com/RustSec/advisory-db")
        import cli_git_identity as gi
        result = gi.apply([ours, theirs], self.tmp, identity=gi.owner_identity(),
                          run=FakeGh({"zbynekdrlik/pub": "PUBLIC", "RustSec/advisory-db": "PUBLIC"}))
        self.assertEqual(result["counts"], {"set": 1, "not-ours": 1})

    def test_hung_gh_is_loud_and_not_fatal(self):
        pub = make_repo(self.tmp, "pub", "https://github.com/zbynekdrlik/pub")
        hung = subprocess.TimeoutExpired(["gh", "api", "user"], 10)
        _, _, err = self.install([pub], FakeGh(gh_raises=hung))
        self.assertIn("WARNING", err)
        self.assertNotIn("FAILED", err)
        self.assertEqual(local(pub, "user.email"), "")

    def test_onboard_survives_a_missing_gh_binary(self):
        pub = make_repo(self.tmp, "proj", "https://github.com/zbynekdrlik/proj")
        err = io.StringIO()
        with redirect_stderr(err):
            step = self.gi.onboard_step(
                pub, run=FakeGh(gh_raises=FileNotFoundError("gh")),
                home=self.home)
        self.assertEqual(step["status"], "skipped")
        self.assertIn("WARNING", err.getvalue())

    def test_corrupt_cache_shapes_do_not_crash(self):
        pub = make_repo(self.tmp, "pub", "https://github.com/zbynekdrlik/pub")
        self.gi.save_cache(self.home, {"identity": "junk", "visibility": []})
        step = self.gi.onboard_step(pub, run=FakeGh({"zbynekdrlik/pub": "PUBLIC"}),
                                    home=self.home)
        self.assertEqual(step["status"], "applied")
        self.assertEqual(local(pub, "user.email"), NOREPLY)

    def test_corrupt_visibility_entry_is_requeried(self):
        pub = make_repo(self.tmp, "pub", "https://github.com/zbynekdrlik/pub")
        self.gi.save_cache(self.home, {
            "identity": {"name": "zbynekdrlik", "email": NOREPLY,
                         "ts": time.time()},
            "visibility": {"zbynekdrlik/pub": [5, time.time()]}})
        step = self.gi.onboard_step(pub, run=FakeGh({"zbynekdrlik/pub": "PUBLIC"}),
                                    home=self.home)
        self.assertEqual(step["status"], "applied")
        self.assertEqual(local(pub, "user.email"), NOREPLY)

    def test_stale_private_visibility_is_requeried(self):
        priv = make_repo(self.tmp, "priv", "https://github.com/zbynekdrlik/priv")
        self.gi.save_cache(self.home, {
            "identity": {"name": "zbynekdrlik", "email": NOREPLY,
                         "ts": time.time()},
            "visibility": {"zbynekdrlik/priv": ["PRIVATE", 0]}})
        run = FakeGh({"zbynekdrlik/priv": "PUBLIC"})    # it went public
        self.install([priv], run)
        self.assertEqual(local(priv, "user.email"), NOREPLY)


class TestWiring(_Base):
    def test_cmd_install_calls_the_step_helper(self):
        src = inspect.getsource(airuleset.cmd_install)
        calls = {n.func.attr if isinstance(n.func, ast.Attribute) else
                 getattr(n.func, "id", None)
                 for n in ast.walk(ast.parse(src)) if isinstance(n, ast.Call)}
        self.assertIn("_git_identity_install_step", calls)

    def test_helper_uses_the_checkout_walk(self):
        seen = {}

        def fake_step(home=None, roots=None, run=None):
            seen["home"], seen["roots"] = home, roots
        with m.patch.object(self.gi, "install_step", side_effect=fake_step):
            airuleset._git_identity_install_step()
        self.assertEqual(seen["home"], str(airuleset.CLAUDE_DIR.parent))
        self.assertTrue(callable(seen["roots"]))

    def test_onboard_sets_identity_on_a_public_repo(self):
        import cli_onboard as ob
        pub = make_repo(self.tmp, "proj", "https://github.com/zbynekdrlik/proj")
        run = FakeGh({"zbynekdrlik/proj": "PUBLIC"})
        step = self.gi.onboard_step(pub, run=run, home=self.home)
        self.assertEqual(step["step"], "git_identity")
        self.assertEqual(step["status"], "applied")
        self.assertEqual(local(pub, "user.email"), NOREPLY)
        # second run is satisfied, zero writes
        run2 = FakeGh({"zbynekdrlik/proj": "PUBLIC"})
        again = self.gi.onboard_step(pub, run=run2, home=self.home)
        self.assertEqual(again["status"], "satisfied")
        self.assertEqual(run2.config_writes(), [])
        self.assertIn("git_identity", ob.STEP_ORDER)

    def test_onboard_dry_run_writes_nothing(self):
        pub = make_repo(self.tmp, "proj", "https://github.com/zbynekdrlik/proj")
        run = FakeGh({"zbynekdrlik/proj": "PUBLIC"})
        step = self.gi.onboard_step(pub, run=run, dry_run=True, home=self.home)
        self.assertEqual(step["status"], "would-apply")
        self.assertEqual(local(pub, "user.email"), "")

    def test_onboard_gh_failure_is_a_skipped_step(self):
        pub = make_repo(self.tmp, "proj", "https://github.com/zbynekdrlik/proj")
        err = io.StringIO()
        with redirect_stderr(err):
            step = self.gi.onboard_step(pub, run=FakeGh(user_rc=1),
                                        home=self.home)
        self.assertEqual(step["status"], "skipped")
        self.assertIn("WARNING", err.getvalue())

    def test_onboard_project_runs_the_step(self):
        import cli_onboard
        src = inspect.getsource(cli_onboard.onboard_project)
        self.assertIn("cli_git_identity.onboard_step", src)


if __name__ == "__main__":
    unittest.main()
