"""#1658 (owner 1.1.2027): who calls a paid AI service says what for, and a big job says its price before it runs."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "tests"))

from _hook_state_cleanup import hermetic_hook_env  # noqa: E402

MARK = "### Paid AI calls"


class Rule(unittest.TestCase):
    def setUp(self):
        self.env = hermetic_hook_env(self, TMPDIR=self.enterContext(tempfile.TemporaryDirectory()))
        self.n = 0

    def told(self, tool, **tool_input):
        self.n += 1
        done = subprocess.run(["bash", str(REPO / "hooks/inject-situational-rule.sh")], env=self.env, capture_output=True, text=True, timeout=30, input=json.dumps(
            {"session_id": "paid1658-%s-%d" % (self.id()[-12:], self.n), "cwd": "/", "hook_event_name": "PreToolUse", "tool_name": tool, "tool_input": tool_input}))
        self.assertEqual(done.returncode, 0, done.stderr)
        return MARK in done.stdout

    def test_who_writes_or_makes_such_a_call_reads_it(self):
        call = 'let url = "https://openrouter.ai/api/v1/chat/completions";'
        self.assertTrue(self.told("Write", file_path="/p/src/ai/client.rs", content=call))
        self.assertTrue(self.told("Edit", file_path="/p/src/say.py", old_string="x", new_string='"https://tts-rt.soniox.com/tts"'))
        self.assertTrue(self.told("Bash", command='curl -s "https://openrouter.ai/api/v1/chat/completions" -d @body.json'))
        self.assertTrue(self.told("Bash", command="python3 - <<'EOF'\nurlopen('https://api.soniox.com/v1/transcriptions')\nEOF"))

    def test_others_do_not(self):
        self.assertFalse(self.told("Write", file_path="/p/tests/client_test.rs", content='"https://openrouter.ai/api/v1/chat/completions"'))
        self.assertFalse(self.told("Write", file_path="/p/README.md", content="see https://openrouter.ai/docs/faq"))
        self.assertFalse(self.told("Bash", command="grep -rn soniox src"))

    def test_every_account_has_it(self):
        self.assertIn("rules/paid-ai.md", (REPO / "profiles/universal.profile").read_text().splitlines())
        text = (REPO / "rules/paid-ai.md").read_text()
        for wanted in ("field `user`", "`client_reference_id`", "says its price before it runs", "above 1 USD tell airuleset"):
            self.assertIn(wanted, text)


if __name__ == "__main__":
    unittest.main()
