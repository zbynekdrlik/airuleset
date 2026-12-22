"""#1309: the gk review goal requires its own count at 0 and works its own tickets."""
from unittest import TestCase

import goal_registry as gr
# --------------------------------------------------------------------------- #
# #1309 (owner 12.11.2026): gk's review window spent a whole night reporting
# release/hand-off waiters while `core-quals --role review --count` printed 5
# every cycle. The review (B) never required that count to be 0 and nothing
# told the window to WORK its own tickets, so "print the count" was the whole
# obligation. The count is now part of (B) and the window works it each cycle.
# --------------------------------------------------------------------------- #
class TestReviewOwnBacklog1309(TestCase):
    def _review_b(self):
        line = gr.render_goal_line("full", "review")
        start = line.index("BACKLOG EMPTY — gk REVIEW okno")
        end = line.index("REVIEW ROLE —")
        return line, line[start:end]

    def test_review_B_requires_own_count_zero(self):
        _, b = self._review_b()
        self.assertIn("stream-wait --left` printing exactly `I=0 U=0 W=0`", b)   # #1522: its own role's counts

    def test_review_window_works_its_own_tickets_each_cycle(self):
        line, _ = self._review_b()
        self.assertIn("vlastné I tickety (`core-quals --role review --list`) "
                      "pracuj každý cyklus", line)
        self.assertIn("waiter nie je práca", line)
        # review round 2: hand-off SLAs first, dep-wait rows get unblocked
        self.assertIn("po (b)/(c)", line)
        self.assertIn("dep-wait odblokuj či založ", line)
