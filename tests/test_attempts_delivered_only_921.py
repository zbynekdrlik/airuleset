"""#921 RESIDUAL — *_attempts counters must record ONLY after verified
keystroke delivery, not at decision/request time.

(#1324 retired the auth-rearm / goal-sweep re-arm attempt caps together with
every automatic arm origin; the idle-only riders and the stash-abort livelock
counter below remain.)
"""

import unittest
from pathlib import Path

import sys
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from watchdog import goal                                # noqa: E402



class TestRidersIdleOnly1023(unittest.TestCase):
    """#1023: the #921 aged busy-waiting OVERRIDE is REMOVED — every rider gates
    on the plain `_pane_busy_waiting` (busy ⇒ defer), NEVER the age-bounded
    `_busy_waiting_with_age` (which typed into a long-busy pane)."""

    def _src(self, module_name, fn_name):
        import importlib
        import inspect
        mod = importlib.import_module("watchdog." + module_name)
        return inspect.getsource(getattr(mod, fn_name))

    def test_riders_use_plain_pane_busy_waiting(self):
        for module_name, fn_name in (
                ("queue_arrival_recheck", "goal_queue_arrival_recheck"),
                ("u_freshness", "goal_u_freshness_recheck"),
                ("release_gap", "goal_release_gap_recheck"),
                ("ops_wait_recheck", "goal_ops_wait_recheck")):
            src = self._src(module_name, fn_name)
            self.assertIn("_pane_busy_waiting(", src,
                          "%s must gate on the plain _pane_busy_waiting" % module_name)
            self.assertNotIn("_busy_waiting_with_age", src,
                             "%s must NOT use the removed aged override" % module_name)

    def test_aged_override_fully_removed(self):
        from watchdog import ops_wait_recheck
        self.assertFalse(hasattr(ops_wait_recheck, "_busy_waiting_with_age"))
        self.assertFalse(hasattr(ops_wait_recheck, "BUSY_WAITING_AGE_BOUND_S"))


class TestStashAbortLivelock(unittest.TestCase):
    """#921 residual item 3: the foreign-slot stash-abort livelock —
    counter exceeds cap, drop+re-create ping-pong, no escalation."""

    def test_abort_counter_preserved_across_request_expiry(self):
        """When a goal request expires (terminal) after N slot-occupied
        aborts, the abort counter must NOT be reset to 0 — the next
        request must inherit the accumulated count so the escalation
        threshold is reachable across request lifetimes."""
        import inspect
        src = inspect.getsource(goal.goal_sweep)
        # Find the terminal-word pop: `aborts.pop(sid, None)` inside the
        # `if word in _GOAL_TERMINAL_WORDS:` block.
        # After the fix, the pop should be conditioned — NOT popping
        # when the sid has accumulated slot-occupied aborts.
        lines = src.split("\n")
        # Find the TERMINAL_WORDS block
        terminal_idx = None
        for i, ln in enumerate(lines):
            if "_GOAL_TERMINAL_WORDS" in ln and "if word in" in ln:
                terminal_idx = i
                break
        self.assertIsNotNone(terminal_idx)
        # The pop should be conditioned, not unconditional.
        # After the fix: only pop aborts on "sent", not on all terminal words.
        # We check that aborts.pop is NOT in the generic terminal block,
        # but only in the "sent" branch.
        terminal_block = "\n".join(lines[terminal_idx:terminal_idx + 5])
        self.assertNotIn("aborts.pop(sid",
                         terminal_block,
                         "aborts.pop must NOT be in the generic terminal-word "
                         "block — only in the 'sent' branch (preserve abort "
                         "history across request lifetimes)")

    def test_escalation_threshold_exists(self):
        """A GOAL_STASH_ABORT_ESCALATION constant must exist, larger than
        GOAL_STASH_ABORT_LIVELOCK, to bound the foreign-slot livelock."""
        self.assertTrue(hasattr(goal, "GOAL_STASH_ABORT_ESCALATION"),
                        "GOAL_STASH_ABORT_ESCALATION constant must exist")
        self.assertGreater(goal.GOAL_STASH_ABORT_ESCALATION,
                           goal.GOAL_STASH_ABORT_LIVELOCK,
                           "escalation must be > the livelock threshold")


if __name__ == "__main__":
    unittest.main()
