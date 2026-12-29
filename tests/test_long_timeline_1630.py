"""#1630 — a ticket with more than 100 events is judged by its newest events.

The hand-off verdict read one page of the REST timeline, oldest first. On a long ticket that page ends in
the past: an old READY-FOR-REVIEW comment stayed "waiting on gk" for ever, the ticket was missing from `I`
and nobody worked it. The fake `gh` answers both endpoints from one history as GitHub does: 30 events a
page unless asked for more, and by GraphQL only the kinds and the fields the query names.
"""
import json
import re
import sys
import unittest
from pathlib import Path
from unittest import mock as m

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

import airuleset  # noqa: E402
import cli_gh_rate_cost  # noqa: E402
import cli_ticket_events  # noqa: E402

SLUG = "zbynekdrlik/odoo-erp"
ROOT = "/tmp/does-not-matter-1630"
QUALS = ["assignee:@me", "author:@me", "label:stream:miva1"]    # an own account: no origin recovery
RFR = "READY-FOR-REVIEW: branch worktree-x, tests green"
FINDING = "**GATEKEEPER** finding: the migration is missing"
NODE = {"commented": ("ISSUE_COMMENT", "IssueComment"), "labeled": ("LABELED_EVENT", "LabeledEvent"),
        "unlabeled": ("UNLABELED_EVENT", "UnlabeledEvent"), "closed": ("CLOSED_EVENT", "ClosedEvent")}
FIELD = {"createdAt": "created_at", "body": "body", "label { name }": "label"}


def comment(body, ts="2026-08-05T10:00:00Z"):
    return {"event": "commented", "body": body, "created_at": ts}


def label(name, ts="2026-08-05T10:00:00Z", off=False):
    return {"event": "unlabeled" if off else "labeled", "label": {"name": name}, "created_at": ts}


def noise(n):
    return [{"event": "referenced", "created_at": "2026-08-05T10:00:00Z"} for _ in range(n)]


def talk(n):
    return [comment("still working on it") for _ in range(n)]


class FakeGh:
    """`_gh_out` over `{number: events}`; `newest` replaces the answer of the GraphQL query."""

    def __init__(self, histories, labels=(), newest=None):
        self.histories, self.labels, self.newest = histories, labels, newest
        self.asked, self.pages = [], []

    def __call__(self, *args, **_kw):
        args = [str(a) for a in args]
        if args[:2] == ["issue", "list"]:
            return json.dumps([{"number": n, "title": "t%d" % n, "createdAt": "2026-08-01T00:00:00Z",
                                "labels": [{"name": x} for x in self.labels]} for n in self.histories])
        if args[:2] == ["api", "graphql"]:
            assert "owner=zbynekdrlik" in args and "name=odoo-erp" in args, args
            return self._newest(next(a for a in args if a.startswith("query=")))
        path = next((a for a in args if a.startswith("repos/")), "")
        got = re.fullmatch(r"repos/%s/issues/(\d+)/timeline(?:\?per_page=(\d+))?" % SLUG, path)
        if not got:
            return "[]"
        events = self.histories[int(got.group(1))]
        if "--paginate" in args:
            self.pages.append(int(got.group(1)))
            return "\n".join(json.dumps(e) for e in events)
        return json.dumps(events[:int(got.group(2) or 30)])

    def _newest(self, query):
        assert query.count("{") == query.count("}"), query
        self.asked.append([int(n) for n in re.findall(r"issue\(number: ?(\d+)\)", query)])
        if self.newest is not None:
            return self.newest
        repo = {}
        for part in re.split(r"(?=\bi\d+: issue)", query)[1:]:
            alias, num = re.match(r"(\w+): issue\(number: ?(\d+)\)", part).groups()
            kinds = re.search(r"itemTypes: \[([^\]]*)\]", part).group(1).replace(" ", "").split(",")
            wanted = {t: [f for f in FIELD if f in body] for t, body in
                      re.findall(r"\.\.\. on (\w+) \{((?:[^{}]|\{[^{}]*\})*)\}", part)}
            nodes = []
            for e in self.histories[int(num)]:
                kind, name = NODE.get(e["event"], (None, None))
                if kind in kinds:
                    node = {f.split()[0]: e.get(FIELD[f]) for f in wanted.get(name, [])}
                    nodes.append({**node, **({"__typename": name} if "__typename" in part else {})})
            last = int(re.search(r"last: ?(\d+)", part).group(1))
            repo[alias] = {"timelineItems": {"nodes": nodes[-last:]}}
        return json.dumps({"data": {"repository": repo, "rateLimit": {"cost": 1, "remaining": 4000}}})


class _Case(unittest.TestCase):
    def setUp(self):
        p = m.patch.object(cli_gh_rate_cost, "record_query_cost")       # it writes into the real home
        p.start()
        self.addCleanup(p.stop)

    def handed(self, gh):
        with m.patch.object(airuleset, "_gh_out", side_effect=gh):
            rows, got, failed = airuleset._slice_mine_and_handed(QUALS, ROOT, SLUG)
        self.assertFalse(failed)
        self.assertEqual(set(rows), set(gh.histories))
        return {n for n, v in got.items() if v}


class ALongTicketIsJudgedByItsEnd(_Case):
    def test_a_resolution_after_event_100_ends_the_hand_off(self):
        for name, end in (("queue label removed", label("ready-for-review", off=True)),
                          ("gatekeeper finding", comment(FINDING)),
                          ("closed", {"event": "closed", "created_at": "2026-08-06T10:00:00Z"})):
            with self.subTest(name):
                gh = FakeGh({11503: noise(96) + [comment(RFR)] + noise(100) + [end] + noise(12) + talk(50)})
                self.assertEqual(self.handed(gh), set())

    def test_a_new_hand_off_after_event_100_counts_as_waiting_on_gk(self):
        gh = FakeGh({7: noise(90) + [comment(RFR), label("ready-for-review", off=True)] + noise(60)
                     + [comment(RFR, "2026-09-05T10:00:00Z")] + talk(99)})
        self.assertEqual(self.handed(gh), {7})

    def test_a_hand_off_under_a_long_talk_is_the_streams_own_work(self):
        self.assertEqual(self.handed(FakeGh({7: noise(99) + [comment(RFR)] + talk(100)})), set())

    def test_a_history_of_just_one_page_is_read_whole(self):
        for n in (98, 99):
            with self.subTest(events=n + 1):
                self.assertEqual(self.handed(FakeGh({7: [comment(RFR)] + talk(n)})), {7})

    def test_one_query_for_all_long_tickets_and_none_for_short_ones(self):
        long = noise(120) + [comment(RFR)]
        gh = FakeGh({1: long, 2: long, 3: [comment(RFR)], 4: noise(99)})
        self.assertEqual((self.handed(gh), gh.asked), ({1, 2, 3}, [[1, 2]]))
        gh = FakeGh({3: [comment(RFR)], 4: noise(99)})
        self.assertEqual((self.handed(gh), gh.asked), ({3}, []))

    def test_a_bounce_needs_a_gatekeeper_comment_somewhere(self):
        silent = noise(120) + [comment(RFR)]
        early = [comment(FINDING)] + talk(120) + [comment(RFR)]
        late = noise(120) + [comment(FINDING), comment(RFR)]
        gh = FakeGh({1: silent, 2: early, 3: late}, labels=["prio:bounce"])
        self.assertEqual(self.handed(gh), {2, 3})

    def test_an_unreadable_end_is_no_hand_off(self):
        nodes = {"data": {"repository": {"i7": {"timelineItems": {"nodes": None}}, "i8": None, "i9": {
            "timelineItems": {"nodes": [None, {"__typename": "IssueComment", "body": RFR}]}}}}}
        for name, answer, expected in (
                ("nothing", "", set()), ("no JSON", "<html>", set()), ("no data", '{"data": null}', set()),
                ("no repository", '{"data": {"repository": null}}', set()), ("a list", '{"data": {"repository": [1]}}', set()),
                ("a part of it", json.dumps(nodes), {9})):
            with self.subTest(name):
                history = [comment(RFR)] + noise(140)
                gh = FakeGh({7: history, 8: history, 9: history}, newest=answer)
                self.assertEqual((self.handed(gh), gh.asked), (expected, [[7, 8, 9]]))

    def test_the_cost_of_the_query_is_recorded(self):
        with m.patch.object(airuleset, "_gh_out", side_effect=FakeGh({7: noise(5)})):
            self.assertEqual(cli_ticket_events.newest([7], SLUG, ROOT), {7: []})
            cli_gh_rate_cost.record_query_cost.assert_called_once()
            self.assertEqual(cli_ticket_events.newest([], SLUG, ROOT), {})


class TheVerifyOnCopyReminder(_Case):
    BACK = label("verify-on-copy", "2026-08-10T10:00:00Z")
    DONE = comment("Verified-on-copy: refresh 7 at 2026-08-11 — the form", "2026-08-11T10:00:00Z")

    def overdue(self, events, **kw):
        import cli_verify_on_copy as voc
        rows = {10: {"number": 10, "title": "t", "labels": [{"name": "verify-on-copy"}]}}
        self.gh = FakeGh({10: events}, **kw)
        with m.patch.object(airuleset, "_gh_out", side_effect=self.gh), m.patch.object(voc, "persist_status") as put:
            airuleset._write_verify_on_copy_status(rows, SLUG, ROOT, now=1788000000)
        return [r["number"] for r in put.call_args[0][0]]

    def test_a_late_hand_back_and_a_late_verification_are_seen(self):
        self.assertEqual(self.overdue(noise(130) + [self.BACK]), [10])
        self.assertEqual(self.overdue([self.BACK] + noise(130) + [self.DONE]), [])
        self.assertEqual(self.overdue(noise(130) + [self.BACK] + noise(5) + [self.DONE]), [])
        self.assertEqual(self.gh.pages, [], "the newest events were enough")

    def test_a_hand_back_before_the_newest_events_is_looked_up(self):
        self.assertEqual(self.overdue(noise(40) + [self.BACK] + talk(130)), [10])
        self.assertEqual(self.gh.pages, [10])
        self.assertEqual(self.overdue(noise(40) + [self.BACK] + talk(9) + [self.DONE] + talk(130)), [])

    def test_an_unreadable_end_is_looked_up_too(self):
        self.assertEqual(self.overdue([self.BACK] + noise(130), newest=""), [10])


if __name__ == "__main__":
    unittest.main()
