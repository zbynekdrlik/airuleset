"""A re-armed W ticket leaves I on the next footer refresh (#1441).

`cli_ticket_facts._wait_facts` reused the previous #1298 verdict map for
WAIT_REUSE_S whenever the plain ops-wait member SET was unchanged. A re-arm is
a new COMMENT (newer `Waiting-on:` + `Ops-wait-target:`), never a label
change, so the cached "target has passed" verdict kept the row in I for up to
10 minutes (obs 76/103/136, 5.12.2026). The reuse is now keyed on the W
members' issue `updatedAt` stamps too: a new comment bumps it, so the next
refresh re-reads the comments. Unreadable stamps keep the old time-only reuse.
"""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))
sys.path.insert(0, str(REPO_ROOT / "tests"))

import cli_quals  # noqa: E402
import cli_ticket_facts  # noqa: E402
from ticket_facts_testlib import _NOW, _graphql  # noqa: E402

APP_SELF = "app/newlevel-project-accounts"
APP_COMMENT = "newlevel-project-accounts"     # GraphQL renders the bare slug


def _comment(iso, body):
    return {"createdAt": iso, "author": {"login": APP_COMMENT}, "body": body}


OLD = _comment("2026-09-20T10:00:00Z",
               "Waiting-on: camera-box — stream-snv log read — check: obs closes\n"
               "Ops-wait-target: log read by 2026-09-22\n")
REARM = _comment("2026-09-24T09:50:00Z",
                 "Waiting-on: camera-box — stream-snv log read — check: obs closes\n"
                 "Ops-wait-target: log read by 2026-09-28\n")


class RearmLeavesI(unittest.TestCase):
    """_NOW = 2026-09-24T10:00Z: the old target (09-22) has passed, the
    re-armed one (09-28) has not."""

    def _refresh(self, home, now, comments, stamps):
        def wait_fn(_root, _own, _numbers):
            return lambda n: cli_quals._ages_from_comments(comments[n], APP_SELF)
        return cli_ticket_facts.refresh(
            "/repo", "o/r", {5}, home=home, now=now,
            gh_fn=lambda _a: json.dumps(_graphql()),
            released_fn=lambda *_a: {}, wait=[5], own_stream=None,
            wait_fn=wait_fn, stamp_fn=lambda *_a: dict(stamps))

    def test_a_new_comment_invalidates_the_cached_verdict(self):
        with tempfile.TemporaryDirectory() as home:
            first = self._refresh(home, _NOW, {5: [OLD]},
                                  {5: "2026-09-20T10:00:00Z"})
            self.assertIn("has passed", first.wait_unbacked.get(5, ""))
            # the session re-arms: a new comment, so the issue's updatedAt moves
            asked = dict(REARM, body=REARM["body"] + "\nMust-wait: the answer — the vendor has it, asked today")   # #1522
            second = self._refresh(home, _NOW + 60, {5: [OLD, asked]},
                                   {5: "2026-09-24T09:50:00Z"})
            self.assertEqual(second.wait_unbacked, {})
            loaded = cli_ticket_facts.load("/repo", home=home, now=_NOW + 90)
            self.assertEqual(loaded.wait_unbacked, {})

    def test_unchanged_stamps_still_reuse_the_read(self):
        calls = []

        def wait_fn(_root, _own, numbers):
            calls.append(sorted(numbers))
            return {5: {"waiting_on": None}}.get

        with tempfile.TemporaryDirectory() as home:
            for now in (_NOW, _NOW + 60, _NOW + 120):
                cli_ticket_facts.refresh(
                    "/repo", "o/r", {5}, home=home, now=now,
                    gh_fn=lambda _a: json.dumps(_graphql()),
                    released_fn=lambda *_a: {}, wait=[5], own_stream=None,
                    wait_fn=wait_fn, stamp_fn=lambda *_a: {5: "s1"})
        self.assertEqual(calls, [[5]])

    def test_refresh_hands_root_slug_and_members_to_the_stamp_reader(self):
        seen = []
        with tempfile.TemporaryDirectory() as home:
            cli_ticket_facts.refresh(
                "/repo", "o/r", {5}, home=home, now=_NOW,
                gh_fn=lambda _a: json.dumps(_graphql()),
                released_fn=lambda *_a: {}, wait=[5], own_stream=None,
                wait_fn=lambda *_a: {5: {"waiting_on": None}}.get,
                stamp_fn=lambda *a: seen.append(a) or {5: "s1"})
        self.assertEqual(seen, [("/repo", "o/r", {5})])

    def test_a_member_without_a_stamp_is_re_read(self):
        calls = []

        def wait_fn(_root, _own, numbers):
            calls.append(sorted(numbers))
            return {5: {"waiting_on": None}}.get

        stamps = [{5: "s1"}, {}]
        with tempfile.TemporaryDirectory() as home:
            for now, st in zip((_NOW, _NOW + 60), stamps):
                cli_ticket_facts.refresh(
                    "/repo", "o/r", {5}, home=home, now=now,
                    gh_fn=lambda _a: json.dumps(_graphql()),
                    released_fn=lambda *_a: {}, wait=[5], own_stream=None,
                    wait_fn=wait_fn, stamp_fn=lambda *_a, s=st: dict(s))
        self.assertEqual(calls, [[5], [5]])

    def test_unknown_stamps_keep_the_time_only_reuse(self):
        calls = []

        def wait_fn(_root, _own, numbers):
            calls.append(sorted(numbers))
            return {5: {"waiting_on": None}}.get

        with tempfile.TemporaryDirectory() as home:
            for now in (_NOW, _NOW + 60):
                cli_ticket_facts.refresh(
                    "/repo", "o/r", {5}, home=home, now=now,
                    gh_fn=lambda _a: json.dumps(_graphql()),
                    released_fn=lambda *_a: {}, wait=[5], own_stream=None,
                    wait_fn=wait_fn, stamp_fn=lambda *_a: None)
        self.assertEqual(calls, [[5]])


class DefaultStamps(unittest.TestCase):
    def test_reads_updated_at_from_the_snapshot(self):
        rows = [{"number": 5, "updatedAt": "2026-09-24T09:50:00Z"},
                {"number": 9, "updatedAt": "x"}]
        with mock.patch.dict("os.environ", {"AIRULESET_QUALS_NO_SNAPSHOT": ""}), \
                mock.patch("gates.ghread.list_open_issues_cached",
                           return_value=(rows, None)) as snap:
            got = cli_ticket_facts._default_wait_stamps("/r", "o/r", {5})
        self.assertEqual(got, {5: "2026-09-24T09:50:00Z"})
        self.assertEqual(snap.call_args[0][0], "o/r")

    def test_snapshot_error_or_kill_switch_is_unknown(self):
        with mock.patch.dict("os.environ", {"AIRULESET_QUALS_NO_SNAPSHOT": ""}), \
                mock.patch("gates.ghread.list_open_issues_cached",
                           return_value=(None, "gate-unavailable: x")):
            self.assertIsNone(cli_ticket_facts._default_wait_stamps(
                "/r", "o/r", {5}))
        with mock.patch.dict("os.environ", {"AIRULESET_QUALS_NO_SNAPSHOT": "1"}), \
                mock.patch("gates.ghread.list_open_issues_cached",
                           side_effect=AssertionError("snapshot read")):
            self.assertIsNone(cli_ticket_facts._default_wait_stamps(
                "/r", "o/r", {5}))
        self.assertIsNone(cli_ticket_facts._default_wait_stamps("/r", None, {5}))


if __name__ == "__main__":
    unittest.main()
