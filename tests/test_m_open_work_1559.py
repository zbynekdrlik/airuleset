"""#1559 (24.12.2026): dfb showed I 0 while its one ticket had 15 open lines: a first commit on dev that named it
made it M (merged, waits for the release), and an armed goal takes I=0 U=0 W=0 for the end. An open `- [ ]` line or
an epic keeps a ticket out of C since #1435; now also out of M. A ticket with every line ticked stays M (#1112)."""
import json
import sys
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import cli_ticket_facts as f  # noqa: E402
import cli_ticket_state as ts  # noqa: E402
from ticket_facts_testlib import _graphql, _row  # noqa: E402

BODIES = {
    1: ("Choose how to remove live feedback", "- [x] stage 1\n- [ ] Stage 2: train the first network"),
    2: ("The mixer's engine", "- [x] all of it"),
    3: ("EPIC: the video path", "no list yet"),
    4: ("A fix that is live", "- [ ] the second half"),
}


def _gh(seen, broken=False):
    def run(args):
        q = " ".join(args)
        seen.append(q)
        if "stateReason" not in q:
            return json.dumps(_graphql())
        if broken:
            return ""
        return json.dumps({"data": {"repository": {
            "i%d" % n: {"stateReason": None, "title": t, "body": b} for n, (t, b) in BODIES.items() if "i%d:" % n in q}}})
    return run


class OpenLinesKeepATicketOutOfM(unittest.TestCase):
    BOX = ts.Box()

    def _refresh(self, home, merged=(1, 2, 3), broken=False, now=None, released=None):
        self.seen = []
        return f.refresh("/repo", "o/r", set(BODIES), merged=frozenset(merged), home=home, now=now,
                         gh_fn=_gh(self.seen, broken), deploy_fn=lambda r, s: None,
                         released_fn=lambda *a: dict(released or {}))

    def _bucket(self, facts, n, *labels, box=None):
        return ts.classify(_row(n, *labels), facts.of(n), box or self.BOX)

    def test_a_merged_ticket_with_open_lines_is_work(self):
        with TemporaryDirectory() as home:
            facts = self._refresh(home)
            for n, why in ((1, "open checklist line"), (3, "epic")):
                bucket, reason = self._bucket(facts, n, "enhancement")
                self.assertEqual(bucket, "I", n)
                self.assertIn(why, reason)
                self.assertIn("1559", reason)
            self.assertEqual(self._bucket(facts, 2, "enhancement")[0], "M")      # every line ticked: only the cut is missing
            buckets = ts.bucketize({n: _row(n, "enhancement") for n in (1, 2, 3)}, facts, self.BOX)
            self.assertEqual((sorted(buckets["I"]), sorted(buckets["M"])), ([1, 3], [2]))

    def test_on_main_and_not_on_prod_is_the_same(self):
        facts = ts.TicketFacts(on_main={1: ts.PENDING, 2: ts.PENDING}, open_work={1: "open checklist line"})
        self.assertEqual([self._bucket(facts, n)[0] for n in (1, 2)], ["I", "M"])

    def test_a_docs_change_does_not_hide_a_live_fix_with_open_lines(self):
        facts = ts.TicketFacts(on_main={4: ts.RELEASED}, merged_docs=frozenset({4}), open_work={4: "open checklist line"})
        bucket, reason = self._bucket(facts, 4)
        self.assertEqual(bucket, "I")
        self.assertIn("work remains", reason)

    def test_the_other_places_keep_their_ticket(self):
        """Parked, handed over, in CI or returned: open lines change none of them."""
        facts = ts.TicketFacts(merged=frozenset({1}), open_work={1: "open checklist line"})
        self.assertEqual(self._bucket(facts, 1, "ops-wait")[0], "W")
        self.assertEqual(self._bucket(facts, 1, "needs-decision")[0], "U")
        self.assertIn("prio:bounce", self._bucket(facts, 1, "prio:bounce")[1])
        slice_ = ts.Box(own_stream="david1")
        handed = ts.TicketFacts(merged=frozenset({1}), open_work={1: "open checklist line"}, handed={1: True})
        self.assertEqual(self._bucket(handed, 1, "stream:david1", box=slice_)[0], "gk")
        in_ci = ts.TicketFacts(merged=frozenset({1}), open_work={1: "open checklist line"}, pipeline=frozenset({1}))
        self.assertEqual(self._bucket(in_ci, 1)[0], "P")

    def test_one_call_reads_the_live_and_the_merged_ones(self):
        with TemporaryDirectory() as home:
            facts = self._refresh(home, released={4: ["abc4"]})
            asked = [q for q in self.seen if "stateReason" in q]
            self.assertEqual(len(asked), 1)
            for n in BODIES:
                self.assertIn("issue(number:%d){stateReason title body}" % n, asked[0])
            self.assertEqual(self._bucket(facts, 4)[0], "I")
            self.assertEqual(sorted(facts.rot), [])

    def test_no_merged_and_no_live_ticket_costs_no_call(self):
        with TemporaryDirectory() as home:
            self._refresh(home, merged=())
            self.assertEqual([q for q in self.seen if "stateReason" in q], [])

    def test_the_cache_carries_it(self):
        with TemporaryDirectory() as home:
            now = time.time()
            self._refresh(home, now=now)
            for age in (0, 300, 3600):                  # an hour idle: the PR facts are too old by then, the lines are not
                with self.subTest(age=age):
                    facts = f.load("/repo", merged=frozenset({1, 2, 3}), home=home, now=now + age)
                    self.assertEqual([self._bucket(facts, n)[0] for n in (1, 2, 3)], ["I", "M", "I"])
            old = f.load("/repo", merged=frozenset({1}), home=home, now=now + 5 * 3600)
            self.assertEqual(self._bucket(old, 1)[0], "M")       # unknown again

    def test_a_read_that_fails_keeps_the_last_answer(self):
        """One failed call must not make I 0 for two minutes; a live fix is still never called done on it."""
        with TemporaryDirectory() as home:
            now = time.time()
            self._refresh(home, now=now, released={4: ["abc4"]})
            facts = self._refresh(home, now=now + 120, broken=True, released={4: ["abc4"]})
            self.assertEqual([self._bucket(facts, n)[0] for n in (1, 2, 3)], ["I", "M", "I"])
            self.assertEqual(self._bucket(facts, 4)[0], "I")
            again = f.load("/repo", merged=frozenset({1, 2, 3}), home=home, now=now + 130)
            self.assertEqual([self._bucket(again, n)[0] for n in (1, 2, 3)], ["I", "M", "I"])
            facts = self._refresh(home, now=now + 240)
            self.assertEqual(self._bucket(facts, 1)[0], "I")

    def test_a_ticked_ticket_goes_to_m_with_the_next_read(self):
        with TemporaryDirectory() as home:
            now = time.time()
            self._refresh(home, now=now)
            keep, BODIES[1] = BODIES[1], ("Choose how to remove live feedback", "- [x] stage 1\n- [x] Stage 2")
            try:
                self.assertEqual(self._bucket(self._refresh(home, now=now + 120), 1)[0], "M")
            finally:
                BODIES[1] = keep


if __name__ == "__main__":
    unittest.main()
