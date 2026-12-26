"""Autopilot default without dialogs (#52, 2026-07-25).

User directive: "chcel by som aby by default autopilot rovno pracoval a daval
goal a nepytal sa co skipnut co uzavriet etc ... chcem vzdy smerovat k nula
ticketov." The default `/autopilot` invocation must ask ZERO start-of-run
questions: preflight -> banner -> print the /goal line -> stop, respecting
existing `autopilot-skip` labels silently. The full interactive picker flow
(Step 1b skip-review/add-skip, Step 1c close-obsolete) moves behind a new
`dialog` argument.
"""

from pathlib import Path
from unittest import TestCase, main

ROOT = Path(__file__).resolve().parent.parent
SKILL = ROOT / "skills" / "autopilot" / "SKILL.md"
START_DIALOG = ROOT / "skills" / "autopilot" / "references" / "start-dialog.md"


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


class TestDialogArgumentLeadsToBothPickers(TestCase):
    def test_the_skill_branches_on_the_argument(self):
        t = read(SKILL)
        self.assertIn("With `dialog`, do Step 1b and 1c first", t)
        self.assertIn("`references/start-dialog.md`", t)

    def test_both_pickers_are_described(self):
        t = read(START_DIALOG)
        self.assertIn("## Step 1b", t)
        self.assertIn("## Step 1c", t)


if __name__ == "__main__":
    main()
