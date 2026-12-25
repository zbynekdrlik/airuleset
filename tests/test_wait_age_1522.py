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


def _label(days_ago, on=True):
    at = NOW - timedelta(days=days_ago)
    return {"__typename": "LabeledEvent" if on else "UnlabeledEvent",
            "createdAt": at.strftime("%Y-%m-%dT%H:%M:%SZ"), "label": {"name": "ops-wait"}}


def _reason(*comments, labels=None, **extra):
    ages = cli_quals._ages_from_comments(list(comments), ME, labels)
    return opswait.unbacked_reason(dict(ages, **extra), NOW.timestamp())


class WaitAge(unittest.TestCase):
    def test_a_renewed_comment_does_not_extend_the_wait(self):
        reason = _reason(*[_wait(d) for d in range(10, -1, -1)])
        self.assertIn("waits 10 days", reason)
        self.assertIn("another way", reason)

    def test_a_week_is_allowed(self):
        self.assertEqual(_reason(*[_wait(d) for d in range(6, -1, -2)]), "")

    def test_neither_another_party_nor_a_quiet_week_starts_it_again(self):
        # 32 of 36 old tickets did one of the two on 22.12.2026 and nothing moved; without
        # the label's own events the first line stands for the beginning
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
        self.assertIn("waits 12 days", _reason(*old, *moved))
        self.assertIn("same event moved 3 times", _reason(*old, *moved))
        self.assertEqual(_reason(*old, *moved[1:]), "")          # moved once

    def test_the_date_of_a_new_step_is_not_a_moved_one(self):
        """shading#41 waited for a router name, then for the PP rig: another event. Nine live
        tickets went back to I for it (review, 22.12.2026)."""
        steps = [("dcontroller — the router name for shading.newlevel.media — DNS", "2026-12-15"),
                 ("restreamer — stream-pp on 0.29.76 — its version", "2026-12-18"),
                 ("camera-box — the PP rig is switched on — its page", "2026-12-27")]
        comments = [_comment(9 - 3 * i, "Waiting-on: %s\nOps-wait-target: %s" % s) for i, s in enumerate(steps)]
        self.assertEqual(_reason(*comments), "")
        same = [_comment(9 - 2 * i, "Waiting-on: Marcel — PP router v7.%d is installed — phone\n"
                         "Ops-wait-target: PP router v7.%d by 2026-12-%d" % (i, i, 24 + i)) for i in range(4)]
        self.assertIn("same event moved 4 times", _reason(*same))

    def test_a_dated_event_needs_no_new_line_every_three_days(self):
        """The bucket and the `stale!` tag must agree (review)."""
        self.assertEqual(_reason(_wait(6), _comment(6, "Ops-wait-target: delivery by 2026-12-30")), "")
        self.assertIn("days old", _reason(_wait(6)))

    def test_the_date_is_read_the_way_sessions_write_it(self):
        old = [_wait(d) for d in range(12, -1, -2)]
        for line in ("Ops-wait-target: 2026-12-27", "- **Ops-wait-target:** the SNV service by 2026-12-27",
                     "**Ops-wait-target: release by 2026-12-27** (was 2026-12-20)",
                     "Ops-wait-target: release by 2026-12-27, then the read-back"):
            self.assertEqual(_reason(*old, _comment(1, line)), "", line)
        two = "Ops-wait-target: read the run of 2026-12-20 on PROD by 2026-12-30"
        self.assertEqual(cli_quals._comment_ops_wait_target(two), "2026-12-30")
        self.assertEqual(cli_quals._comment_ops_wait_target("Ops-wait-target: 2026-12-20 -> 2026-12-31"), "2026-12-31")
        for line in ("Ops-wait-target: after the holidays", "Ops-wait-target: release by 2026-13-45"):
            self.assertIn("has no date like", _reason(*old, _comment(1, line)), line)

    def test_a_link_to_the_request_is_a_source(self):
        """The refusal asks for "its link on the ticket"; these two did not count (review)."""
        for body in ("https://github.com/zbynekdrlik/mikrotik-nlm/issues/20 asked again",
                     "asked by mail: https://mail.google.com/mail/u/0/#inbox/abc"):
            self.assertTrue(cli_quals._comment_has_citation(body), body)
        self.assertFalse(cli_quals._comment_has_citation("still waiting"))

    def test_a_date_set_by_another_login_counts(self):
        """The wait line counts from any author, so its date does too."""
        old = [_wait(d) for d in range(12, -1, -2)]
        self.assertEqual(_reason(*old, _comment(1, "Ops-wait-target: x by 2026-12-27", "peer-bot")), "")

    def test_the_wait_counts_from_the_label(self):
        lines = [_wait(40), _wait(38), _wait(1)]
        self.assertEqual(_reason(*lines, labels=[_label(40), _label(34, False), _label(2)]), "")
        self.assertIn("waits 8 days", _reason(_wait(1), labels=[_label(8)]))

    def test_taking_the_label_off_for_an_hour_does_not_restart_it(self):
        labels = [_label(9), _label(3, False), _label(2.95)]
        self.assertIn("waits 9 days", _reason(_wait(1), labels=labels))

    def test_dates_of_an_earlier_wait_do_not_count(self):
        dates = [_comment(d, "Ops-wait-target: x by 2026-%s" % day)
                 for d, day in ((60, "11-01"), (50, "11-10"), (8, "12-30"))]
        labels = [_label(60), _label(30, False), _label(8)]
        self.assertEqual(_reason(_wait(60), _wait(1), *dates, labels=labels), "")

    def test_of_a_long_thread_only_the_newest_comments_are_read(self):
        """What they show is certain, a line they do not show is not missing."""
        self.assertIn("has passed", _reason(_comment(5, "Ops-wait-target: x by 2026-12-20"),
                                            labels=[_label(9)], partial=True))
        self.assertIsNone(_reason(_comment(1, "text"), labels=[_label(9)], partial=True))

    def test_a_label_newer_than_what_was_read_makes_it_complete(self):
        """odoo-erp 11252 (132 comments) stayed "unknown" with an invalid line (review)."""
        self.assertIn("no valid", _reason(_comment(9, "x"), _comment(1, "Waiting-on: gatekeeper"),
                                          labels=[_label(5)], partial=True))

    def test_a_date_older_than_what_was_read_is_not_called_missing(self):
        self.assertIsNone(_reason(_wait(2), _wait(1), labels=[_label(40)], partial=True))

    def test_a_dated_event_ahead_is_looked_at_daily_too(self):
        """25.12.2026: of 17 dated waits three had ended one to three days before, and
        nobody had looked, because the date freed them from it (owner 22.12.: daily)."""
        def stale(*comments):
            return cli_quals._stale_ops_wait_flagged(
                {7: {}}, now=NOW.timestamp(), self_login=ME,
                ages_fn=lambda n: cli_quals._ages_from_comments(list(comments), ME))
        self.assertEqual(stale(_wait(4)), {7})
        self.assertEqual(stale(_wait(4), _comment(4, "Ops-wait-target: service by 2026-12-24")), {7})
        self.assertEqual(stale(_wait(4), _comment(4, "Ops-wait-target: service by 2026-12-24"),
                               _comment(0, "Looked: PROD still runs v2.301, #7")), set())
        self.assertEqual(stale(_wait(4), _comment(4, "Ops-wait-target: service by 2026-12-21")), {7})

    def test_unread_comments_accuse_nobody(self):
        self.assertIsNone(opswait.unbacked_reason(None, NOW.timestamp()))


if __name__ == "__main__":
    unittest.main()
