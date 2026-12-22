"""#215 -- two attestation gaps in the worker prompt chain.

(1) `plan-check` was entirely absent from `agents/autopilot-worker.md` while
the SUPERVISOR's own Stop gate (`stop-check-prose-violations.sh`) hard-
requires the completion report to assert `✅ /plan-check: N/N fulfilled`
-- the supervisor was mechanically forced to attest to a check no worker was
ever told to run. Fix: a `plan:` evidence-block field (a per-issue
self-audit) the supervisor's line now genuinely relays.

(2) `agents/autopilot-worker.md` claimed playbook-review is "enforced by the
Stop gate `stop-check-playbook-review.sh`" -- that hook is registered under
`Stop` only (`settings/hooks.json`), and `Stop` never fires for a dispatched
subagent (`SubagentStop` does), so the claim was structurally false for the
exact surface it was written on. Fix: state honestly where the check fires
(the SUPERVISOR's stop, after relay) and what the worker's real obligation
is (running the Skill call, populating the line).

This file locks the doc fix; #216 locks the GENERAL reachability guarantee
this bug is one instance of.
"""
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WORKER_MD = ROOT / "agents" / "autopilot-worker.md"


class TestPlaybookEnforcementClaimIsHonest(unittest.TestCase):

    def setUp(self):
        self.text = WORKER_MD.read_text(encoding="utf-8")

    def test_the_false_claim_wording_is_gone(self):
        # The OLD, false claim: playbook-review is "enforced by the Stop
        # gate `stop-check-playbook-review.sh`" -- written as if that hook
        # checks the WORKER's own turn. It does not: Stop never fires for a
        # subagent. This exact phrase must not appear any more.
        self.assertNotIn(
            "MUST carry the `\U0001F4D4 Playbook:` line (enforced by the "
            "Stop gate `stop-check-playbook-review.sh`)", self.text)



if __name__ == "__main__":
    unittest.main()
