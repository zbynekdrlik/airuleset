"""#1522 (owner 22.12.2026: "polovica issues v W hnila a sa nehybali vpred"):
a wait is counted from the day it began. 40 of 78 tickets that waited over a
week had a fresh "still waiting" comment, and the comment made them look alive.
"""
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import cli_quals  # noqa: E402
from gates import opswait  # noqa: E402

NOW = datetime(2026, 12, 22, 12, 0, tzinfo=timezone.utc)
ME = "zbynekdrlik"


def _comment(days_ago, body, login=ME):
    at = NOW - timedelta(days=days_ago)
    return {"createdAt": at.strftime("%Y-%m-%dT%H:%M:%SZ"), "author": {"login": login}, "body": body}


def _wait(days_ago, party="Marcel", event="answers the question"):
    return _comment(days_ago, "Still waiting, see #12.\n\nWaiting-on: %s — %s — read the thread"
                    % (party, event))


def _reason(*comments):
    return opswait.unbacked_reason(cli_quals._ages_from_comments(list(comments), ME),
                                   NOW.timestamp())


class WaitAge(unittest.TestCase):
    def test_a_renewed_comment_does_not_extend_the_wait(self):
        reason = _reason(*[_wait(d) for d in range(10, -1, -1)])
        self.assertIn("waited 10 days", reason)
        self.assertIn("another way", reason)

    def test_a_week_is_allowed(self):
        self.assertEqual(_reason(*[_wait(d) for d in range(6, -1, -2)]), "")

    def test_neither_another_party_nor_a_quiet_week_starts_it_again(self):
        # 32 of 36 old tickets did one of the two on 22.12.2026 and nothing moved
        self.assertTrue(_reason(_wait(9), _wait(7), _wait(5, "Yamaha support"), _wait(2, "Yamaha support")))
        self.assertTrue(_reason(_wait(30), _wait(28), _wait(4), _wait(1)))

    def test_a_dated_event_holds_until_its_date(self):
        old = [_wait(d) for d in range(12, -1, -2)]
        self.assertEqual(_reason(*old, _comment(12, "Ops-wait-target: release 2.301 by 2026-12-28")), "")
        self.assertIn("has passed", _reason(*old[:-1], _comment(1, "Ops-wait-target: release 2.301 by 2026-12-20")))

    def test_a_date_moved_again_and_again_holds_nothing(self):
        old = [_wait(d) for d in range(12, -1, -2)]
        moved = [_comment(d, "Ops-wait-target: release by 2026-12-%d" % day)
                 for d, day in ((12, 14), (8, 18), (4, 28))]
        self.assertIn("waited 12 days", _reason(*old, *moved))
        self.assertEqual(_reason(*old, *moved[1:]), "")          # moved once

    def test_a_dated_event_ahead_needs_no_daily_push(self):
        """An on-site day in six days is not moved by asking every day."""
        def stale(*comments):
            return cli_quals._stale_ops_wait_flagged(
                {7: {}}, now=NOW.timestamp(), self_login=ME,
                ages_fn=lambda n: cli_quals._ages_from_comments(list(comments), ME))
        self.assertEqual(stale(_wait(4)), {7})
        self.assertEqual(stale(_wait(4), _comment(4, "Ops-wait-target: service by 2026-12-24")), set())
        self.assertEqual(stale(_wait(4), _comment(4, "Ops-wait-target: service by 2026-12-21")), {7})

    def test_unread_comments_accuse_nobody(self):
        self.assertIsNone(opswait.unbacked_reason(None, NOW.timestamp()))


if __name__ == "__main__":
    unittest.main()
