"""The second tmux window with a model behind a gateway is gone (ref issue 1585).

Install takes away what it once put on a machine, once, and the main window is
what it was: its launcher, its one tmux window, its settings and its status line.
"""
import inspect
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import airuleset  # noqa: E402
import cli_bashrc_appliers  # noqa: E402
import cli_settings_migrations  # noqa: E402
import cli_tmux_provisioning  # noqa: E402
import statusbar  # noqa: E402

UNIT = ".config/systemd/user/model-gateway.service"
CONFIG = (".config/airuleset/model-gateway.yaml", ".config/airuleset/model-gateway.env",
          ".config/airuleset/model_gateway_spend_logger.py",
          ".config/airuleset/__pycache__/model_gateway_spend_logger.cpython-312.pyc",
          ".claude/airuleset-model-gateway.json", ".claude/airuleset-model-backends.json",
          ".local/share/airuleset/model-gateway-venv/bin/litellm")
# The key store of the account, another part's config, and the record of what it cost.
STAYS = (".secrets/model-gateway.master", ".secrets/openrouter.key",
         ".config/airuleset/access-people.json", ".config/airuleset/model-gateway-spend.jsonl",
         ".config/systemd/user/filedrop.service")


class TestInstallTakesTheGatewayAway(unittest.TestCase):

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.calls = []

    def put(self, *names):
        for name in names:
            path = self.home / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("x")

    def there(self, *names):
        return [n for n in names if (self.home / n).exists()]

    def remove(self, rc=0):
        import cli_retired_gateway

        def systemctl(args):
            self.calls.append((args, (self.home / UNIT).exists()))
            return rc, "", "Failed to connect to bus" if rc else ""
        return cli_retired_gateway.remove_gateway(home=self.home, systemctl=systemctl)

    def test_stops_the_service_and_deletes_the_unit_and_its_config(self):
        self.put(UNIT, *CONFIG, *STAYS)
        line = self.remove()
        # systemd is asked while it can still read the unit, and told when it is gone
        self.assertEqual(self.calls, [(["disable", "--now", "model-gateway.service"], True),
                                      (["daemon-reload"], False)])
        self.assertEqual(self.there(UNIT, *CONFIG), [])
        self.assertFalse((self.home / ".local/share/airuleset/model-gateway-venv").exists())
        self.assertEqual(self.there(*STAYS), list(STAYS))
        self.assertIn("removed", line)

    def test_a_run_that_failed_half_way_is_repeated_in_full(self):
        other = ".config/airuleset/__pycache__/other.cpython-312.pyc"
        self.put(UNIT, *CONFIG, other)
        with mock.patch("cli_retired_gateway.shutil.rmtree", side_effect=PermissionError):
            self.assertRaises(PermissionError, self.remove)
        self.assertEqual(self.there(UNIT), [UNIT])
        self.calls.clear()
        self.remove()
        self.assertEqual([args[0] for args, _ in self.calls], ["disable", "daemon-reload"])
        self.assertEqual(self.there(UNIT, *CONFIG, other), [other])

    def test_a_machine_without_it_is_left_alone(self):
        self.put(*STAYS)
        self.assertEqual(self.remove(), "")
        self.assertEqual(self.calls, [])
        self.assertEqual(self.there(*STAYS), list(STAYS))

    def test_the_second_install_has_nothing_to_do(self):
        self.put(UNIT, *CONFIG)
        self.remove()
        self.calls.clear()
        self.assertEqual(self.remove(), "")
        self.assertEqual(self.calls, [])

    def test_a_service_that_would_not_stop_keeps_its_files(self):
        """Else it would run on with no unit to stop it by; the next install tries again."""
        self.put(UNIT, *CONFIG)
        line = self.remove(rc=1)
        self.assertEqual(self.there(UNIT, *CONFIG), [UNIT, *CONFIG])
        self.assertIn("Failed to connect to bus", line)

    def test_config_without_a_unit_goes_too(self):
        self.put(*CONFIG)
        self.remove()
        self.assertEqual(self.there(*CONFIG), [])
        self.assertNotIn("disable", [args[0] for args, _ in self.calls])

    def test_install_runs_it(self):
        self.assertIn("remove_gateway()", inspect.getsource(airuleset.cmd_install))

    def test_install_deletes_the_launcher_and_the_prompt_of_the_window(self):
        claude = self.home / ".claude"
        old = [".claude/airuleset-claude-impl.sh", ".claude/airuleset-implementer.md",
               ".claude/airuleset-implementer-session",
               ".claude/airuleset-model-backend.json", ".claude/airuleset-model-gateway-apikey.sh"]
        self.put(*old)
        cli_bashrc_appliers.apply_ultracode_launcher(
            self.home / ".bashrc", claude / "launch.sh", claude / "history.py", claude / "popup.sh")
        self.assertEqual(self.there(*old), [])


class TestTheMainWindowIsAsBefore(unittest.TestCase):

    def test_the_shell_offers_the_launchers_of_the_main_window(self):
        names = [ln.split("()")[0] for ln in
                 cli_bashrc_appliers.ULTRACODE_BASHRC_BLOCK.splitlines() if "() {" in ln]
        self.assertEqual(names, ["claude", "claude-new", "claude-ultracode", "claude-plain",
                                 "claude-fullscreen", "claude-history"])

    def test_a_new_session_has_one_window(self):
        self.assertEqual(cli_tmux_provisioning._session_created_hook_value("miva1", []),
                         "rename-window miva1")
        self.assertNotIn("new-window", cli_bashrc_appliers.render_tmux_attach_block("miva1"))

    def test_the_status_line_names_the_account(self):
        with tempfile.TemporaryDirectory() as home, \
                mock.patch.dict(os.environ, {"AIRULESET_ROLE": "implementer"}):
            (Path(home) / ".claude.json").write_text(json.dumps(
                {"oauthAccount": {"emailAddress": "x@y.z"}}))
            self.assertIn("x@y.z", statusbar.account_email_segment(home=home))

    def test_sessions_of_one_account_may_write_to_each_other(self):
        out = airuleset.apply_managed_settings_defaults({})
        self.assertEqual(out["crossSessionInbound"], "accept")

    def test_settings_of_the_gateway_are_healed_and_the_users_own_stay(self):
        out = airuleset.apply_managed_settings_defaults({
            "env": {"ANTHROPIC_BASE_URL": "http://gw:4000", "ANTHROPIC_MODEL": "impl-main",
                    "ANTHROPIC_DEFAULT_OPUS_MODEL": "impl-main", "ANTHROPIC_DEFAULT_SONNET_MODEL": "impl-sub",
                    "ANTHROPIC_DEFAULT_HAIKU_MODEL": "impl-fast", "CLAUDE_CODE_SUBAGENT_MODEL": "impl-sub",
                    "CLAUDE_CODE_DISABLE_ADAPTIVE_THINKING": "1", "API_TIMEOUT_MS": "900000", "USER_OWN_KEY": "keep-me"},
            "apiKeyHelper": cli_settings_migrations._L2_MANAGED_APIKEY_HELPER})
        self.assertEqual({k for k in out["env"] if k.startswith(("ANTHROPIC_", "API_TIMEOUT")) or "impl-" in out["env"][k] or k.endswith("ADAPTIVE_THINKING")}, set())
        self.assertNotIn("apiKeyHelper", out)
        self.assertEqual(out["env"]["USER_OWN_KEY"], "keep-me")
        self.assertEqual(out["model"], airuleset.MANAGED_MODEL)
        own = airuleset.apply_managed_settings_defaults({"apiKeyHelper": "/usr/bin/user-own"})
        self.assertEqual(own["apiKeyHelper"], "/usr/bin/user-own")


if __name__ == "__main__":
    unittest.main()
