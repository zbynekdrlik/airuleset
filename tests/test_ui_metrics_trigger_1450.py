"""#1450: the UI usage-metrics rule reaches every UI stack on WRITE.

The rule was paths-scoped to *.html/*.css/*.js, so a Leptos (*.rs) or React
UI never loaded it (dcontroller Map, owner 7.12.2026). Drives the real
injector: UI writes inject rules/web-frontend.md next to their siblings,
non-UI Rust and test files do not.
"""
import json
import subprocess
import unittest
import uuid
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _hook_state_cleanup import hermetic_hook_env  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
HOOK = ROOT / "hooks" / "inject-situational-rule.sh"
MARK = "UI usage data drives UI layout"


def _inject(tc, path, content):
    payload = {"session_id": str(uuid.uuid4()), "hook_event_name": "PreToolUse", "tool_name": "Write",
               "tool_input": {"file_path": path, "content": content}}
    r = subprocess.run(["bash", str(HOOK)], input=json.dumps(payload), capture_output=True,
                       text=True, timeout=60, env=hermetic_hook_env(tc))
    return r.stdout


class TestUiMetricsTrigger(unittest.TestCase):
    def test_leptos_component_gets_rule_and_logging(self):
        out = _inject(self, "/x/src/map.rs", "#[component]\nfn Map() -> impl IntoView { view! { <b/> } }")
        self.assertIn(MARK, out)
        self.assertIn("Comprehensive Logging", out)

    def test_plain_rust_does_not(self):
        self.assertNotIn(MARK, _inject(self, "/x/src/lib.rs", "fn add(a: u32) -> u32 { a + 1 }"))

    def test_tsx_gets_rule_and_version_skill(self):
        out = _inject(self, "/x/src/App.tsx", "export const A = () => <div/>;")
        self.assertIn(MARK, out)
        self.assertIn("The version label in a web UI", out)

    def test_markdown_quoting_leptos_does_not(self):
        self.assertNotIn(MARK, _inject(self, "/x/notes.md", "the trigger matches view! { and #[component]"))

    def test_test_file_does_not(self):
        self.assertNotIn(MARK, _inject(self, "/x/tests/App.test.tsx", "it('x', () => {})"))

    def test_rule_names_every_control_and_read_endpoint(self):
        text = (ROOT / "rules" / "web-frontend.md").read_text(encoding="utf-8")
        for token in ("#1450", "the use of every control from the day it ships", "Leptos",
                      "read endpoint returns the usage per control",
                      "is not done", '"*.tsx"'):
            self.assertIn(token, text)


if __name__ == "__main__":
    unittest.main()
