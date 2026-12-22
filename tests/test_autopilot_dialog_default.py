"""Autopilot default without dialogs (#52, 2026-07-25).

User directive: "chcel by som aby by default autopilot rovno pracoval a daval
goal a nepytal sa co skipnut co uzavriet etc ... chcem vzdy smerovat k nula
ticketov." The default `/autopilot` invocation must ask ZERO start-of-run
questions: preflight -> banner -> print the /goal line -> stop, respecting
existing `autopilot-skip` labels silently. The full interactive picker flow
(Step 1b skip-review/add-skip, Step 1c close-obsolete) moves behind a new
`dialog` argument, and a thin alias skill `autopilot-dialog` makes the literal
`/autopilot-dialog` command work too.
"""

import sys
from pathlib import Path
from unittest import TestCase, main

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import airuleset

ROOT = Path(__file__).resolve().parent.parent
SKILL = ROOT / "skills" / "autopilot" / "SKILL.md"
ALIAS = ROOT / "skills" / "autopilot-dialog" / "SKILL.md"


def read(p):
    return p.read_text(encoding="utf-8")


class TestUsageArgumentUpdated(TestCase):
    def test_argument_hint_includes_dialog(self):
        t = read(SKILL)
        self.assertIn('argument-hint: "[status] [manual] [dialog]"', t)

    def test_description_states_default_is_zero_questions(self):
        t = read(SKILL)
        desc_line = next(ln for ln in t.splitlines()
                          if ln.startswith("description:"))
        self.assertIn("DEFAULT (no dialog arg) = zero questions at start", desc_line)
        self.assertIn("dialog = run the interactive start-of-run flow", desc_line)

    def test_usage_bullets_document_dialog_arg(self):
        t = read(SKILL)
        self.assertIn("`/autopilot [status] [manual] [dialog]`", t)
        self.assertIn("default: ZERO questions at start", t)
        self.assertIn("`dialog`", t)


class TestAutopilotDialogAliasSkill(TestCase):
    def test_alias_skill_exists_and_registered(self):
        self.assertTrue(ALIAS.exists())
        self.assertIn("autopilot-dialog", airuleset.SKILL_NAMES)

    def test_alias_skill_invokes_autopilot_with_dialog(self):
        t = read(ALIAS)
        self.assertIn("/autopilot dialog", t)
        self.assertIn("Step 1b", t)
        self.assertIn("Step 1c", t)

    def test_alias_skill_frontmatter_is_user_invocable(self):
        t = read(ALIAS)
        self.assertIn("name: autopilot-dialog", t)
        self.assertIn("user-invocable: true", t)

    def test_alias_unrestricted_same_boxes_as_autopilot(self):
        # autopilot itself carries no maintainer/full-authority scoping — the
        # alias must not either, or /autopilot-dialog would silently vanish
        # on exactly the boxes that also have plain /autopilot.
        self.assertNotIn("autopilot-dialog", airuleset.SKILLS_MAINTAINER_ONLY)
        self.assertNotIn("autopilot-dialog", airuleset.SKILLS_FULL_AUTHORITY_ONLY)
        for user in ("newlevel", "gatekeeper", "david", "marek", "montalu"):
            names = airuleset.skill_names_for_user(user)
            self.assertIn("autopilot", names, user)
            self.assertIn("autopilot-dialog", names, user)


class TestValidateCoversNewSkill(TestCase):
    def test_skill_names_list_resolves_to_a_real_file(self):
        self.assertIn("autopilot-dialog", airuleset.SKILL_NAMES)
        p = ROOT / "skills" / "autopilot-dialog" / "SKILL.md"
        self.assertTrue(p.exists())


if __name__ == "__main__":
    main()
