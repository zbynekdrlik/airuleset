"""Tests for the managed statusline script and its settings.json wiring, and for
the caveman plugin staying off (#1505)."""

import json
import sys
import tempfile
import unittest.mock as m
from io import StringIO
from pathlib import Path
from unittest import TestCase, main

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import airuleset


class TestStatuslineSettings1505(TestCase):
    """#1505: the statusline stays managed; the caveman plugin is off."""

    def test_points_at_the_managed_script_and_keeps_other_keys(self):
        src = {"effortLevel": "xhigh", "enabledPlugins": {"a@b": True},
               "statusLine": {"type": "command", "command": "old"}}
        out = airuleset.reconcile_statusline_settings(src)
        self.assertEqual(out["statusLine"],
                         {"type": "command", "command": airuleset.CAVEMAN_STATUSLINE_COMMAND, "refreshInterval": 60})
        self.assertEqual((out["effortLevel"], out["enabledPlugins"]), ("xhigh", {"a@b": True}))
        self.assertEqual(src["statusLine"]["command"], "old")
        self.assertEqual(airuleset.reconcile_statusline_settings(out), out)

    def test_the_caveman_plugin_is_switched_off_where_it_was_on(self):
        out = airuleset.reconcile_managed_plugins({"enabledPlugins": {"caveman@caveman": True}})
        self.assertIs(out["enabledPlugins"]["caveman@caveman"], False)

    def test_setup_writes_the_script_and_never_calls_the_claude_cli(self):
        with tempfile.TemporaryDirectory() as t:
            d = Path(t)
            with m.patch.object(airuleset, "SETTINGS_JSON", d / "settings.json"), \
                    m.patch.object(airuleset, "CAVEMAN_SHIM_DEST", d / "sl.sh"), \
                    m.patch("subprocess.run") as run, m.patch("sys.stdout", StringIO()):
                self.assertTrue(airuleset.setup_statusline())
            run.assert_not_called()
            self.assertIn("tickets_segment", (d / "sl.sh").read_text())
            self.assertIn("statusLine", json.loads((d / "settings.json").read_text()))

    def test_setup_reports_a_broken_settings_file(self):
        with tempfile.TemporaryDirectory() as t:
            d = Path(t)
            (d / "settings.json").write_text("{broken")
            with m.patch.object(airuleset, "SETTINGS_JSON", d / "settings.json"), \
                    m.patch.object(airuleset, "CAVEMAN_SHIM_DEST", d / "sl.sh"), \
                    m.patch("sys.stdout", StringIO()), m.patch("sys.stderr", StringIO()):
                self.assertFalse(airuleset.setup_statusline())
            self.assertEqual((d / "settings.json").read_text(), "{broken")


class TestFooterStillRecognised1505(TestCase):
    """The watchdog tells the footer from the input box by two of its segments;
    the badge was one of them, now the account email is."""

    def test_a_short_footer_without_the_badge_is_chrome(self):
        import watchdog
        self.assertTrue(watchdog._is_bottom_chrome("I 3  someone@example.com"))
        self.assertTrue(watchdog._is_bottom_chrome("I 3  5h 7%(4h)  wk 63%  someone@example.com"))

    def test_typed_text_with_an_email_is_not(self):
        import watchdog
        for line in ("posli to na someone@example.com", "sprav I 3 a napis na someone@example.com"):
            self.assertFalse(watchdog._is_bottom_chrome(line), line)


class TestCavemanShim(TestCase):

    def test_shim_never_errors_when_caveman_absent(self):
        # Must exit 0 (print nothing it can't render) so a missing plugin or a
        # malformed payload can never break the prompt render.
        self.assertIn("exit 0", airuleset.CAVEMAN_SHIM_CONTENT)
        self.assertNotIn("set -e", airuleset.CAVEMAN_SHIM_CONTENT)

    def test_shim_no_longer_renders_a_context_fill_bar(self):
        # #223 -- the ctx-fill BAR ("ctx ███░░░") was dropped; the context
        # size stays visible only via the 'ctx <size> ~$<cost>' segment
        # (statusbar.context_cost_segment), composed further down. Match the
        # removed CODE SHAPE, never a comment phrase (a comment explaining
        # the removal legitimately mentions the removed thing by name).
        c = airuleset.CAVEMAN_SHIM_CONTENT
        self.assertNotIn('bar = "█"', c)
        self.assertNotIn("filled = round(pct / 10.0)", c)

    def test_shim_renders_usage_limits(self):
        c = airuleset.CAVEMAN_SHIM_CONTENT
        # Also renders the 5h + weekly usage-limit meters from rate_limits.
        self.assertIn("rate_limits", c)
        self.assertIn("five_hour", c)
        self.assertIn("seven_day", c)


class TestCavemanShimBehavior(TestCase):
    """Run the shim as a real subprocess against a fake HOME + sample stdin."""

    import os
    import subprocess
    import tempfile
    import json

    def _run(self, payload, with_caveman=True):
        import os
        import subprocess
        import tempfile
        import json
        with tempfile.TemporaryDirectory() as home:
            if with_caveman:
                cav = os.path.join(
                    home, ".claude/plugins/cache/caveman/caveman/abc123/hooks"
                )
                os.makedirs(cav)
                sl = os.path.join(cav, "caveman-statusline.sh")
                with open(sl, "w") as fh:
                    fh.write('#!/usr/bin/env bash\nprintf "[CAVEMAN:LITE]"\n')
                os.chmod(sl, 0o755)
            shim = os.path.join(home, "shim.sh")
            with open(shim, "w") as fh:
                fh.write(airuleset.CAVEMAN_SHIM_CONTENT)
            env = dict(os.environ)
            env["HOME"] = home
            # #313 pt 4: TMUX_PANE MUST NOT leak from this real process into
            # the shim subprocess -- this worker's own session genuinely
            # runs inside a live tmux pane, and an inherited TMUX_PANE would
            # make statusbar.pane_width() shell out to the REAL tmux binary,
            # non-deterministically sizing (and possibly trimming) the
            # render against whatever pane the TEST happens to run in. Every
            # test that needs width-budget trimming sets it back explicitly.
            env.pop("TMUX_PANE", None)
            r = subprocess.run(
                ["bash", shim],
                input=json.dumps(payload),
                capture_output=True,
                text=True,
                env=env,
            )
            return r

    def test_no_caveman_badge_even_with_the_plugin_on_disk(self):
        # #223 -- the context-fill BAR was dropped entirely; the context
        # size stays visible only through the 'ctx <size> ~$<cost>'
        # segment (needs a model id, unlike the removed bar).
        r = self._run(
            {
                "model": {"id": "claude-opus-5"},
                "context_window": {
                    "used_percentage": 18,
                    "context_window_size": 1000000,
                    "total_input_tokens": 177186,
                    "current_usage": {
                        "input_tokens": 2,
                        "cache_read_input_tokens": 175516,
                        "cache_creation_input_tokens": 1668,
                    },
                },
            }
        )
        self.assertEqual(r.returncode, 0)
        self.assertNotIn("caveman", r.stdout.lower())   # #1505
        self.assertNotIn("█", r.stdout)
        self.assertNotIn("░", r.stdout)
        self.assertIn("ctx 177K", r.stdout)


    def test_no_context_fill_bar_even_without_caveman(self):
        # No caveman plugin on disk -> no tag, and no ctx bar either (#223).
        r = self._run(
            {"context_window": {"used_percentage": 42, "context_window_size": 1000000,
                                "total_input_tokens": 420000}},
            with_caveman=False,
        )
        self.assertEqual(r.returncode, 0)
        self.assertNotIn("caveman", r.stdout.lower())
        self.assertNotIn("█", r.stdout)
        self.assertNotIn("░", r.stdout)

    def test_malformed_payload_never_errors(self):
        r = self._run("not json at all")  # passed through json.dumps -> a string
        self.assertEqual(r.returncode, 0)

    def test_usage_limits_render_with_context(self):
        r = self._run(
            {
                "model": {"id": "claude-opus-5"},
                "context_window": {
                    "used_percentage": 18,
                    "context_window_size": 1000000,
                    "total_input_tokens": 177186,
                    "current_usage": {
                        "input_tokens": 2,
                        "cache_read_input_tokens": 175516,
                        "cache_creation_input_tokens": 1668,
                    },
                },
                "rate_limits": {
                    "five_hour": {"used_percentage": 21, "resets_at": 0},
                    "seven_day": {"used_percentage": 97, "resets_at": 0},
                },
            }
        )
        self.assertEqual(r.returncode, 0)
        self.assertIn("ctx 177K", r.stdout)
        self.assertIn("5h 21%", r.stdout)
        self.assertIn("wk 97%", r.stdout)

    def test_usage_limits_render_without_context(self):
        # No context_window block, but rate_limits present -> limits.
        r = self._run(
            {
                "rate_limits": {
                    "five_hour": {"used_percentage": 5},
                    "seven_day": {"used_percentage": 60},
                }
            }
        )
        self.assertEqual(r.returncode, 0)
        self.assertIn("5h 5%", r.stdout)
        self.assertIn("wk 60%", r.stdout)

    def test_model_segment_renders_through_the_real_shim(self):
        # Adversarial review MINOR-2: the old assertIn("model_segment",
        # CAVEMAN_SHIM_CONTENT) test has no teeth -- replacing the actual
        # append call with a no-op still matches the substring. Render the
        # REAL shim as a subprocess (the pattern the ticket segment above
        # already uses) and assert the tier word is genuinely in stdout.
        r = self._run({"model": {"id": "claude-opus-5"}})
        self.assertEqual(r.returncode, 0)
        self.assertIn("opus", r.stdout)


class TestCavemanShimAccountSegments(TestCase):
    """End-to-end: the account-email segment (#223), sourced from
    ~/.claude.json, rendered through the REAL shim. #928 removed the
    'sub <D.M.>(<Nd>)' renewal anchor — only the email remains.
    Every degraded case (no ~/.claude.json, no oauthAccount, stale
    per-model usage cache) must render the REST of the line and simply
    omit the affected segment -- never raise, never break the prompt
    render (the shim's existing contract)."""

    def _render(self, payload, claude_json=None, usage_cache=None):
        import json as _json
        import os as _os
        import subprocess as _subprocess
        import tempfile as _tempfile
        with _tempfile.TemporaryDirectory() as home:
            if claude_json is not None:
                Path(home, ".claude.json").write_text(_json.dumps(claude_json))
            if usage_cache is not None:
                _os.makedirs(_os.path.join(home, ".claude"), exist_ok=True)
                Path(home, ".claude", "airuleset-usage-cache.json").write_text(
                    _json.dumps(usage_cache))
            shim = _os.path.join(home, "shim.sh")
            with open(shim, "w") as fh:
                fh.write(airuleset.CAVEMAN_SHIM_CONTENT)
            env = dict(_os.environ)
            env["HOME"] = home
            env.pop("TMUX_PANE", None)   # #313 pt 4 -- see _run's own note
            return _subprocess.run(["bash", shim], input=_json.dumps(payload),
                                   capture_output=True, text=True, env=env)

    def test_email_renders_without_sub_928(self):
        # #928: 'sub' is removed — only the email renders in the identity block.
        r = self._render(
            {"workspace": {"current_dir": "/tmp/nowhere"}},
            claude_json={"oauthAccount": {
                "subscriptionCreatedAt": "2026-01-12T16:34:03.439322Z",
                "emailAddress": "drlik.marek@gmail.com"}})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("sub ", r.stdout)
        self.assertIn("drlik.marek@gmail.com", r.stdout)

    def test_missing_claude_json_omits_both_but_renders_the_rest(self):
        r = self._render({"rate_limits": {
            "five_hour": {"used_percentage": 13}}})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("5h 13%", r.stdout)
        self.assertNotIn("sub ", r.stdout)
        self.assertNotIn("@", r.stdout)

    def test_missing_oauth_account_omits_both_but_renders_the_rest(self):
        r = self._render({"rate_limits": {"five_hour": {"used_percentage": 13}}},
                         claude_json={"someOtherKey": True})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("5h 13%", r.stdout)
        self.assertNotIn("sub ", r.stdout)
        self.assertNotIn("@", r.stdout)

    def test_email_renders_even_without_subscription_created_at_928(self):
        # #928: sub is removed, so an unparseable date has no effect.
        r = self._render(
            {"rate_limits": {"five_hour": {"used_percentage": 13}}},
            claude_json={"oauthAccount": {
                "subscriptionCreatedAt": "not-a-real-date",
                "emailAddress": "drlik.marek@gmail.com"}})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("5h 13%", r.stdout)
        self.assertNotIn("sub ", r.stdout)
        self.assertIn("drlik.marek@gmail.com", r.stdout)

    def test_stale_usage_cache_omits_only_the_per_model_window(self):
        r = self._render(
            {"rate_limits": {"five_hour": {"used_percentage": 13}}},
            claude_json={"oauthAccount": {
                "subscriptionCreatedAt": "2026-01-12T16:34:03Z",
                "emailAddress": "drlik.marek@gmail.com"}},
            usage_cache={"ts": 1, "windows": [   # ancient -- older than 6h
                {"group": "weekly", "percent": 25, "model": "Fable",
                 "resets_at": "2099-01-01T00:00:00+00:00", "is_active": True}]})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("5h 13%", r.stdout)
        self.assertNotIn("F 25%", r.stdout)
        # everything else on the line still renders fine (#928: no sub)
        self.assertNotIn("sub ", r.stdout)
        self.assertIn("drlik.marek@gmail.com", r.stdout)

    def test_garbage_claude_json_never_breaks_the_render(self):
        import json as _json
        import os as _os
        import subprocess as _subprocess
        import tempfile as _tempfile
        with _tempfile.TemporaryDirectory() as home:
            Path(home, ".claude.json").write_text("{not valid json at all")
            shim = _os.path.join(home, "shim.sh")
            with open(shim, "w") as fh:
                fh.write(airuleset.CAVEMAN_SHIM_CONTENT)
            env = dict(_os.environ)
            env["HOME"] = home
            env.pop("TMUX_PANE", None)   # #313 pt 4 -- see _run's own note
            r = _subprocess.run(["bash", shim],
                                input=_json.dumps({"rate_limits": {
                                    "five_hour": {"used_percentage": 13}}}),
                                capture_output=True, text=True, env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("5h 13%", r.stdout)
        self.assertNotIn("sub ", r.stdout)


if __name__ == "__main__":
    main()


class TestCavemanShimTickets(TestCase):
    """The shim renders the 🎫 ticket segment (the LIVE obligation-ticket
    count, #367) via statusbar.py — REPO_DIR is baked in at install time."""

    def test_render_substitutes_repo_dir(self):
        c = airuleset.render_caveman_shim()
        self.assertNotIn("{{REPO_DIR}}", c)
        self.assertIn(str(airuleset.REPO_DIR), c)
        # the raw constant keeps the placeholder + the segment wiring
        self.assertIn("{{REPO_DIR}}", airuleset.CAVEMAN_SHIM_CONTENT)
        self.assertIn("tickets_segment", airuleset.CAVEMAN_SHIM_CONTENT)

    def test_render_substitutes_managed_model(self):
        # Adversarial review MINOR-1: baking MANAGED_MODEL into the shim at
        # RENDER time (same shape as {{REPO_DIR}} above, and the launch
        # script's own {{MANAGED_MODEL}} substitution) means the rendered
        # shim never pays a per-prompt `import airuleset` -- it passes the
        # literal value straight to model_segment(..., managed_model=...).
        c = airuleset.render_caveman_shim()
        self.assertNotIn("{{MANAGED_MODEL}}", c)
        self.assertIn(airuleset.MANAGED_MODEL, c)
        # the raw constant keeps the placeholder
        self.assertIn("{{MANAGED_MODEL}}", airuleset.CAVEMAN_SHIM_CONTENT)
        self.assertIn("model_segment", airuleset.CAVEMAN_SHIM_CONTENT)

    def test_install_write_site_uses_render(self):
        # the write must go through render_caveman_shim() — a raw-constant write
        # would ship an unsubstituted {{REPO_DIR}} and silently kill the segment
        import inspect
        src = inspect.getsource(airuleset.setup_statusline)
        self.assertIn("render_caveman_shim()", src)

    def test_shim_renders_ticket_segment_from_caches(self):
        import json as _json
        import os as _os
        import subprocess
        import tempfile
        import time as _time
        import statusbar
        with tempfile.TemporaryDirectory() as home:
            cwd = "/home/x/devel/demo"
            d = statusbar.cache_dir(home)
            d.mkdir(parents=True)
            (d / (statusbar.cwd_key(cwd) + ".json")).write_text(_json.dumps(
                {"open": 14, "name": "demo", "root": cwd,
                 "ts": int(_time.time())}))
            # #367: a progress-cache file (once the source of the 'run D/T'
            # badge) must be COMPLETELY INERT to the render now -- seeded
            # here specifically to prove that, through the REAL shim.
            pd = statusbar.progress_dir(home)
            pd.mkdir(parents=True)
            (pd / "demo.json").write_text(_json.dumps(
                {"done": 3, "remaining": 14, "ts": int(_time.time())}))
            shim = _os.path.join(home, "shim.sh")
            with open(shim, "w") as fh:
                fh.write(airuleset.render_caveman_shim())
            env = {**_os.environ, "HOME": home}
            env.pop("TMUX_PANE", None)   # #313 pt 4 -- see _run's own note
            r = subprocess.run(
                ["bash", shim],
                input=_json.dumps({"workspace": {"current_dir": cwd},
                                   "context_window": {"used_percentage": 10}}),
                capture_output=True, text=True,
                env=env)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("I 14", r.stdout)
            self.assertNotIn("run", r.stdout)


class TestShimColdStart956(TestCase):
    """#956: after `claude --resume` the shim's cwd resolution chain falls
    through to "" when the JSON has neither workspace.current_dir nor cwd,
    so tickets_segment("") returns "" without spawning a refresh.

    These tests run the RENDERED shim (real REPO_DIR so `import statusbar`
    succeeds) under a fake HOME and assert:
      - with only `cwd` key → spawn marker appears
      - with neither key but PWD set → spawn marker appears (the fix)
      - with nothing at all → shim-errors.log written (the diagnostic)
    """

    def _run_rendered_shim(self, payload, env_overrides=None, cwd_override=None):
        """Run the RENDERED shim as a subprocess under a fake HOME.

        cwd_override: set the subprocess cwd (and bash PWD via it).
        A non-repo cwd avoids real `gh` calls from _spawn_refresh (#370).
        """
        import json
        import os
        import subprocess
        import tempfile

        import statusbar

        with tempfile.TemporaryDirectory() as home:
            # Render the shim with the real REPO_DIR so import statusbar works
            shim_content = airuleset.render_caveman_shim()
            shim = os.path.join(home, "shim.sh")
            with open(shim, "w") as fh:
                fh.write(shim_content)
            env = dict(os.environ)
            env["HOME"] = home
            env.pop("TMUX_PANE", None)
            env.pop("PYTHONPATH", None)  # B2: don't leak dev PYTHONPATH
            if env_overrides:
                env.update(env_overrides)
            # Default cwd to the fake home (a non-repo dir) so _spawn_refresh's
            # detached `tickets-status --refresh` finds no git remote and makes
            # zero real GraphQL calls (Y1 fix).
            run_cwd = cwd_override or home
            r = subprocess.run(
                ["bash", shim],
                input=json.dumps(payload),
                capture_output=True,
                text=True,
                env=env,
                cwd=run_cwd,
            )
            # Collect spawn markers
            ts_dir = os.path.join(home, ".claude", "tickets-status")
            markers = []
            if os.path.isdir(ts_dir):
                markers = [f for f in os.listdir(ts_dir) if f.startswith(".spawn-")]
            log_path = os.path.join(ts_dir, "shim-errors.log")
            log_content = ""
            if os.path.isfile(log_path):
                with open(log_path) as fh:
                    log_content = fh.read()
            return r, markers, log_content, statusbar

    def test_cwd_key_produces_spawn_marker(self):
        """When JSON has `cwd`, _spawn_refresh must fire for that exact key."""
        target_cwd = "/tmp/test-repo-956"
        r, markers, _, sb = self._run_rendered_shim(
            {"cwd": target_cwd},
        )
        self.assertEqual(r.returncode, 0)
        expected = ".spawn-" + sb.cwd_key(target_cwd)
        self.assertIn(expected, markers,
                      "spawn marker for the JSON cwd must appear")

    def test_pwd_fallback_produces_spawn_marker(self):
        """When JSON has NEITHER workspace.current_dir NOR cwd, the shim
        must fall back to $PWD for cwd resolution (#956).

        Bash resets PWD to the real cwd, so we set cwd_override to a
        known non-repo tmp dir — bash's PWD then equals that dir, and
        the shim's os.environ.get('PWD') picks it up as the fallback."""
        import tempfile
        with tempfile.TemporaryDirectory() as target:
            r, markers, _, sb = self._run_rendered_shim(
                {"rate_limits": {"five_hour": {"used_percentage": 10}}},
                cwd_override=target,
            )
            self.assertEqual(r.returncode, 0)
            expected = ".spawn-" + sb.cwd_key(target)
            self.assertIn(expected, markers,
                          "spawn marker from PWD fallback must appear "
                          "with the exact key for the subprocess cwd")

    def test_import_error_logs_diagnostic(self):
        """When import statusbar fails (broken REPO_DIR), the shim must
        log to shim-errors.log (#956 diagnostic)."""
        import os
        import subprocess
        import tempfile

        with tempfile.TemporaryDirectory() as home:
            # Write the shim with a BOGUS repo path so import statusbar fails
            shim_content = (airuleset.CAVEMAN_SHIM_CONTENT
                            .replace("{{REPO_DIR}}", "/nonexistent/repo/path")
                            .replace("{{MANAGED_MODEL}}", "claude-fable-5-1[1m]"))
            shim = os.path.join(home, "shim.sh")
            with open(shim, "w") as fh:
                fh.write(shim_content)
            env = dict(os.environ)
            env["HOME"] = home
            env.pop("TMUX_PANE", None)
            env.pop("PYTHONPATH", None)  # B2: don't leak dev PYTHONPATH
            # cwd=home so Python doesn't find statusbar.py in the real repo
            r = subprocess.run(
                ["bash", shim],
                input='{"cwd": "/tmp/test"}',
                capture_output=True,
                text=True,
                env=env,
                cwd=home,
            )
            self.assertEqual(r.returncode, 0)
            log_path = os.path.join(
                home, ".claude", "tickets-status", "shim-errors.log")
            self.assertTrue(os.path.isfile(log_path),
                            "shim-errors.log must be created on import failure")
            with open(log_path) as fh:
                log = fh.read()
            self.assertIn("import-error", log,
                          "shim-errors.log must record the import failure")
