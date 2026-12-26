"""The owner is asked only what the owner alone can know.

An obstacle in something Claude designed itself is Claude's to solve, and a
question whose answer the rules already give is not asked.
"""

from pathlib import Path
from unittest import TestCase, main

ROOT = Path(__file__).resolve().parent.parent


class TestWhoDecides(TestCase):
    def setUp(self):
        self.t = (ROOT / "modules/core/ask-before-assuming.md").read_text(
            encoding="utf-8")

    def test_the_owner_is_asked_what_changes_the_result(self):
        self.assertIn("Ask when the answer changes what gets built and only "
                      "the owner can know it", self.t)

    def test_how_to_implement_is_not_a_question(self):
        self.assertIn("Decide yourself when a sensible default exists or the "
                      "question is about how to implement", self.t)

    def test_settled_answers_are_not_asked_again(self):
        self.assertIn("is already settled by these rules", self.t)


if __name__ == "__main__":
    main()
