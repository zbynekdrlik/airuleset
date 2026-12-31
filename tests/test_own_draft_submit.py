"""#501 — recognize the watchdog's OWN previously-swallowed nudge sitting as a
draft in a supervisor pane and FINISH it by SUBMITTING the existing draft in
place, transcript-verified, instead of stashing around it and retyping (which
aborts forever against the persistent swallow that stranded it — the live
cam-box zbynek-4:0.0 incident: `stash-abort 1/5 -> backoff -> give-up`, the
nudge never delivered).

Two new pieces, tested here:
  * `watchdog._own_nudge_submit_prefix` — the STRICT SUBSET of
    `_JANITOR_OWN_PREFIXES` a human PROVABLY never types (`lane-check: ` /
    `bounce-backstop: ` / `gk-request backstop: `), safe to submit on content
    alone. Deliberately EXCLUDES the human-typeable `/goal `/`/compact`.

Plus the lane-guard branching in `goal_lane_occupancy_nudge`: an own-prefix
draft is submitted in place; a FOREIGN draft keeps today's `deliver_with_stash`
behavior BYTE-FOR-BYTE (HARD CONSTRAINT a — the foreign-draft protection is
never weakened).
"""

import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

import watchdog as wd  # noqa: E402
from _goal_arm_helpers import (  # noqa: E402
    DeliverGoalFakeTmux, GOAL_ARMED_CAP,
)

PID = "%9"


# A realistic OWN lane-check nudge (starts with the unambiguous machine prefix
# `lane-check: `) — the exact class the live cam-box draft was. #1096: the
# lane-occupancy nudge DELIVERY is retired, so its text builder is gone; the
# `lane-check: ` prefix is still a recognized own-draft prefix (watchdog/stash.py),
# so a frozen representative draft (> BOX_WIDTH so it wraps) stands in for it.
OWN_LANE = (
    "lane-check: backlog=5 OTVORENÝCH tiketov — dispatchni len naozaj workable "
    "lány PARALELNE (isolation:\"worktree\" autopilot-worker, run_in_background), "
    "refill vrátený slot po jeho návrate, integruj SÉRIOVO pod integračným "
    "mutexom; ustúp len na reálny resource signál. PRIORITU ani POČET lán "
    "NEURČUJE tento nudge — platí priorita dohodnutá v tejto session (#993)."
)
OWN_BOUNCE = wd.BOUNCE_NUDGE % ("#12, #13", "camera-box")
OWN_GKREQ = wd.GKREQ_NUDGE % ("#40", "odoo-erp")


# --------------------------------------------------------------------------- #
# 1. `_own_nudge_submit_prefix` — the recognition fingerprint.
# --------------------------------------------------------------------------- #

class OwnNudgeSubmitPrefix(unittest.TestCase):
    def test_matches_the_three_unambiguous_machine_prefixes(self):
        # #726: GOAL_LANE_UNDERSAT_NUDGE_TEXT was retired; OWN_LANE
        # (GOAL_LANE_NUDGE_TEXT) already exercises the "lane-check: " prefix.
        self.assertEqual(wd._own_nudge_submit_prefix(OWN_LANE), "lane-check: ")
        self.assertEqual(wd._own_nudge_submit_prefix(OWN_BOUNCE),
                         "bounce-backstop: ")
        self.assertEqual(wd._own_nudge_submit_prefix(OWN_GKREQ),
                         "gk-request backstop: ")

    def test_excludes_the_human_typeable_slash_prefixes(self):
        # `/goal `/`/compact` ARE members of `_JANITOR_OWN_PREFIXES` but a human
        # composes them via the documented manual flows — content is NOT proof
        # of ownership, so they must NEVER be auto-submitted on content alone.
        self.assertIsNone(wd._own_nudge_submit_prefix("/goal do X until done"))
        self.assertIsNone(wd._own_nudge_submit_prefix("/compact"))

    def test_returns_none_for_a_foreign_draft(self):
        self.assertIsNone(wd._own_nudge_submit_prefix("rozpisany user draft"))
        self.assertIsNone(wd._own_nudge_submit_prefix(""))
        self.assertIsNone(wd._own_nudge_submit_prefix(None))

    def test_submit_set_is_a_strict_subset_of_the_janitor_prefixes(self):
        # Every submit-safe prefix is a recognized OWN payload; the two
        # human-typeable ones are deliberately absent from the submit set.
        for p in wd._OWN_NUDGE_SUBMIT_PREFIXES:
            self.assertIn(p, wd._JANITOR_OWN_PREFIXES, p)
        self.assertNotIn("/goal ", wd._OWN_NUDGE_SUBMIT_PREFIXES)
        self.assertNotIn("/compact", wd._OWN_NUDGE_SUBMIT_PREFIXES)


# --------------------------------------------------------------------------- #
# 2b. #806 caller-proven mode — a PLAIN-TEXT own draft (e.g. job 7's stranded
#     Discord reply) whose ownership the CALLER already proved (head+tail exact
#     match via `_box_holds_our_own_text`), so the machine-prefix gate is
#     satisfied by that proof. The default (caller_proven_own=False) stays
#     prefix-gated, byte-for-byte. Same caller-proven shape `submit_own_goal_
#     verified` (#566) uses, but plain text -> transcript-confirmed here.
# --------------------------------------------------------------------------- #


# --------------------------------------------------------------------------- #
# 3. lane-guard branching — own-prefix draft submitted in place; a foreign
#    draft keeps today's deliver_with_stash behavior byte-for-byte.
# --------------------------------------------------------------------------- #


# --------------------------------------------------------------------------- #
# 4. WRAPPED-render coverage (#501 adversarial review CRITICAL). Every real own
#    nudge is 289-720 chars and WRAPS at a live pane width, so its prefix sits
#    on the box HEAD row and is ABSENT from the tail. The unwrapped fake in the
#    classes above is a state that CANNOT occur for a real nudge — recognition
#    MUST read the head (`_input_box_head_text`), never the tail. These drive
#    the production (wrapped) shape end to end.
# --------------------------------------------------------------------------- #

BOX_WIDTH = 176


def _wrapped(initial_box, tpath=None, enters_swallowed=0):
    return DeliverGoalFakeTmux([(PID, "claude", "/x", "111")], GOAL_ARMED_CAP,
                               model_type=True, transcript_path=tpath,
                               enters_swallowed=enters_swallowed,
                               initial_box=initial_box, wrap_width=BOX_WIDTH)


class WrappedOwnDraftRecognition(unittest.TestCase):
    def test_recognition_reads_the_HEAD_of_a_wrapped_box_not_the_tail(self):
        for payload, pfx in ((OWN_LANE, "lane-check: "),
                             (OWN_BOUNCE, "bounce-backstop: "),
                             (OWN_GKREQ, "gk-request backstop: ")):
            tmux = _wrapped(payload)
            cap = tmux._render()
            # the box GENUINELY wraps (head != tail)
            self.assertIs(wd._find_input_box(cap)[2], True, payload[:20])
            head = wd._input_box_head_text(cap)
            tail = wd._input_line_text(cap)
            self.assertTrue(head.startswith(pfx), (pfx, head[:40]))
            self.assertFalse(tail.startswith(pfx), (pfx, tail[:40]))
            # the fingerprint fires on the HEAD, is None on the TAIL — the
            # exact bug the reviewers found (keying on the tail = dead branch)
            self.assertEqual(wd._own_nudge_submit_prefix(head), pfx)
            self.assertIsNone(wd._own_nudge_submit_prefix(tail))


if __name__ == "__main__":
    unittest.main()
