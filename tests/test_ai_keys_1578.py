"""#1578: the overview of the paid AI keys reads OpenRouter's own accounting and never shows a key."""
import datetime as dt
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

import cli_ai_keys as ai  # noqa: E402

NOW = dt.datetime(2026, 12, 26, 9, 30, tzinfo=dt.timezone.utc)
KEYS = [
    {"name": "presenter-snv", "label": "sk-or-v1-abc...123", "hash": "h1", "usage": 11.5, "usage_monthly": 5.4, "limit": 10, "limit_reset": "monthly", "disabled": False},
    {"name": "old", "label": "sk-or-v1-fff...999", "hash": "h2", "usage": 2.0, "usage_monthly": 0, "limit": None, "limit_reset": None, "disabled": True},
]


class FakeRouter:
    """OpenRouter's answers, in the shapes of its documentation (26.12.2026)."""

    def __init__(self, rows=(), left=10.0, truncated=False, keys=KEYS):
        self.rows, self.left, self.truncated, self.keys, self.asked = list(rows), left, truncated, keys, []

    def __call__(self, path, body=None, method=None):
        self.asked.append((path, body))
        if method == "DELETE":
            self.deleted = path
            return {"deleted": True}
        if path == "/workspaces":
            return {"data": [{"id": "w1", "name": "presenter"}, {"id": "w2", "name": "odoo"}]}
        if path == "/keys" and body:
            return {"key": "sk-or-v1-" + "0a" * 32, "data": {"hash": "new"}}
        if path == "/credits":
            return {"data": {"total_credits": 40.0, "total_usage": 40.0 - self.left}}
        if path.startswith("/keys"):
            start = int(path.partition("offset=")[2] or 0)
            mine = self.keys if "workspace_id=w1" in path else []
            return {"data": mine[start:start + 100]}
        if path == "/analytics/query":
            return {"data": {"data": self.rows, "metadata": {"truncated": self.truncated}}}
        raise AssertionError(path)


class Overview(unittest.TestCase):
    def test_each_key_with_its_month_its_limit_and_its_state(self):
        text = ai.overview(FakeRouter())
        self.assertRegex(text, r"presenter-snv +11\.50 +5\.40 +10\.00 monthly")
        self.assertRegex(text, r"old +2\.00 +0\.00 +no limit +off")
        self.assertIn("credit left: 10.00 of 40.00 USD", text)

    def test_what_no_listed_key_spent_is_named(self):
        self.assertIn("spent by deleted keys or the chat: 16.50 USD", ai.overview(FakeRouter()))

    def test_the_part_of_a_key_openrouter_gives_is_not_shown(self):
        self.assertNotIn("sk-or", ai.overview(FakeRouter()))

    def test_more_than_a_hundred_keys_are_all_read(self):
        many = [dict(KEYS[0], name="k%d" % i, hash=str(i)) for i in range(230)]
        self.assertEqual(len(ai.keys(FakeRouter(keys=many))), 230)

    def test_each_key_names_its_workspace(self):
        self.assertRegex(ai.overview(FakeRouter()), r"presenter +presenter-snv")


class Spend(unittest.TestCase):
    ROWS = [{"api_key_id": "presenter-snv", "model": "google/gemini-3.8-flash", "total_usage": 3.2, "request_count": "96"},
            {"api_key_id": "presenter-snv", "model": "exa", "total_usage": "0.8", "request_count": 4}]

    def test_the_days_asked_for_are_whole_and_end_now(self):
        router = FakeRouter(self.ROWS)
        ai.spend(router, ["api_key_id", "model"], 30, NOW)
        body = router.asked[-1][1]
        self.assertEqual(body["time_range"], {"start": "2026-11-26T00:00:00Z", "end": "2026-12-26T09:30:00Z"})
        self.assertEqual(body["dimensions"], ["api_key_id", "model"])

    def test_numbers_that_come_as_text_are_counted(self):
        rows = ai.spend(FakeRouter(self.ROWS), ["api_key_id", "model"], 30, NOW)
        self.assertEqual([(r["total_usage"], r["request_count"]) for r in rows], [(3.2, 96), (0.8, 4)])

    def test_a_cut_answer_is_an_error_not_a_smaller_sum(self):
        with self.assertRaisesRegex(RuntimeError, "truncated"):
            ai.spend(FakeRouter(self.ROWS, truncated=True), ["model"], 30, NOW)


class Mint(unittest.TestCase):
    def test_the_new_key_goes_to_its_place_and_is_not_returned(self):
        router, got = FakeRouter(), []
        said = ai.mint(router, "presenter-snv", "presenter", 10.0, got.append)
        self.assertEqual(router.asked[-1], ("/keys", {"name": "presenter-snv", "workspace_id": "w1", "limit": 10.0, "limit_reset": "monthly"}))
        self.assertEqual(got, ["sk-or-v1-" + "0a" * 32])
        self.assertNotIn("0a0a", str(said))

    def test_a_key_that_did_not_arrive_is_deleted_again(self):
        def lost(value):
            raise OSError("no connection")
        router = FakeRouter()
        with self.assertRaises(OSError):
            ai.mint(router, "presenter-snv", "presenter", 10.0, lost)
        self.assertEqual(router.deleted, "/keys/new")

    def test_a_name_that_exists_is_not_made_twice(self):
        with self.assertRaisesRegex(RuntimeError, "exists"):
            ai.mint(FakeRouter(), "old", "presenter", 10.0, print)

    def test_an_unknown_workspace_is_named(self):
        with self.assertRaisesRegex(RuntimeError, "presenter, odoo"):
            ai.mint(FakeRouter(), "x", "nowhere", 10.0, print)


class Warning(unittest.TestCase):
    def test_a_week_of_credit_is_enough_less_is_a_warning(self):
        self.assertIsNone(ai.warning(left=8.0, last_week=7.0))
        self.assertIn("about 3 days", ai.warning(left=3.0, last_week=7.0))

    def test_an_empty_account_warns_even_when_nothing_is_spent_any_more(self):
        self.assertIn("empty", ai.warning(left=-0.05, last_week=0.0))

    def test_little_credit_and_no_spending_is_no_warning(self):
        self.assertIsNone(ai.warning(left=0.5, last_week=0.0))


if __name__ == "__main__":
    unittest.main()
