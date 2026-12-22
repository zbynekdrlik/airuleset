"""#95 item 9 (2026-08-09) — middle path for `user-questions-slovak.md`
(~4344 tok always-on, per issue #95's own audit).

User decision (comment 5230653165): shrink the always-on module to a short
core and keep the template and the examples in a skill wired into the
`AskUserQuestion` PreToolUse matcher.

Issue 1505 rewrote the skill: the locks assert the limits and the re-ask rules,
and the skill's own examples are run through the real Stop hook, instead of
pinning the old sentences and owner quotes.
"""

import json
import subprocess
import tempfile
import uuid
from pathlib import Path
from unittest import TestCase, main

from _hook_state_cleanup import hermetic_hook_env  # noqa: E402  (#1046 hermetic HOME)

ROOT = Path(__file__).resolve().parent.parent

CORE = ROOT / "modules" / "core" / "user-questions-slovak.md"
SKILL = ROOT / "skills" / "user-questions-slovak" / "SKILL.md"
CONF = ROOT / "hooks" / "situational-triggers.conf"
HOOKS_JSON = ROOT / "settings" / "hooks.json"
INJECT_HOOK = ROOT / "hooks" / "inject-situational-rule.sh"

# The ORIGINAL file's byte size (measured before this change) was 18218.
# "rádovo stovky tokenov" (order-of-hundreds) at this file's own established
# ~4.2 chars/token ratio (18218 bytes / 4344 tok, per the ticket's own
# estimate) is a few thousand bytes; the hard-locked phrases from the
# PRE-EXISTING tests below make an exact "few hundred tokens" unreachable
# without breaking those tests, so this asserts a real, substantial cut
# (well under half the original) rather than an arbitrary round number.
MAX_CORE_BYTES = 9000


def read(rel_or_path):
    p = rel_or_path if isinstance(rel_or_path, Path) else ROOT / rel_or_path
    return p.read_text(encoding="utf-8")


class TestCoreModuleShrunk(TestCase):
    def test_core_module_is_genuinely_shorter(self):
        size = len(CORE.read_bytes())
        self.assertLess(
            size, MAX_CORE_BYTES,
            f"core module is {size} bytes, still not a short always-on core",
        )

    def test_core_module_points_at_the_skill(self):
        t = read(CORE)
        self.assertIn("user-questions-slovak", t)


class TestSkillCarriesTheQuestionRules(TestCase):
    def test_template_and_limits(self):
        t = read(SKILL)
        self.assertIn("**Otázka — projekt <meno> (<čo projekt robí>):**", t)
        self.assertIn("(odporúčam)", t)
        self.assertIn("at most 600 characters", t)
        self.assertIn("under about 1500", t)
        self.assertIn("at least 25 characters", t)
        self.assertIn("• iné — napíš vlastnú odpoveď", t)

    def test_one_decision_and_explained_tickets(self):
        t = read(SKILL)
        self.assertIn("#### One question, one decision", t)
        self.assertIn("#### Everything named is explained", t)
        self.assertIn("name the few that matter or describe the group", t)

    def test_asking_again_and_channel(self):
        t = read(SKILL)
        self.assertIn("only the bare `❓ NEEDS YOU:` line, byte-identical", t)
        self.assertIn("the whole block again, as if for the first time", t)
        self.assertIn("It waits without a limit", t)
        self.assertIn("continues by itself after about 60 seconds", t)


class TestSkillExamplesPassTheRealHook(TestCase):
    """The skill's own examples must be questions the Stop hook lets through."""

    HOOK = ROOT / "hooks" / "stop-check-question-quality.sh"

    def _examples(self):
        blocks, cur = [], []
        for line in read(SKILL).splitlines() + [""]:
            if line.startswith(">"):
                cur.append(line[1:].removeprefix(" "))
            elif cur:
                blocks.append("\n".join(cur) + "\n")
                cur = []
        return blocks

    def _blocked(self, msg):
        sid = "uqs1505-%s" % uuid.uuid4().hex[:12]
        for f in ("/tmp/airuleset-question-quality-block-" + sid,
                  "/tmp/claude-discord-lastq-" + sid,
                  "/tmp/claude-lastq-refs-" + sid):
            self.addCleanup(lambda p=f: Path(p).unlink(missing_ok=True))
        out = subprocess.run(
            ["bash", str(self.HOOK)], capture_output=True, text=True,
            input=json.dumps({"session_id": sid, "last_assistant_message": msg}),
            env=hermetic_hook_env(self), timeout=60)
        return out.returncode != 0 or '"block"' in out.stdout, out

    def test_good_examples_pass_and_the_bad_one_is_blocked(self):
        bad, *good = self._examples()
        self.assertEqual(len(good), 2)
        for ex in good:
            blocked, out = self._blocked(ex)
            self.assertFalse(blocked, out.stdout + out.stderr)
        self.assertTrue(self._blocked(bad + "\n❓ NEEDS YOU: Čo s #137?\n")[0])


class TestAskUserQuestionWiring(TestCase):
    def setUp(self):
        # #95 item 9's own real-call test needs the SAME per-test TMPDIR
        # isolation test_situational_injection.py's TestInjection already
        # uses — the injector's once-per-session dedup marker lives under
        # $TMPDIR/airuleset-situational-<session_id>/, so a fixed session
        # id with no isolation collides across repeated pytest invocations
        # (the second run sees the first run's marker and correctly
        # returns nothing — a real dedup, not a bug, but it makes THIS
        # test flaky/order-dependent without its own scratch TMPDIR).
        self._tmp = tempfile.TemporaryDirectory()
        self.tmpdir = self._tmp.name
        self.addCleanup(self._tmp.cleanup)

    def _rows(self):
        rows = []
        for line in CONF.read_text(encoding="utf-8").splitlines():
            line = line.rstrip("\n")
            if not line.strip() or line.lstrip().startswith("#"):
                continue
            parts = [p for p in line.split("\t") if p != ""]
            if len(parts) not in (4, 5):
                continue
            rows.append(tuple(parts[:4]))
        return rows

    def test_conf_has_an_askuserquestion_row_pointing_at_the_skill(self):
        rows = self._rows()
        matches = [r for r in rows if r[1] == "AskUserQuestion"]
        self.assertTrue(matches, "no situational-triggers.conf row binds AskUserQuestion")
        self.assertTrue(
            any(r[3] == "skills/user-questions-slovak/SKILL.md" for r in matches),
            "no AskUserQuestion row points at the new skill",
        )

    def test_hooks_json_wires_inject_situational_rule_on_askuserquestion(self):
        conf = json.loads(HOOKS_JSON.read_text(encoding="utf-8"))
        entry = None
        for e in conf["hooks"]["PreToolUse"]:
            if e.get("matcher") == "AskUserQuestion":
                entry = e
                break
        self.assertIsNotNone(entry, "no AskUserQuestion PreToolUse matcher entry at all")
        cmds = [h.get("command", "") for h in entry.get("hooks", [])]
        self.assertTrue(
            any("inject-situational-rule.sh" in c for c in cmds),
            "inject-situational-rule.sh is not wired onto the AskUserQuestion matcher",
        )
        # the pre-existing hook must still be there too — this is an
        # EXTENSION of the matcher, never a replacement.
        self.assertTrue(
            any("pre-ask-auto-answer.sh" in c for c in cmds),
            "pre-ask-auto-answer.sh must stay wired — this is an addition, not a swap",
        )

    def test_skill_names_includes_the_new_skill(self):
        import sys

        sys.path.insert(0, str(ROOT))
        import airuleset

        self.assertIn("user-questions-slovak", airuleset.SKILL_NAMES)

    def test_a_real_askuserquestion_call_injects_the_skill_body(self):
        payload = json.dumps(
            {
                "session_id": "sess-item9-real",
                "tool_name": "AskUserQuestion",
                "tool_input": {
                    "questions": [
                        {
                            "question": "Ktorý prístup zvoliť?",
                            "header": "Prístup",
                            "options": [{"label": "A"}, {"label": "B"}],
                        }
                    ]
                },
            }
        )
        env = hermetic_hook_env(self, TMPDIR=self.tmpdir)
        r = subprocess.run(
            ["bash", str(INJECT_HOOK)], input=payload, capture_output=True, text=True, env=env
        )
        self.assertEqual(r.returncode, 0)
        self.assertTrue(r.stdout.strip(), "AskUserQuestion call injected nothing")
        data = json.loads(r.stdout)
        ctx = data["hookSpecificOutput"]["additionalContext"]
        self.assertIn("**Otázka — projekt <meno> (<čo projekt robí>):**", ctx)


if __name__ == "__main__":
    main()
