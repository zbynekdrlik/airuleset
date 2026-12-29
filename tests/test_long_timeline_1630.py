"""#1630 — a ticket with more than 100 events is judged by its newest events.

The hand-off verdict read one page of the REST timeline, oldest first. On a long ticket that page ends in
the past: an old READY-FOR-REVIEW comment stayed "waiting on gk" for ever, the ticket was missing from `I`
and nobody worked it. The fake `gh` answers both endpoints from one history, as GitHub does.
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

SLUG = "zbynekdrlik/odoo-erp"
ROOT = "/tmp/does-not-matter-1630"
QUALS = ["assignee:@me", "author:@me", "label:stream:miva1"]    # an own account: no origin recovery
RFR = "READY-FOR-REVIEW: branch worktree-x, tests green"
FINDING = "**GATEKEEPER** finding: the migration is missing"
KINDS = {"commented": "ISSUE_COMMENT", "labeled": "LABELED_EVENT", "unlabeled": "UNLABELED_EVENT",
         "closed": "CLOSED_EVENT"}
NODE = {"commented": "IssueComment", "labeled": "LabeledEvent", "unlabeled": "UnlabeledEvent",
        "closed": "ClosedEvent"}


def comment(body, ts="2026-08-05T10:00:00Z"):
    return {"event": "commented", "body": body, "created_at": ts}


def label(name, ts="2026-08-05T10:00:00Z", off=False):
    return {"event": "unlabeled" if off else "labeled", "label": {"name": name}, "created_at": ts}


def noise(n):
    return [{"event": "referenced", "created_at": "2026-08-05T10:00:00Z"} for _ in range(n)]


class FakeGh:
    """`_gh_out` over `{number: events}`: page 1 by REST, the newest events by GraphQL."""

    def __init__(self, histories, labels=(), graphql_down=False):
        self.histories, self.labels, self.graphql_down = histories, labels, graphql_down
        self.graphql = []

    def __call__(self, *args, **_kw):
        args = [str(a) for a in args]
        if args[:2] == ["issue", "list"]:
            return json.dumps([{"number": n, "title": "t%d" % n, "createdAt": "2026-08-01T00:00:00Z",
                                "labels": [{"name": x} for x in self.labels]} for n in self.histories])
        if args[:2] == ["api", "graphql"]:
            return self._newest(next(a for a in args if a.startswith("query=")))
        got = re.match(r"repos/[^/]+/[^/]+/issues/(\d+)/timeline", args[1]) if args[0] == "api" else None
        return json.dumps(self.histories[int(got.group(1))][:100]) if got else "[]"

    def _newest(self, query):
        self.graphql.append(query)
        if self.graphql_down:
            return ""
        last = int(re.search(r"last: ?(\d+)", query).group(1))
        kinds = [k for k, name in KINDS.items() if name in query]
        repo = {}
        for alias, num in re.findall(r"(\w+): issue\(number: ?(\d+)\)", query):
            nodes = [{"__typename": NODE[e["event"]], "createdAt": e["created_at"], "body": e.get("body"),
                      "label": e.get("label")} for e in self.histories[int(num)] if e["event"] in kinds]
            repo[alias] = {"timelineItems": {"nodes": nodes[-last:]}}
        return json.dumps({"data": {"repository": repo, "rateLimit": {"cost": 1, "remaining": 4000}}})


def handed(gh):
    with m.patch.object(airuleset, "_gh_out", side_effect=gh):
        rows, got, failed = airuleset._slice_mine_and_handed(QUALS, ROOT, SLUG)
    assert not failed and set(rows) == set(gh.histories)
    return {n for n, v in got.items() if v}


class ALongTicketIsJudgedByItsEnd(unittest.TestCase):
    def test_a_resolution_after_event_100_ends_the_hand_off(self):
        for name, end in (("queue label removed", label("ready-for-review", off=True)),
                          ("gatekeeper finding", comment(FINDING)),
                          ("closed", {"event": "closed", "created_at": "2026-08-06T10:00:00Z"})):
            with self.subTest(name):
                gh = FakeGh({11503: noise(96) + [comment(RFR)] + noise(100) + [end] + noise(12)})
                self.assertEqual(handed(gh), set())

    def test_a_new_hand_off_after_event_100_counts_as_waiting_on_gk(self):
        gh = FakeGh({7: noise(90) + [comment(RFR), label("ready-for-review", off=True)] + noise(60)
                     + [comment(RFR, "2026-09-05T10:00:00Z")]})
        self.assertEqual(handed(gh), {7})

    def test_a_hand_off_under_a_long_talk_is_the_streams_own_work(self):
        gh = FakeGh({7: noise(99) + [comment(RFR)] + [comment("still working on it")] * 100})
        self.assertEqual(handed(gh), set())

    def test_an_unreadable_end_is_no_hand_off(self):
        gh = FakeGh({7: [comment(RFR)] + noise(140)}, graphql_down=True)
        self.assertEqual(handed(gh), set())
        self.assertEqual(len(gh.graphql), 1)

    def test_one_query_for_all_long_tickets_and_none_for_short_ones(self):
        long = noise(120) + [comment(RFR)]
        gh = FakeGh({1: long, 2: long, 3: [comment(RFR)], 4: noise(99)})
        self.assertEqual(handed(gh), {1, 2, 3})
        self.assertEqual(len(gh.graphql), 1)
        self.assertEqual(re.findall(r"issue\(number: ?(\d+)\)", gh.graphql[0]), ["1", "2"])
        gh = FakeGh({3: [comment(RFR)], 4: noise(99)})
        self.assertEqual((handed(gh), gh.graphql), ({3}, []))

    def test_a_bounce_needs_a_gatekeeper_comment_somewhere(self):
        silent = noise(120) + [comment(RFR)]
        early = [comment(FINDING)] + noise(120) + [comment(RFR)]
        late = noise(120) + [comment(FINDING), comment(RFR)]
        gh = FakeGh({1: silent, 2: early, 3: late}, labels=["prio:bounce"])
        self.assertEqual(handed(gh), {2, 3})


class TheVerifyOnCopyReminder(unittest.TestCase):
    def overdue(self, events):
        import cli_verify_on_copy as voc
        rows = {10: {"number": 10, "title": "t", "labels": [{"name": "verify-on-copy"}]}}
        with m.patch.object(airuleset, "_gh_out", side_effect=FakeGh({10: events})), \
                m.patch.object(voc, "persist_status") as put:
            airuleset._write_verify_on_copy_status(rows, SLUG, ROOT, now=1788000000)
        return [r["number"] for r in put.call_args[0][0]]

    def test_a_late_hand_back_is_seen(self):
        back = label("verify-on-copy", "2026-08-10T10:00:00Z")
        self.assertEqual(self.overdue(noise(130) + [back]), [10])

    def test_a_late_verification_is_seen(self):
        back = label("verify-on-copy", "2026-08-10T10:00:00Z")
        done = comment("Verified-on-copy: refresh 7 at 2026-08-11 — the form", "2026-08-11T10:00:00Z")
        self.assertEqual(self.overdue([back] + noise(130) + [done]), [])
        self.assertEqual(self.overdue(noise(130) + [back] + noise(5) + [done]), [])


if __name__ == "__main__":
    unittest.main()
