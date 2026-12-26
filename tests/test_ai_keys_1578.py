"""#1578: the overview of the paid AI keys reads OpenRouter's own accounting and never shows a key."""
import contextlib
import datetime as dt
import hashlib
import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

import cli_ai_keys as ai  # noqa: E402
from watchdog import ai_credit as job  # noqa: E402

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
        said = ai.mint(router, "presenter-pp", "presenter", 10.0, got.append)
        self.assertEqual(router.asked[-1], ("/keys", {"name": "presenter-pp", "workspace_id": "w1", "limit": 10.0, "limit_reset": "monthly"}))
        self.assertEqual(got, ["sk-or-v1-" + "0a" * 32])
        self.assertNotIn("0a0a", str(said))

    def test_a_key_that_did_not_arrive_is_deleted_again(self):
        def lost(value):
            raise OSError("no connection")
        router = FakeRouter()
        with self.assertRaises(OSError):
            ai.mint(router, "presenter-pp", "presenter", 10.0, lost)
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
        self.assertIn("less than a day", ai.warning(left=0.4, last_week=7.0))

    def test_an_empty_account_warns_even_when_nothing_is_spent_any_more(self):
        self.assertIn("empty", ai.warning(left=-0.05, last_week=0.0))

    def test_little_credit_and_no_spending_is_no_warning(self):
        self.assertIsNone(ai.warning(left=0.5, last_week=0.0))


class Places(unittest.TestCase):
    KNOWN = {"fa8ad1f3": {"who": "presenter", "where": ["dev2:/etc/presenter/", "dev1:/etc/presenter-prba/"]}}

    def test_a_key_in_its_own_place_is_fine(self):
        self.assertEqual(ai.misplaced([("dev2", "fa8ad1f3", "/etc/presenter/ai.env")], self.KNOWN), [])

    def test_a_key_of_one_project_in_another_is_named(self):
        self.assertEqual(ai.misplaced([("dev1", "fa8ad1f3", "/home/songplayer/x.env")], self.KNOWN),
                         [("presenter", "fa8ad1f3", "dev1", "/home/songplayer/x.env")])

    def test_a_key_nobody_has_registered_is_named(self):
        self.assertEqual(ai.misplaced([("dev1", "0badf00d", "/home/a/.env")], self.KNOWN), [("unknown", "0badf00d", "dev1", "/home/a/.env")])

    def test_the_search_finds_a_key_and_prints_no_part_of_it(self):
        key = "sk-or-v1-" + "0123456789abcdef" * 4
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "x").mkdir()
            (Path(d) / "x" / "ai.env").write_text("OPENROUTER_API_KEY=" + key + "\n")
            (Path(d) / "x" / "note.md").write_text("no key here\n")
            out = subprocess.run([sys.executable, "-", d], input=ai.SEARCH, capture_output=True, text=True, check=True).stdout
        self.assertEqual(out, "%s %s/x/ai.env\n" % (hashlib.sha256(key.encode()).hexdigest()[:8], d))

    def run_command(self, *argv):
        """The command itself, with the search and the list of places replaced."""
        filed = []
        with tempfile.TemporaryDirectory() as d:
            known = Path(d) / "known.json"
            known.write_text(json.dumps(self.KNOWN))
            with mock.patch.object(ai, "PLACES", str(known)), \
                    mock.patch.object(ai, "search", lambda hosts: [("dev1", "fa8ad1f3", "/home/songplayer/private.env")]), \
                    mock.patch.object(ai, "file_once", lambda gh, title, body, label=None: filed.append(body) or "filed"), \
                    contextlib.redirect_stdout(io.StringIO()) as out:
                rc = ai.main(["where", *argv])
        return rc, out.getvalue(), filed

    def test_the_command_shows_the_file_and_fails(self):
        rc, out, filed = self.run_command()
        self.assertEqual((rc, filed), (1, []))
        self.assertIn("presenter's key fa8ad1f3 lies in dev1:/home/songplayer/private.env", out)

    def test_the_public_ticket_names_project_and_box_but_not_the_file(self):
        rc, _out, (body,) = self.run_command("--ticket")
        self.assertEqual(rc, 0)
        self.assertIn("- [ ] presenter's key fa8ad1f3 on dev1", body)
        self.assertNotIn("private.env", body)

    def test_a_box_that_does_not_answer_is_an_error_not_a_clean_result(self):
        def run(argv, **kw):
            return subprocess.CompletedProcess(argv, 255, "", "timed out")
        with self.assertRaisesRegex(RuntimeError, "dev1"):
            ai.search([{"name": "dev1", "host": "192.0.2.1", "identity": "~/k"}], run=run)


class DailyJob(unittest.TestCase):
    DAY = 86400

    def gh(self, open_titles=()):
        self.calls = []

        def run(argv):
            self.calls.append(argv)
            if argv[:2] == ["issue", "list"]:
                return 0, json.dumps([{"number": 7, "title": t} for t in open_titles])
            return 0, ""
        return run

    def run_job(self, left, week, open_titles=(), state=None, present=True):
        self.started = []
        rows = [{"api_key_id": "presenter", "total_usage": week, "request_count": 3}]
        return job.run_job(1798275600.0, {} if state is None else state, ask=FakeRouter(rows, left=left), gh=self.gh(open_titles),
                           launch=lambda *a: self.started.append(a) or (True, "started"), present=present)

    def created(self):
        return [c for c in self.calls if c[:2] == ["issue", "create"]]

    def test_little_credit_becomes_one_ticket_the_owner_sees(self):
        self.run_job(left=1.0, week=7.0)
        (argv,) = self.created()
        self.assertIn(job.TITLE, argv)
        self.assertIn("needs-owner-action", argv)
        self.assertRegex(" ".join(argv), r"lasts about 1 day\.")

    def test_an_open_ticket_is_not_filed_twice(self):
        self.run_job(left=1.0, week=7.0, open_titles=[job.TITLE])
        self.assertEqual(self.created(), [])

    def test_enough_credit_files_nothing(self):
        self.run_job(left=30.0, week=3.0)
        self.assertEqual(self.created(), [])

    def test_it_asks_once_a_day_and_searches_once_a_week(self):
        state = {}
        self.run_job(30.0, 3.0, state=state)
        self.assertEqual(len(self.started), 1)
        self.assertEqual(self.run_job(1.0, 7.0, state=state), [])
        self.assertEqual((self.created(), self.started), ([], []))
        self.assertEqual(state[job.STATE_KEY], {"credit": 1798275600.0 + self.DAY, "places": 1798275600.0 + 7 * self.DAY})

    def test_a_failed_reading_is_tried_again_in_an_hour_and_is_loud(self):
        state = {}

        def broken(path, body=None, method=None):
            raise RuntimeError("OpenRouter /credits: 500")
        with self.assertRaises(RuntimeError):
            job.run_job(0.0, state, ask=broken, gh=self.gh(), launch=None, present=True)
        self.assertEqual(state[job.STATE_KEY]["credit"], 3600.0)

    def test_a_box_without_the_management_key_does_nothing(self):
        self.assertEqual(self.run_job(1.0, 7.0, present=False), [])
        self.assertEqual(self.calls, [])

    def test_the_watchdog_runs_it_only_when_it_is_switched_on(self):
        import inspect

        import airuleset
        import watchdog as wd
        self.assertIs(inspect.signature(wd.run_once).parameters["ai_credit_enabled"].default, False)
        self.assertIn("ai_credit_enabled=True", inspect.getsource(airuleset.cmd_watchdog))
        self.assertIn('_add("ai_credit", lambda: ai_credit_enabled and not box_paused', inspect.getsource(wd.run_once))


if __name__ == "__main__":
    unittest.main()
