"""#881 — W-bucket convergence tags: `converge!` (target-miss or age ceiling)
and `no-target!` (parking without an `Ops-wait-target:` marker).

The freshness machinery (`stale!`) measures push recency but NOT convergence:
a daily cited comment resets `stale!` while the ticket rots indefinitely.
These tags close that loophole by demanding a VERDICT when a W member's
self-declared target date passes or when a member has been parked >14d with
no valid future target.

Tests cover:
  - `_OPS_WAIT_TARGET_RX` regex (valid/invalid/prose-mention/derivative)
  - `_comment_ops_wait_target()` (marker extraction from comment body)
  - `_converge_flagged()` (target-miss, age ceiling, future-target suppresses)
  - `_no_target_flagged()` (missing marker, immediate on park)
  - Tag precedence: converge! suppresses stale!, tacit/unpark suppress converge!
  - Fail-safe: gh errors / missing data → UNTAGGED
  - Summary line: `aged=` and `no-target=` fields
  - Watchdog `_flag_items`: CONVERGE and NO-TARGET clauses
"""
import time
import unittest


class TestOpsWaitTargetRegex(unittest.TestCase):
    """The `Ops-wait-target:` marker regex — line-anchored, colon-required,
    requires ` by YYYY-MM-DD` tail."""

    def _rx(self):
        import cli_quals
        return cli_quals._OPS_WAIT_TARGET_RX

    def test_valid_marker_parses(self):
        body = "Ops-wait-target: go-live montalu by 2026-09-15"
        m = self._rx().search(body)
        self.assertIsNotNone(m, "valid marker must match")
        self.assertEqual(m.group("date"), "2026-09-15")

    def test_marker_with_leading_whitespace(self):
        body = "  Ops-wait-target: client reply by 2026-10-01"
        m = self._rx().search(body)
        self.assertIsNotNone(m)
        self.assertEqual(m.group("date"), "2026-10-01")

    def test_mid_line_prose_no_match(self):
        body = "The Ops-wait-target: something by 2026-09-15 is set."
        m = self._rx().search(body)
        self.assertIsNone(m, "mid-line mention must NOT match")

    def test_derivative_no_match(self):
        body = "Ops-wait-target-draft: foo by 2026-09-15"
        m = self._rx().search(body)
        self.assertIsNone(m, "hyphenated derivative must NOT match")

    def test_missing_date_no_match(self):
        body = "Ops-wait-target: waiting for go-live"
        m = self._rx().search(body)
        self.assertIsNone(m, "date-less marker must NOT match")

    def test_multiline_finds_marker(self):
        body = "Some preamble\nOps-wait-target: release v2.185 by 2026-09-20\nmore text"
        m = self._rx().search(body)
        self.assertIsNotNone(m)
        self.assertEqual(m.group("date"), "2026-09-20")


class TestOwnTargetExtraction(unittest.TestCase):
    """_issue_comment_ages extracts own_target from the NEWEST own comment
    carrying a valid Ops-wait-target marker (newest comment-ts wins, NOT the
    date inside). Foreign-author markers are ignored."""

    def test_newest_comment_wins(self):
        """Two own comments with targets — newer comment's date wins."""
        import cli_quals
        comments = [
            {"createdAt": "2026-09-01T10:00:00Z",
             "author": {"login": "me"},
             "body": "Ops-wait-target: release v3 by 2026-12-31"},
            {"createdAt": "2026-09-03T10:00:00Z",
             "author": {"login": "me"},
             "body": "Ops-wait-target: client reply by 2026-09-15"},
        ]
        from unittest import mock
        import airuleset
        raw = '{"comments": %s}' % __import__("json").dumps(comments)
        with mock.patch.object(airuleset, "_gh_out", return_value=raw):
            result = cli_quals._issue_comment_ages(1, "me", None)
        self.assertEqual(result["own_target"], "2026-09-15",
                         "newer comment (2026-09-03) must win")

    def test_a_date_of_another_author_counts(self):
        """Like its `Waiting-on:` line, which counts from any author (#1522)."""
        import cli_quals
        comments = [
            {"createdAt": "2026-09-01T10:00:00Z",
             "author": {"login": "someone-else"},
             "body": "Ops-wait-target: foreign event by 2026-12-01"},
        ]
        from unittest import mock
        import airuleset
        raw = '{"comments": %s}' % __import__("json").dumps(comments)
        with mock.patch.object(airuleset, "_gh_out", return_value=raw):
            result = cli_quals._issue_comment_ages(1, "me", None)
        self.assertEqual(result["own_target"], "2026-12-01")


class TestConvergeFlagged(unittest.TestCase):
    """_converge_flagged: target-miss and age-ceiling prongs."""

    def _make_row(self, number, created_iso, labels=None):
        row = {"number": number, "createdAt": created_iso,
               "labels": labels or [{"name": "ops-wait"}]}
        return {number: row}

    def _ages_with_target(self, target_date_str):
        """Return an ages_fn that yields a target at the given date."""
        return lambda n: {"own": time.time(), "any": time.time(),
                          "own_cited": time.time(), "own_oldest": time.time(),
                          "own_final_reminder": None,
                          "own_target": target_date_str}

    def _ages_no_target(self):
        return lambda n: {"own": time.time(), "any": time.time(),
                          "own_cited": time.time(), "own_oldest": time.time(),
                          "own_final_reminder": None, "own_target": None}

    def _ages_failure(self):
        return lambda n: None

    def test_no_marker_15d_old_converge(self):
        """No target + 15 days old → converge!"""
        import cli_quals
        from datetime import datetime, timezone, timedelta
        old = (datetime.now(timezone.utc) - timedelta(days=15)).isoformat()
        rows = self._make_row(100, old)
        result = cli_quals._converge_flagged(rows, ages_fn=self._ages_no_target())
        self.assertIn(100, result)

    def test_no_marker_3d_old_no_converge(self):
        """No target + 3 days old → NOT converge! (under 14d ceiling)."""
        import cli_quals
        from datetime import datetime, timezone, timedelta
        recent = (datetime.now(timezone.utc) - timedelta(days=3)).isoformat()
        rows = self._make_row(200, recent)
        result = cli_quals._converge_flagged(rows, ages_fn=self._ages_no_target())
        self.assertNotIn(200, result)

    def test_future_target_suppresses_ceiling(self):
        """Valid future target + 20 days old → NOT converge!"""
        import cli_quals
        from datetime import datetime, timezone, timedelta
        old = (datetime.now(timezone.utc) - timedelta(days=20)).isoformat()
        future = (datetime.now(timezone.utc) + timedelta(days=5)).strftime("%Y-%m-%d")
        rows = self._make_row(300, old)
        result = cli_quals._converge_flagged(
            rows, ages_fn=self._ages_with_target(future))
        self.assertNotIn(300, result)

    def test_passed_target_converge(self):
        """Target date passed yesterday → converge!"""
        import cli_quals
        from datetime import datetime, timezone, timedelta
        created = (datetime.now(timezone.utc) - timedelta(days=5)).isoformat()
        yesterday = (datetime.now(timezone.utc) - timedelta(days=1)).strftime("%Y-%m-%d")
        rows = self._make_row(400, created)
        result = cli_quals._converge_flagged(
            rows, ages_fn=self._ages_with_target(yesterday))
        self.assertIn(400, result)

    def test_gh_error_untagged(self):
        """Fail-safe: gh error (ages_fn returns None) → UNTAGGED."""
        import cli_quals
        from datetime import datetime, timezone, timedelta
        old = (datetime.now(timezone.utc) - timedelta(days=20)).isoformat()
        rows = self._make_row(500, old)
        result = cli_quals._converge_flagged(rows, ages_fn=self._ages_failure())
        self.assertNotIn(500, result)

    def test_unparseable_created_untagged(self):
        """Fail-safe: missing/unparseable createdAt → UNTAGGED."""
        import cli_quals
        rows = self._make_row(600, "garbage")
        result = cli_quals._converge_flagged(rows, ages_fn=self._ages_no_target())
        self.assertNotIn(600, result)


class TestNoTargetFlagged(unittest.TestCase):
    """_no_target_flagged: immediate tag when no valid target marker exists."""

    def _make_row(self, number, created_iso="2026-09-01T00:00:00Z"):
        return {number: {"number": number, "createdAt": created_iso,
                         "labels": [{"name": "ops-wait"}]}}

    def _ages_no_target(self):
        return lambda n: {"own": time.time(), "any": time.time(),
                          "own_cited": time.time(), "own_oldest": time.time(),
                          "own_final_reminder": None, "own_target": None}

    def _ages_with_target(self, date_str):
        return lambda n: {"own": time.time(), "any": time.time(),
                          "own_cited": time.time(), "own_oldest": time.time(),
                          "own_final_reminder": None,
                          "own_target": date_str}

    def test_no_marker_tagged(self):
        """W member with no target marker → no-target!"""
        import cli_quals
        rows = self._make_row(100)
        result = cli_quals._no_target_flagged(rows, ages_fn=self._ages_no_target())
        self.assertIn(100, result)

    def test_with_marker_not_tagged(self):
        """W member WITH a valid target → NOT no-target!"""
        import cli_quals
        rows = self._make_row(200)
        result = cli_quals._no_target_flagged(
            rows, ages_fn=self._ages_with_target("2026-12-01"))
        self.assertNotIn(200, result)

    def test_gh_error_untagged(self):
        """Fail-safe: gh error → UNTAGGED."""
        import cli_quals
        rows = self._make_row(300)
        result = cli_quals._no_target_flagged(rows, ages_fn=lambda n: None)
        self.assertNotIn(300, result)


class TestSummaryLineConverge(unittest.TestCase):
    """_ops_wait_summary_line includes `aged=` and `no-target=`."""

    def test_summary_has_aged_and_no_target(self):
        import cli_quals_cmd
        ops_wait = {1: {"number": 1, "createdAt": "2026-08-01T00:00:00Z",
                        "labels": [{"name": "ops-wait"}]}}
        line = cli_quals_cmd._ops_wait_summary_line(
            ops_wait,
            stale_numbers=set(), recheck_numbers=set(),
            gk_handoff_numbers=set(), unpark_numbers=set(),
            tacit_wait_numbers=set(), tacit_close_numbers=set(),
            converge_numbers={1}, no_target_numbers={1})
        self.assertIn("aged=1", line)
        self.assertIn("no-target=1", line)


class TestConvergeAndStale(unittest.TestCase):
    """converge! says "decide now", stale! says "nobody was asked today": since #1522 both
    show, because only the push keeps an acceptance of weeks moving."""

    def test_a_due_push_shows_next_to_converge(self):
        """13 of 17 sent acceptances had no push for 21 to 75 days and none showed it (review)."""
        from unittest import mock
        import airuleset
        import cli_quals_cmd
        from datetime import datetime, timezone, timedelta
        old = (datetime.now(timezone.utc) - timedelta(days=20)).isoformat()
        ow = {100: {"number": 100, "createdAt": old,
                     "labels": [{"name": "ops-wait"}],
                     "title": "test convergence"}}
        # ages: no target (converge!), very old own_cited (stale!). Eight days, because only
        # working time counts: of 200000 s before a Sunday less than a day is left.
        week = time.time() - 8 * 86400
        ages = {"own": week, "any": week, "own_cited": week, "own_oldest": week,
                "own_final_reminder": None, "own_target": None}
        with mock.patch.object(airuleset, "_stream_self_login", lambda: "me"), \
                mock.patch.object(airuleset, "_issue_comment_ages",
                                  lambda n, *a, **k: ages), \
                mock.patch.object(airuleset, "resolve_authority",
                                  lambda cwd=None: "full"), \
                mock.patch.object(airuleset, "_watchdog_release_state_fetch",
                                  lambda cwd: None):
            sets = cli_quals_cmd._ops_wait_flag_sets(ow, "/r")
        stale, _recheck, _gkh, _unpark, _tw, _tc, converge, _nt, _dt = sets
        self.assertIn(100, converge, "member should be in converge set")
        self.assertIn(100, stale)

    def test_verdict_in_flight_suppresses_converge(self):
        """unpark?/gk-handoff!/tacit suppress converge!"""
        from unittest import mock
        import airuleset
        import cli_quals_cmd
        from datetime import datetime, timezone, timedelta
        old = (datetime.now(timezone.utc) - timedelta(days=20)).isoformat()
        # Member with gk-handoff label (a verdict-in-flight)
        ow = {200: {"number": 200, "createdAt": old,
                     "labels": [{"name": "ops-wait"},
                                {"name": "needs-gatekeeper"}],
                     "title": "gk-blocked ticket"}}
        ages = {"own": time.time() - 200000, "any": time.time() - 200000,
                "own_cited": time.time() - 200000,
                "own_oldest": time.time() - 200000,
                "own_final_reminder": None, "own_target": None}
        with mock.patch.object(airuleset, "_stream_self_login", lambda: "me"), \
                mock.patch.object(airuleset, "_issue_comment_ages",
                                  lambda n, *a, **k: ages), \
                mock.patch.object(airuleset, "resolve_authority",
                                  lambda cwd=None: "full"), \
                mock.patch.object(airuleset, "_watchdog_release_state_fetch",
                                  lambda cwd: None):
            sets = cli_quals_cmd._ops_wait_flag_sets(ow, "/r")
        _stale, _recheck, gkh, _unpark, _tw, _tc, converge, _nt, _dt = sets
        self.assertIn(200, gkh, "member should be in gk-handoff set")
        self.assertNotIn(200, converge, "gk-handoff! must suppress converge!")


class TestWatchdogFlagItems(unittest.TestCase):
    """watchdog/ops_wait_recheck.py _flag_items includes CONVERGE and
    NO-TARGET clauses."""

    def test_converge_clause_emitted(self):
        from watchdog.ops_wait_recheck import _flag_items
        members = [{"number": 1, "title": "test ticket", "stale": False,
                     "recheck": False, "release_landed": False,
                     "gk_handoff": False, "tacit_close": False,
                     "converge": True, "no_target": False}]
        items = _flag_items(members, release_landed=[])
        texts = " ".join(items)
        self.assertIn("CONVERGE", texts)

    def test_no_target_clause_emitted(self):
        from watchdog.ops_wait_recheck import _flag_items
        members = [{"number": 2, "title": "test ticket", "stale": False,
                     "recheck": False, "release_landed": False,
                     "gk_handoff": False, "tacit_close": False,
                     "converge": False, "no_target": True}]
        items = _flag_items(members, release_landed=[])
        texts = " ".join(items)
        self.assertIn("NO-TARGET", texts)


if __name__ == "__main__":
    unittest.main()
