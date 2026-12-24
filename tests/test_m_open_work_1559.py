"""#1559 (24.12.2026): dfb showed I 0 while its one ticket had 15 open lines: a first commit on dev that named it
made it M (merged, waits for the release), and an armed goal takes I=0 U=0 W=0 for the end. An open `- [ ]` line or
an epic keeps a ticket out of C since #1435; now also out of M. A ticket with every line ticked stays M (#1112)."""
import contextlib
import io
import json
import sys
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import cli_quals_cmd  # noqa: E402
import cli_stream_wait as sw  # noqa: E402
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
        self.assertIn("merged, but prio:bounce", self._bucket(facts, 1, "prio:bounce")[1])
        slice_ = ts.Box(own_stream="david1")
        handed = ts.TicketFacts(merged=frozenset({1}), open_work={1: "open checklist line"}, handed={1: True})
        self.assertEqual(self._bucket(handed, 1, "stream:david1", box=slice_)[0], "gk")
        in_ci = ts.TicketFacts(merged=frozenset({1}), open_work={1: "open checklist line"}, pipeline=frozenset({1}))
        self.assertEqual(self._bucket(in_ci, 1)[0], "P")

    def test_another_streams_ticket_is_not_work_of_this_box(self):
        """Its open lines are that stream's; here it waits for the release as before, and the waiter may wait."""
        facts = ts.TicketFacts(merged=frozenset({1}), open_work={1: "open checklist line"})
        self.assertEqual(self._bucket(facts, 1, "stream:david3", "gk-processing")[0], "M")
        self.assertEqual(self._bucket(facts, 1, "stream:david3", box=ts.Box(own_stream="david3"))[0], "I")

    def test_the_reason_names_a_way_out_that_exists(self):
        """A stream cannot make a release, and the label gate refuses the gatekeeper as the party it waits for."""
        facts = ts.TicketFacts(merged=frozenset({1}), open_work={1: "open checklist line"})
        self.assertIn("make the release", self._bucket(facts, 1)[1])
        stream = self._bucket(facts, 1, "stream:david3", box=ts.Box(own_stream="david3"))[1]
        self.assertNotIn("make the release", stream)
        self.assertIn("the release by its name", stream)

    def test_one_call_reads_the_live_and_the_merged_ones(self):
        with TemporaryDirectory() as home:
            facts = self._refresh(home, released={4: ["abc4"]})
            asked = [q for q in self.seen if "stateReason" in q]
            self.assertEqual(len(asked), 1)
            for n in BODIES:
                self.assertIn("issue(number:%d){stateReason title body}" % n, asked[0])
            self.assertEqual(self._bucket(facts, 4)[0], "I")
            age_asked = " ".join(q for q in self.seen if "lastEditedAt" in q)         # only a live ticket can rot
            self.assertEqual([n for n in BODIES if "issue(number:%d)" % n in age_asked], [4])

    def test_more_than_one_call_can_ask_leaves_the_live_ones_alone(self):
        """A hundred merged tickets must not cost a finished one its C."""
        many = set(range(1000, 1000 + f.REOPENED_MAX))
        with TemporaryDirectory() as home:
            self.seen = []
            facts = f.refresh("/repo", "o/r", many | {2}, merged=frozenset(many), home=home, gh_fn=_gh(self.seen),
                              deploy_fn=lambda r, s: None, released_fn=lambda *a: {2: ["abc2"]})
            self.assertEqual(self._bucket(facts, 2)[0], "C")
            self.assertEqual(self._bucket(facts, 1000)[0], "I")       # not read, so not called done

    def test_no_merged_and_no_live_ticket_costs_no_call(self):
        with TemporaryDirectory() as home:
            self._refresh(home, merged=())
            self.assertEqual([q for q in self.seen if "stateReason" in q], [])

    def test_the_cache_carries_it(self):
        with TemporaryDirectory() as home:
            now = time.time()
            self._refresh(home, now=now)
            for age, want in ((0, "IMI"), (300, "IMI"), (3600, "IMI"), (5 * 3600, "III")):   # at last: nobody knows
                with self.subTest(age=age):
                    facts = f.load("/repo", merged=frozenset({1, 2, 3}), home=home, now=now + age)
                    self.assertEqual("".join(self._bucket(facts, n)[0] for n in (1, 2, 3)), want)

    def test_not_read_yet_is_not_all_done(self):
        """Right after the push the merged set comes from git and the lines from before it."""
        with TemporaryDirectory() as home:
            now = time.time()
            self._refresh(home, merged=(), now=now)
            facts = f.load("/repo", merged=frozenset({1, 2}), home=home, now=now + 5)
            for n in (1, 2):
                bucket, reason = self._bucket(facts, n)
                self.assertEqual(bucket, "I", n)
                self.assertIn("not read yet", reason)
            self._refresh(home, merged=(1, 2), now=now + 10)
            facts = f.load("/repo", merged=frozenset({1, 2}), home=home, now=now + 12)
            self.assertEqual([self._bucket(facts, n)[0] for n in (1, 2)], ["I", "M"])

    def test_no_cache_and_a_broken_one_are_not_all_done(self):
        with TemporaryDirectory() as home:
            self.assertEqual(self._bucket(f.load("/repo", merged=frozenset({2}), home=home), 2)[0], "I")
            now = time.time()
            self._refresh(home, now=now)
            path = f.cache_path("/repo", home)
            for bad in (None, [], "x", {"ts": now}, {"ts": "x", "read": [2]}, {"ts": now, "read": "2", "open": 5},
                        {"ts": now, "read": [None, "2"], "open": {"2": 7, "x": "y"}}):
                with self.subTest(waiting=bad):
                    data = json.loads(path.read_text())
                    data["waiting"] = bad
                    path.write_text(json.dumps(data))
                    self.assertEqual(self._bucket(f.load("/repo", merged=frozenset({2}), home=home, now=now), 2)[0], "I")

    def test_a_read_that_fails_keeps_the_last_answer_for_a_while(self):
        """One failed call must not move tickets; a day of them must not keep a wrong answer alive."""
        live = {4: ["abc4"]}
        with TemporaryDirectory() as home:
            now = time.time()
            self._refresh(home, merged=(1, 2, 3, 4), now=now, released=live)
            for age, want in ((120, "IMII"), (240, "IMII"), (3 * 3600, "IIII")):
                with self.subTest(age=age):
                    facts = self._refresh(home, merged=(1, 2, 3, 4), now=now + age, broken=True, released=live)
                    self.assertEqual("".join(self._bucket(facts, n)[0] for n in (1, 2, 3, 4)), want)
                    again = f.load("/repo", merged=frozenset({1, 2, 3, 4}), home=home, now=now + age + 5)
                    self.assertEqual("".join(self._bucket(again, n)[0] for n in (1, 2, 3, 4)), want)
            f.forget("/repo", home)
            self._refresh(home, now=now + 4 * 3600)
            f.forget("/repo", home)                               # a refresh that raised drops the rest, not this
            facts = f.load("/repo", merged=frozenset({1, 2}), home=home, now=now + 4 * 3600 + 9)
            self.assertEqual([self._bucket(facts, n)[0] for n in (1, 2)], ["I", "M"])

    def test_a_ticked_ticket_goes_to_m_with_the_next_read(self):
        with TemporaryDirectory() as home:
            now = time.time()
            self._refresh(home, now=now)
            keep, BODIES[1] = BODIES[1], ("Choose how to remove live feedback", "- [x] stage 1\n- [x] Stage 2")
            try:
                self.assertEqual(self._bucket(self._refresh(home, now=now + 120), 1)[0], "M")
            finally:
                BODIES[1] = keep

    def test_the_lists_say_that_it_is_merged(self):
        """A session that picks from the list would else build again what is on dev already (#1112)."""
        import cli_ticket_route
        rows = {1: _row(1), 2: _row(2)}
        facts = ts.TicketFacts(merged=frozenset({1}), open_work={1: "open checklist line"})
        buckets = ts.bucketize(rows, facts, self.BOX)
        cli_ticket_route.mark_rows(buckets, facts)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            cli_quals_cmd._print_issue_rows(buckets["I"])
        lines = out.getvalue().splitlines()
        self.assertIn("[merged, not released]", next(ln for ln in lines if ln.startswith("1\t")))
        self.assertNotIn("merged", next(ln for ln in lines if ln.startswith("2\t")))


    def test_a_ticket_nobody_has_read_is_no_new_arrival(self):
        """A pane idle for hours has no fresh reading; the watchdog must not wake it for its own merged ticket."""
        import cli_quals_snapshot
        import cli_ticket_route
        rows = {n: _row(n) for n in (1, 2, 3)}
        facts = ts.TicketFacts(merged=frozenset({1, 2}), open_work={1: f.UNREAD, 2: "open checklist line"})
        buckets = ts.bucketize(rows, facts, self.BOX)
        cli_ticket_route.mark_rows(buckets, facts)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            cli_quals_snapshot.emit_snapshot_json(buckets["I"], {}, "/r", [], None, lambda *a: None)
        snap = json.loads(out.getvalue())
        self.assertEqual((snap["i_members"], sorted(snap["i_titles"]), snap["open_count"]), ([2, 3], ["2", "3"], 3))


class TheWaiterAsksAgain(unittest.TestCase):
    """`stream-wait` must not refuse, or call the work done, on lines read before they were ticked or written."""

    def _left(self, answers):
        calls = []
        with mock.patch.object(sw, "is_core", return_value=True), \
                mock.patch.object(sw, "explained", side_effect=lambda *a: answers[min(len(calls), len(answers) - 1)]), \
                mock.patch.object(sw, "_refresh_facts", side_effect=lambda root: calls.append(root)), \
                contextlib.redirect_stdout(io.StringIO()) as out:
            sw.left("/repo")
        return out.getvalue().splitlines()[0], len(calls)

    def test_no_work_beside_a_merged_ticket_is_read_twice(self):
        zero = {"count": 0, "U": 0, "W": 0, "M": 1}
        work = [("1", "I", "in no waiting or merged bucket; work remains: open checklist line (#1559)", "t")]
        self.assertEqual(self._left([([], zero), (work, {"count": 1, "U": 0, "W": 0, "M": 0})]), ("I=1 U=0 W=0", 1))
        self.assertEqual(self._left([([], zero)]), ("I=0 U=0 W=0 M=1", 1))
        self.assertEqual(self._left([([], {"count": 0, "U": 0, "W": 0, "M": 0})]), ("I=0 U=0 W=0", 0))

    def test_a_stale_line_is_read_again_before_it_counts(self):
        """The last line was ticked a moment ago: one more turn of the loop for nothing."""
        one = {"count": 1, "U": 0, "W": 0, "M": 0}
        for why in ("open checklist line", f.UNREAD):
            stale = [("1", "I", "no label; work remains: %s (#1559)" % why, "t")]
            self.assertEqual(self._left([(stale, one), ([], {"count": 0, "U": 0, "W": 0, "M": 1})]), ("I=0 U=0 W=0 M=1", 1))
        self.assertEqual(self._left([([("1", "I", "no parking label: workable", "t")], one)]), ("I=1 U=0 W=0", 0))

    def test_a_refusal_over_open_lines_is_read_twice_and_says_why(self):
        why = "no label; work remains: open checklist line (#1559)"
        seen = []
        with mock.patch.object(sw, "_gate_part", side_effect=lambda a, *r: ["1\ta ticket"] if "list_dispatchable" in a and not seen else []), \
                mock.patch.object(sw, "explained", return_value=([("1", "I", why, "a ticket")], {})), \
                mock.patch.object(sw, "wait_debts", return_value=[]), \
                mock.patch.object(sw, "_refresh_facts", side_effect=seen.append):
            work, _bounces = sw.idle_gate("/repo", backoff_fn=lambda: 0, core=True)
        self.assertEqual((work, seen), ([], ["/repo"]))
        with mock.patch.object(sw, "explained", return_value=([("1", "I", why, "a ticket")], {})):
            self.assertEqual(sw._with_reasons(["1\ta ticket"], "/repo", True), ["1\ta ticket (%s)" % why])


if __name__ == "__main__":
    unittest.main()
