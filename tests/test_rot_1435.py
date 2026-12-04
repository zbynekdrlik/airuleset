"""#1435 reopened: a ROT fact makes a stream FINISH its live tickets.

A live fix (on PROD) whose open `- [ ]` lines saw no action for more than
two days is ROT: the footer shows `· N rot`, `slice-quals --list` prints the
rot rows FIRST (finish before start), the Job 20 nudge names the oldest ones,
`close-released --rot` lists every open line with its hint, and the gk
review doctrine stops leaving 🔵 nits / gk-owed PROD checks as stream lines.
"""

import io
import json
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import cli_ticket_facts as f  # noqa: E402
import cli_ticket_route as route  # noqa: E402
import cli_ticket_state as ts  # noqa: E402
from ticket_facts_testlib import _graphql, _row  # noqa: E402

REPO = Path(__file__).resolve().parent.parent
NOW = 1796389790.0              # 2026-12-04
DAY = 86400.0


def _iso(epoch):
    import time
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(epoch))


BODIES = {
    # idle 5 days: one plain open line, one line whose cited PR is merged
    6: ("Pokladna: odpis", "- [x] code\n- [ ] Box run, hand-off\n- [ ] ship in #900"),
    # idle 1 day: not rot yet
    8: ("Pokladna: kopia", "- [ ] PROD check"),
    # idle 9 days, but its only open line is a link to an OPEN child
    9: ("Granc: sklad", "- [x] slice 1\n- [ ] #901 slice 2"),
    # idle 7 days, the only open line is inside a fence (no open work at all)
    5: ("Fix the till total", "```\n- [ ] example\n```\nDone."),
}
ACTIVITY = {6: NOW - 5 * DAY, 8: NOW - 1 * DAY, 9: NOW - 9 * DAY, 5: NOW - 7 * DAY}
REFS = {900: ("PullRequest", "MERGED"), 901: ("Issue", "OPEN")}


def _gh(seen, fail_refs=False, fail_activity=False):
    def run(args):
        q = " ".join(args)
        seen.append(q)
        if "stateReason" in q:
            return json.dumps({"data": {"repository": {
                "i%d" % n: {"stateReason": None, "title": t, "body": b}
                for n, (t, b) in BODIES.items()}}})
        if "issueOrPullRequest" in q:
            if fail_refs:
                return ""
            return json.dumps({"data": {"repository": {
                "r%d" % n: {"__typename": kind, "state": st}
                for n, (kind, st) in REFS.items()}}})
        if "lastEditedAt" in q:
            if fail_activity:
                return ""
            return json.dumps({"data": {"repository": {
                "i%d" % n: {"createdAt": _iso(ACTIVITY[n] - 30 * DAY),
                            "lastEditedAt": _iso(ACTIVITY[n]),
                            "comments": {"nodes": [{"createdAt": _iso(ACTIVITY[n] - DAY)}]}}
                for n in BODIES}}})
        return json.dumps(_graphql())
    return run


def _refresh(home, seen, **kw):
    return f.refresh("/repo", "o/r", set(BODIES), home=home, gh_fn=_gh(seen, **kw),
                     now=NOW, deploy_fn=lambda r, s: None,
                     released_fn=lambda *a: {n: ["abc%d" % n] for n in BODIES})


class LineKinds(unittest.TestCase):
    def setUp(self):
        import cli_ticket_rot
        self.r = cli_ticket_rot

    def test_kinds(self):
        st = {900: "MERGED", 901: "OPEN", 902: "CLOSED"}
        self.assertEqual(self.r.line_kind("- [ ] ship in #900", st), "ref-closed")
        self.assertEqual(self.r.line_kind("- [ ] #901 slice 2", st), "linked")
        self.assertEqual(self.r.line_kind("- [ ] see #901 first", st), "open")
        self.assertEqual(self.r.line_kind("- [ ] PROD check", st), "open")
        self.assertEqual(self.r.line_kind("- [ ] after #900 and #901", st), "open")
        self.assertEqual(self.r.line_kind("- [ ] #902 moved there", st), "ref-closed")
        # a foreign repo ref and an unknown state are never proof
        self.assertEqual(self.r.line_kind("- [ ] o/x#900 done", st), "open")
        self.assertEqual(self.r.line_kind("- [ ] ship in #999", st), "open")

    def test_counts_skip_fences_and_comments(self):
        body = ("- [ ] a\n<!-- - [ ] hint -->\n```\n- [ ] code\n```\n"
                "- [x] b\n> - [ ] quoted #900\n")
        self.assertEqual(self.r.line_counts(body, {900: "MERGED"}),
                         {"open": 1, "ref_closed": 1, "linked": 0})


class RotFact(unittest.TestCase):
    def test_only_the_idle_actionable_live_row_rots(self):
        with TemporaryDirectory() as home:
            facts = _refresh(home, [])
            self.assertEqual(set(facts.rot), {6})
            self.assertEqual(facts.rot[6]["open"], 1)
            self.assertEqual(facts.rot[6]["ref_closed"], 1)
            self.assertEqual(facts.rot[6]["days"], 5)
            bucket, reason = ts.classify(_row(6, "bug"), facts.of(6), ts.Box())
            self.assertEqual(bucket, "I")
            self.assertIn("ROT", reason)
            self.assertNotIn("ROT", ts.classify(_row(8, "bug"), facts.of(8), ts.Box())[1])

    def test_the_cache_keeps_rot_and_load_reads_it(self):
        with TemporaryDirectory() as home:
            _refresh(home, [])
            loaded = f.load("/repo", home=home, now=NOW + 60)
            self.assertEqual(set(loaded.rot), {6})

    def test_rot_ages_on_load(self):
        with TemporaryDirectory() as home:
            _refresh(home, [])
            path = f.cache_path("/repo", home=home)
            data = json.loads(Path(path).read_text())
            data["ts"] = NOW + 2 * DAY
            Path(path).write_text(json.dumps(data))
            loaded = f.load("/repo", home=home, now=NOW + 2 * DAY + 60)
            self.assertEqual(set(loaded.rot), {6, 8})

    def test_unknown_activity_claims_no_rot(self):
        with TemporaryDirectory() as home:
            self.assertEqual(_refresh(home, [], fail_activity=True).rot, {})

    def test_unknown_ref_states_never_rot_a_link_row(self):
        # review round 1 🔴: an unreadable ref read must not turn a row whose
        # open line is a `- [ ] #N` link into rot (was {6, 9}, a fail-open)
        with TemporaryDirectory() as home:
            facts = _refresh(home, [], fail_refs=True)
            self.assertEqual(set(facts.rot), {6})
            self.assertEqual(facts.rot[6]["ref_closed"], 0)

    def test_two_extra_calls_at_most_and_cost_recorded(self):
        with TemporaryDirectory() as home, mock.patch(
                "cli_gh_rate_cost.record_query_cost") as rec:
            seen = []
            _refresh(home, seen)
            self.assertEqual(len([q for q in seen if "lastEditedAt" in q]), 1)
            self.assertEqual(len([q for q in seen if "issueOrPullRequest" in q]), 1)
            labels = [c.args[0] for c in rec.call_args_list]
            self.assertIn("ticket-facts-rot", labels)


class RouteAndOrder(unittest.TestCase):
    def _buckets(self, home):
        facts = _refresh(home, [])
        rows = {n: dict(_row(n, "bug"), createdAt="2026-0%d-01" % (n % 9 + 1))
                for n in (5, 6, 8, 9, 12)}
        rows[12] = dict(_row(12, "bug"), createdAt="2026-01-01")
        facts = ts.TicketFacts(**{**facts.__dict__, "handed": {12: True}, "rot": {
            **facts.rot, 12: {"since": NOW - 9 * DAY, "open": 1, "ref_closed": 0,
                              "linked": 0, "days": 9}}})
        b = ts.bucketize(rows, facts, ts.Box(own_stream="david3"))
        route.mark_rot(b, facts)
        return b, facts

    def test_record_counts_only_i_rot_rows_oldest_first(self):
        with TemporaryDirectory() as home:
            b, _ = self._buckets(home)
            entry = {}
            route.record(entry, b)
            self.assertEqual(entry["rot"], 1)
            self.assertEqual(entry["rot_numbers"], [6])

    def test_list_prints_rot_rows_first(self):
        import cli_quals_cmd
        with TemporaryDirectory() as home:
            b, _ = self._buckets(home)
            out = io.StringIO()
            with redirect_stdout(out):
                cli_quals_cmd._print_issue_rows(b["I"], own_stream="david3")
            first = out.getvalue().splitlines()[0].split("\t")
            self.assertEqual(first[0], "6")
            self.assertTrue(first[3].endswith(" [ROT 5d]"), first[3])

    def test_footer_shows_rot(self):
        import statusbar
        sfx = statusbar._fact_sfx({"rot": 26, "done": 0})
        self.assertIn("26 rot", sfx)
        self.assertNotIn("rot", statusbar._fact_sfx({"rot": 0}))
        self.assertIn("rot", statusbar._CARRY_FORWARD_KEYS)


class Nudge(unittest.TestCase):
    def test_clause_names_the_oldest_rows_and_the_dispositions(self):
        import cli_ticket_rot
        c = cli_ticket_rot.nudge_clause({"rot": 5, "rot_numbers": [7, 3, 9, 4, 1]})
        self.assertIn("ROT 5", c)
        self.assertIn("#7 #3 #9", c)
        self.assertNotIn("#4", c)
        self.assertIn("close-released --rot", c)
        self.assertIsNone(cli_ticket_rot.nudge_clause({"rot": 0}))
        self.assertIsNone(cli_ticket_rot.nudge_clause({}))

    def test_rot_clause_rides_first_under_the_cap(self):
        from watchdog import ops_wait_recheck as o
        members = [{"number": n, "reason": "ops-wait", "title": "t"} for n in range(40)]
        text = o._nudge_text(999, members, discuss_audit=True,
                             rot_clause="ROT 26 (#1435): #1 #2 #3")
        self.assertLessEqual(len(text), o.NUDGE_MAX_CHARS)
        self.assertIn("ROT 26", text)
        body = text.split("W=", 1)[1]
        self.assertLess(body.find("ROT 26"), body.find("DISCUSS") if "DISCUSS" in body else 10 ** 6)


class Worksheet(unittest.TestCase):
    def test_close_released_rot_lists_lines_with_hints(self):
        import cli_ticket_rot
        bodies = {6: BODIES[6][1]}
        out = cli_ticket_rot.worksheet_lines(
            [6], {6: {"days": 5}}, bodies, {6: BODIES[6][0]}, {900: "MERGED"})
        text = "\n".join(out)
        self.assertIn("#6", text)
        self.assertIn("Box run, hand-off", text)
        self.assertIn("#900", text)
        for word in ("gk-request", "Waiting-on:", "- [ ] #N", "needs-answer"):
            self.assertIn(word, text)

    def test_parser_has_rot_flag(self):
        import argparse
        import cli_close_released
        p = argparse.ArgumentParser()
        cli_close_released.register_parser(p.add_subparsers())
        self.assertTrue(p.parse_args(["close-released", "--rot"]).rot)


class GkDoctrine(unittest.TestCase):
    def test_accept_leaves_no_blue_nit_lines_and_routes_gk_owed_checks(self):
        text = (REPO / "skills/process-subdev/SKILL.md").read_text()
        start = text.index("Open lines at ACCEPT (#1435)")
        window = " ".join(text[start:start + 1400].split())
        self.assertIn("never a `- [ ]` line", window)
        self.assertIn("#1378", window)
        self.assertIn("never in the stream's I", window)


if __name__ == "__main__":
    unittest.main()
