"""#1509 (owner 22.12.2026: the status line warning "ma byt nahradeny mods"): the model of
each subagent on its row is a Claude Code mod, linked by install, and the deprecated
`subagentStatusLine` setting goes. The mod's hook runs here in node, as the engine calls it."""
import contextlib
import io
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

import airuleset
import cli_agent_model as badge

ROOT = Path(__file__).resolve().parent.parent
MOD = ROOT / "mods" / "agent-model"
OURS = {"type": "command", "command": 'bash "/home/x/.claude/airuleset-subagent-statusline.sh"'}

HARNESS = """
const { register } = await import(process.argv[1])
const hooks = []
register((event, matcher, hook) => hooks.push({ event, matcher, hook }))
const props = JSON.parse(process.argv[2])
const got = await hooks[0].hook({}, { component: 'AgentRow', requestId: 'a1', props }, e => e)
console.log(JSON.stringify({ count: hooks.length, event: hooks[0].event, matcher: hooks[0].matcher, got }))
"""


def row(**props):
    r = subprocess.run(["node", "--input-type=module", "-e", HARNESS, (MOD / "hooks" / "register.js").as_uri(),
                        json.dumps({"id": "a1", "label": "Reading files", **props})],
                       capture_output=True, text=True, timeout=30, check=True,
                       env={"PATH": os.environ["PATH"], "HOME": "/nonexistent"})
    return json.loads(r.stdout)


class TestMod(unittest.TestCase):
    def test_the_manifest_names_the_module_that_is_there(self):
        manifest = json.loads((MOD / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["name"], badge.NAME)
        (module,) = json.loads((MOD / "hooks" / "hooks.json").read_text(encoding="utf-8"))["modules"]
        self.assertTrue((MOD / "hooks" / module).is_file())

    def test_it_hooks_the_agent_rows_only(self):
        got = row(model="claude-sonnet-5-6")
        self.assertEqual((got["count"], got["event"], got["matcher"]),
                         (1, "ui.render", {"component": "AgentRow"}))

    def test_the_model_and_a_set_effort_stand_before_the_words_of_the_row(self):
        for props, label in (
                ({"model": "claude-sonnet-5-6"}, "sonnet-5.6 · Reading files"),
                ({"model": "claude-opus-5-6[1m]", "effort": "high"}, "opus-5.6 high · Reading files"),
                ({"model": "claude-haiku-4-5-20251001"}, "haiku-4.5 · Reading files"),
                ({"model": "sonnet"}, "sonnet · Reading files")):
            with self.subTest(props=props):
                self.assertEqual(row(**props)["got"]["props"], {"id": "a1", **props, "label": label})

    def test_a_row_without_a_model_is_left_as_it_is(self):
        self.assertEqual(row()["got"]["props"], {"id": "a1", "label": "Reading files"})


class TestInstallStep(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.claude = Path(tmp.name) / ".claude"
        self.claude.mkdir()
        self.settings = self.claude / "settings.json"
        self.link = self.claude / "skills" / "agent-model"
        self.shim = self.claude / "airuleset-subagent-statusline.sh"

    def install(self):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            ok = badge.install_step(ROOT, self.claude, str(self.settings))
        return ok, out.getvalue(), err.getvalue()

    def test_links_the_mod_and_takes_our_setting_and_script_away(self):
        self.settings.write_text(json.dumps({"model": "m", "subagentStatusLine": OURS, "statusLine": {"command": "x"}}))
        self.settings.chmod(0o640)
        self.shim.write_text("#!/bin/bash\n")
        ok, _, err = self.install()
        self.assertEqual((ok, err), (True, ""))
        self.assertEqual(self.link.resolve(), MOD)
        self.assertEqual(json.loads(self.settings.read_text()), {"model": "m", "statusLine": {"command": "x"}})
        self.assertEqual(self.settings.stat().st_mode & 0o777, 0o640)
        self.assertFalse(self.shim.exists())
        self.assertEqual(self.install(), (True, "", ""), "a second run changes nothing")

    def test_settings_behind_a_link_stay_behind_it(self):
        real = self.claude.parent / "dotfiles.json"
        real.write_text(json.dumps({"subagentStatusLine": OURS, "model": "m"}))
        self.settings.symlink_to(real)
        self.assertTrue(self.install()[0])
        self.assertTrue(self.settings.is_symlink())
        self.assertEqual(json.loads(real.read_text()), {"model": "m"})

    def test_the_link_is_no_unmanaged_skill(self):
        self.install()
        self.assertNotIn("agent-model", airuleset.check_skill_parity(self.claude / "skills")["extra"])

    def test_a_setting_of_the_user_stays(self):
        own = json.dumps({"subagentStatusLine": {"type": "command", "command": "~/mine.sh"}})
        self.settings.write_text(own)
        self.assertTrue(self.install()[0])
        self.assertEqual(self.settings.read_text(), own)

    def test_a_link_to_another_checkout_is_corrected(self):
        self.link.parent.mkdir()
        self.link.symlink_to(self.claude / "old" / "airuleset" / "mods" / "agent-model")
        self.assertTrue(self.install()[0])
        self.assertEqual(self.link.resolve(), MOD)

    def test_a_folder_or_link_of_the_user_stays_and_the_setting_still_goes(self):
        own = self.claude.parent / "mine"
        own.mkdir()
        for make in (lambda: self.link.mkdir(parents=True), lambda: self.link.symlink_to(own)):
            make()
            before = self.link.is_symlink(), self.link.resolve()
            self.settings.write_text(json.dumps({"subagentStatusLine": OURS}))
            ok, out, _ = self.install()
            self.assertTrue(ok, "a user's own skill never makes the deploy red")
            self.assertIn("not ours", out)
            self.assertEqual((self.link.is_symlink(), self.link.resolve()), before)
            self.assertEqual(json.loads(self.settings.read_text()), {})
            self.link.unlink() if self.link.is_symlink() else self.link.rmdir()

    def test_unreadable_settings_fail_the_step_and_are_kept(self):
        self.settings.write_text("{ not json")
        ok, _, err = self.install()
        self.assertFalse(ok)
        self.assertIn("agent model badge", err)
        self.assertEqual(self.settings.read_text(), "{ not json")

    def test_install_runs_the_step_and_the_old_renderer_is_gone(self):
        text = (ROOT / "airuleset.py").read_text(encoding="utf-8")
        call = 'install_failed |= not __import__("cli_agent_model").install_step(REPO_DIR, CLAUDE_DIR, SETTINGS_JSON)'
        self.assertEqual((text.count(call), text.count("subagent_statusline")), (1, 0))
        self.assertFalse((ROOT / "subagent_statusline.py").exists())


if __name__ == "__main__":
    unittest.main()
