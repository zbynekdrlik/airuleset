"""#1461 — the /goal, /loop and multi-agent-surface detail left the always-on
claude-code-tooling module for a situational companion.

The companion `skills/claude-code-tooling-deep/DEEP.md` is injected by
`hooks/inject-situational-rule.sh` when a prompt names /goal, /loop, Agent view
or agent teams, or a Bash command runs `claude agents` / `claude --bg`. These
tests drive the REAL hook and lock where each piece of text lives.

Accepted residual: a pasted autopilot `/goal STOP CONDITIONS` line also fires
the 21 KB statusline DEEP-2 companion, which fills the per-call budget, so this
companion defers to the next matching prompt. The rule that line needs (the
evaluator reads only the transcript; print the proof every cycle) stays in the
always-on module, which `test_module_keeps_the_operative_goal_rule` locks.
"""

import json
import re
import subprocess
import uuid
from pathlib import Path
from unittest import TestCase, main

from _hook_state_cleanup import hermetic_hook_env  # noqa: E402  (#1046 hermetic HOME)

ROOT = Path(__file__).resolve().parent.parent
HOOK = ROOT / "hooks" / "inject-situational-rule.sh"
DEEP = "skills/claude-code-tooling-deep/DEEP.md"
MODULE = "modules/core/claude-code-tooling.md"


def read(rel):
    return (ROOT / rel).read_text(encoding="utf-8")


class _Drive(TestCase):
    def _run(self, payload):
        env = hermetic_hook_env(self)
        r = subprocess.run(["bash", str(HOOK)], input=json.dumps(payload),
                           capture_output=True, text=True, env=env, cwd=str(ROOT))
        self.assertEqual(r.returncode, 0, r.stderr)
        out = r.stdout.strip()
        return json.loads(out)["hookSpecificOutput"]["additionalContext"] if out else ""

    def prompt(self, text):
        return self._run({"session_id": str(uuid.uuid4()),
                          "hook_event_name": "UserPromptSubmit", "prompt": text})

    def bash(self, command):
        return self._run({"session_id": str(uuid.uuid4()), "tool_name": "Bash",
                          "tool_input": {"command": command}})


class TestTriggers(_Drive):
    def test_goal_and_loop_prompts_inject_the_companion(self):
        for text in ("nastav mi /goal: CI zelené a PR mergeable",
                     "/goal all tests pass or stop after 20 turns",
                     "zapni /loop 5m skontroluj deploy",
                     "how do agent teams differ from the Agent view?"):
            self.assertIn('file="%s"' % DEEP, self.prompt(text), text)

    def test_paths_and_plain_words_do_not_inject(self):
        for text in ("please fix src/goal/parse.rs", "the tests/loop.py file fails",
                     "our goal is a green CI", "loop over the rows"):
            self.assertNotIn(DEEP, self.prompt(text), text)

    def test_bash_claude_agents_injects_and_a_path_does_not(self):
        self.assertIn('file="%s"' % DEEP, self.bash("claude agents --json"))
        self.assertIn('file="%s"' % DEEP, self.bash("cd x && claude --bg 'fix ci'"))
        for cmd in ("ls ~/.claude/agents", "cat ~/.claude/agents/autopilot-worker.md",
                    "my-claude agents"):
            self.assertNotIn(DEEP, self.bash(cmd), cmd)


class TestContentMoved(TestCase):
    MOVED = ("**Transcript-provable**", "**Gate-complete**", "**Bounded (one-off goals ONLY)**",
             "**Evidence-surfaced**", "session-scoped Stop hook", "**In-session subagents**",
             "**Agent view**", "**Agent teams**", "`/loop` (v2.1.72+)")

    def test_companion_carries_the_moved_text(self):
        deep = read(DEEP)
        for phrase in self.MOVED:
            self.assertIn(phrase, deep, phrase)

    def test_module_no_longer_carries_it(self):
        mod = read(MODULE)
        for phrase in self.MOVED + ("Auto Mode",):
            self.assertNotIn(phrase, mod, phrase)
        self.assertIn(DEEP, mod)

    def test_module_keeps_the_operative_goal_rule(self):
        mod = read(MODULE)
        self.assertIn("transcript-only evaluator", mod)
        self.assertIn("each cycle prints its proof", mod)
        self.assertIn("never for ambiguous scope or a destructive step", mod)
        self.assertIn("`/autopilot` skill", mod)

    def test_retired_auto_mode_is_archived_not_lost(self):
        hist = read(".claude/rules-reference/claude-code-tooling-history.md")
        self.assertIn("#### Auto Mode (Shift+Tab in CLI)", hist)
        self.assertIn("--dangerously-skip-permissions", hist)

    def test_companion_fits_the_per_body_cap(self):
        hook = HOOK.read_text(encoding="utf-8")
        cap = int(re.search(r"^MAX_BODY\s*=\s*(\d+)", hook, re.M).group(1))
        body = re.sub(r"\A---\n.*?\n---\n", "", read(DEEP), flags=re.S).strip()
        self.assertLess(len(body), cap)


if __name__ == "__main__":
    main()
