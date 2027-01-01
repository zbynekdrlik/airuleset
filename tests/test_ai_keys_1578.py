"""#1578: the overview of the paid AI keys, the warning before the credit ends, the search for misplaced keys."""
import contextlib
import datetime as dt
import hashlib
import io
import json
import os
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

import cli_ai_keys as ai  # noqa: E402
import watchdog  # noqa: E402
from watchdog import ai_credit as job  # noqa: E402
from watchdog import disk_guard_exhausted, user_unit  # noqa: E402

NOW = dt.datetime(2026, 12, 26, 9, 30, tzinfo=dt.timezone.utc)
KEYS = [
    {"name": "presenter-snv", "label": "sk-or-v1-abc...123", "hash": "8b848bc6ff", "usage": 11.5, "usage_monthly": 5.4, "limit": 10, "limit_reset": "monthly", "disabled": False},
    {"name": "old", "label": "sk-or-v1-fff...999", "hash": "de75cc73ff", "usage": 2.0, "usage_monthly": 0, "limit": None, "limit_reset": None, "disabled": True},
]
NEW = "sk-or-v1-" + "0a" * 32


class FakeRouter:
    """OpenRouter's answers, in the shapes of its documentation (26.12.2026)."""

    def __init__(self, rows=(), left=10.0, truncated=False, keys=KEYS, no_delete=False):
        self.rows, self.left, self.truncated, self.keys, self.asked = list(rows), left, truncated, keys, []
        self.deleted, self.no_delete = None, no_delete

    def __call__(self, path, body=None, method=None):
        self.asked.append((path, body))
        if method == "DELETE":
            if self.no_delete:
                raise RuntimeError("OpenRouter /keys: 500")
            self.deleted = path
            return {"deleted": True}
        if path == "/workspaces":
            return {"data": [{"id": "w1", "name": "presenter"}, {"id": "w2", "name": "odoo"}]}
        if path == "/keys" and body:
            return {"key": NEW, "data": {"hash": "a69425ec99"}}
        if path == "/credits":
            return {"data": {"total_credits": 40.0, "total_usage": 40.0 - self.left}}
        if path.startswith("/keys"):
            start = int(path.partition("offset=")[2] or 0)
            mine = self.keys if "workspace_id=w1" in path else []
            return {"data": mine[start:start + 100]}
        if path == "/analytics/query":
            return {"data": {"data": self.rows, "metadata": {"truncated": self.truncated}}}
        raise AssertionError(path)


class FakeGh:
    def __init__(self, open_titles=(), broken=""):
        self.open_titles, self.broken, self.calls = open_titles, broken, []

    def __call__(self, argv):
        self.calls.append(argv)
        if self.broken and argv[1] == self.broken:
            return 1, "no connection"
        return 0, json.dumps([{"number": 7, "title": t} for t in self.open_titles]) if argv[1] == "list" else "https://x/8\n"

    def did(self, what):
        return [c for c in self.calls if c[1] == what]


class Router(unittest.TestCase):
    """The one place that talks to OpenRouter."""

    def ask(self, content, *args, **kw):
        with tempfile.TemporaryDirectory() as d:
            key = Path(d) / "key"
            key.write_bytes(content)
            with mock.patch.object(ai, "KEY_FILE", str(key)), \
                    mock.patch.object(ai.urllib.request, "urlopen", return_value=io.BytesIO(b'{"data": 1}')) as opened:
                answer = ai.router(*args, **kw)
        return answer, opened.call_args[0][0]

    def test_it_sends_the_body_the_method_and_the_key(self):
        answer, request = self.ask(b"k1\n", "/keys/h", {"limit": 5}, method="PATCH")
        self.assertEqual(answer, {"data": 1})
        self.assertEqual((request.full_url, request.get_method(), json.loads(request.data)), (ai.API + "/keys/h", "PATCH", {"limit": 5}))
        self.assertEqual(request.get_header("Authorization"), "Bearer k1")
        self.assertEqual(self.ask(b"k1", "/credits")[1].get_method(), "GET")

    def test_a_damaged_key_file_does_not_put_the_key_into_the_error(self):
        for content in (b"secretA\nsecretB\n", b"\xef\xbb\xbfsecretA\n", b""):
            with self.assertRaises(RuntimeError) as e:
                self.ask(content, "/credits")
            self.assertNotIn("secret", str(e.exception))


class Overview(unittest.TestCase):
    def test_each_key_with_its_month_its_limit_and_its_state(self):
        text = ai.overview(FakeRouter())
        self.assertRegex(text, r"presenter +presenter-snv +8b848bc6 +11\.50 +5\.40 +10\.00 monthly\n")
        self.assertRegex(text, r"old +de75cc73 +2\.00 +0\.00 +no limit +off")
        self.assertIn("credit left: 10.00 of 40.00 USD", text)

    def test_what_no_listed_key_spent_is_named(self):
        self.assertIn("spent by deleted keys or the chat: 16.50 USD", ai.overview(FakeRouter()))

    def test_the_part_of_a_key_openrouter_gives_is_not_shown(self):
        self.assertNotIn("sk-or", ai.overview(FakeRouter()))

    def test_more_than_a_hundred_keys_are_all_read(self):
        many = [dict(KEYS[0], name="k%d" % i, hash=str(i)) for i in range(230)]
        self.assertEqual(len(ai.keys(FakeRouter(keys=many))), 230)


class Spend(unittest.TestCase):
    ROWS = [{"api_key_id": "presenter-snv", "model": "google/gemini-3.8-flash", "total_usage": 3.2, "request_count": "96"},
            {"api_key_id": "presenter-snv", "model": "exa", "total_usage": "0.8", "request_count": 4}]

    def test_the_days_asked_for_are_whole_and_end_now(self):
        router = FakeRouter(self.ROWS)
        ai.spend(router, ["api_key_id", "model"], 30, NOW)
        body = router.asked[-1][1]
        self.assertEqual(body["time_range"], {"start": "2026-11-26T00:00:00Z", "end": "2026-12-26T09:30:00Z"})
        self.assertEqual(body["dimensions"], ["api_key_id", "model"])
        self.assertNotIn("granularity", body)

    def test_by_date_means_by_day(self):
        router = FakeRouter()
        ai.spend(router, ["date", "model"], 30, NOW)
        self.assertEqual((router.asked[-1][1]["granularity"], router.asked[-1][1]["dimensions"]), ("day", ["model"]))

    def test_numbers_that_come_as_text_are_counted(self):
        rows = ai.spend(FakeRouter(self.ROWS), ["api_key_id", "model"], 30, NOW)
        self.assertEqual([(r["total_usage"], r["request_count"]) for r in rows], [(3.2, 96), (0.8, 4)])

    def test_a_cut_answer_is_an_error_not_a_smaller_sum(self):
        with self.assertRaisesRegex(RuntimeError, "truncated"):
            ai.spend(FakeRouter(self.ROWS, truncated=True), ["model"], 30, NOW)


class Soniox(unittest.TestCase):
    """Soniox counts per account, not per key: the tag a request carries says whose it was."""
    NOW = dt.datetime(2026, 12, 29, 12, 0, tzinfo=dt.timezone.utc)

    @staticmethod
    def call(tag, model, usd):
        return {"client_reference_id": tag, "model": model, "cost_usd": usd, "request_scope": "api"}

    def pages(self, *pages):
        asked = []

        def get(path, **query):
            asked.append((path, dict(query)))
            n = int(query.get("cursor") or 0)
            return {"usage_logs": pages[n], "next_page_cursor": str(n + 1) if n + 1 < len(pages) else None}
        return get, asked

    def test_the_spend_is_added_up_by_tag_and_kind_over_all_pages(self):
        get, asked = self.pages(
            [self.call("presenter study", "tts-rt-v2", "1.5"), self.call("", "stt-async-v5", "0.25")],
            [self.call("presenter study", "tts-rt-v2", "0.5"), self.call("", "stt-async-v6", "0.25")])
        self.assertEqual(ai.soniox(get, 30, self.NOW), [("presenter study", "tts-rt", 2, 2.0), ("no tag", "stt-async", 2, 0.5)])
        window = {"start_time": "2026-11-29T00:00:00Z", "end_time": "2026-12-29T12:00:00Z", "limit": 1000}
        self.assertEqual(asked, [("/usage-logs", window), ("/usage-logs", dict(window, cursor="1"))])

    def test_a_cursor_that_stands_still_is_no_sum(self):
        def stuck(path, **query):
            return {"usage_logs": [self.call("a", "stt-rt-v6", None)], "next_page_cursor": "same"}
        with self.assertRaisesRegex(RuntimeError, "too small"):
            ai.soniox(stuck, 30, self.NOW)

    def test_the_overview_names_who_and_how_much_together(self):
        text = ai.soniox_text([("Vlastne", "presenter study", "tts-rt", 2, 2.0), ("Vlastne", "no tag", "stt-async", 1, 0.25)], 30)
        self.assertRegex(text, r"Vlastne +presenter study +tts-rt +2 +2\.00\n")
        self.assertRegex(text, r"together +3 +2\.25$")

    def test_a_busy_answer_is_asked_again_and_another_error_is_not(self):
        def busy(code):
            return ai.urllib.error.HTTPError("https://x", code, "no", {}, io.BytesIO(b"slow down"))
        with mock.patch.object(ai.time, "sleep") as slept:
            with mock.patch.object(ai.urllib.request, "urlopen", side_effect=[busy(429), io.BytesIO(b'{"a": 1}')]) as opened:
                self.assertEqual(ai.soniox_get("k1", "/usage-logs", limit=1000), {"a": 1})
            self.assertEqual(opened.call_args[0][0].full_url, "https://api.soniox.com/v1/usage-logs?limit=1000")
            self.assertEqual(opened.call_args[0][0].get_header("Authorization"), "Bearer k1")
            self.assertEqual(slept.call_count, 1)
            for faults, asked in (([busy(403)], 1), ([busy(429) for _ in range(9)], 8), ([TimeoutError("timed out")], 1)):
                with mock.patch.object(ai.urllib.request, "urlopen", side_effect=faults) as opened:
                    with self.assertRaisesRegex(RuntimeError, "Soniox /usage-logs") as e:
                        ai.soniox_get("k1", "/usage-logs")
                self.assertEqual(opened.call_count, asked)
                self.assertNotIn("k1", str(e.exception))

    def test_the_footer_does_not_load_what_only_soniox_needs(self):
        code = "import sys, cli_ai_keys; print(sorted(set(sys.modules) & {'asyncio', 'cli_webterm_voice_key'}))"
        self.assertEqual(subprocess.run([sys.executable, "-c", code], cwd=REPO, capture_output=True, text=True).stdout.strip(), "[]")

    def test_the_command_shows_soniox_under_openrouter_and_openrouter_alone_when_soniox_is_silent(self):
        def org(path, **_k):
            return {"projects": [{"id": "p", "name": "Vlastne"}], "api_keys": [], "id": "k", "key": "k1", "available_balance_usd": "4.31", "total": {"total_cost_usd": "0.4"},
                    "autopay_enabled": False, "has_payment_error": False, "invoice_billing_enabled": False, "balance_exhausted": False}

        def run(get):
            out = io.StringIO()
            with tempfile.TemporaryDirectory() as d, mock.patch.object(ai, "SONIOX_READ", d + "/read.json"), mock.patch.object(ai, "soniox_org", lambda path, *a: org(path)), \
                    mock.patch.object(ai, "router", FakeRouter()), mock.patch.object(ai, "soniox_get", lambda key, *a, **k: get(*a, **k)), contextlib.redirect_stdout(out):
                rc = ai.main([])
            return rc, out.getvalue()
        get, asked = self.pages([self.call("wall", "stt-rt-v6", "0.5")])
        rc, text = run(get)
        self.assertEqual(rc, 0)
        start, end = (dt.datetime.fromisoformat(asked[0][1][k]) for k in ("start_time", "end_time"))
        self.assertEqual((end - start).days, 30)
        self.assertRegex(text, r"(?s)credit left: .*Vlastne +wall +stt-rt +1 +0\.50.*Soniox credit left: 4\.31 USD")

        def silent(path, **query):
            raise RuntimeError("Soniox /usage-logs: 503")
        rc, text = run(silent)
        self.assertEqual(rc, 1)
        self.assertRegex(text, r"(?s)credit left: .*Soniox /usage-logs: 503")


class Mint(unittest.TestCase):
    def test_the_new_key_goes_to_its_place_and_is_not_returned(self):
        router, got = FakeRouter(), []
        said = ai.mint(router, "presenter-pp", "presenter", 10.0, got.append)
        self.assertEqual(router.asked[-1], ("/keys", {"name": "presenter-pp", "workspace_id": "w1", "limit": 10.0, "limit_reset": "monthly"}))
        self.assertEqual((got, said), ([NEW], "a69425ec"))

    def test_a_key_that_did_not_arrive_is_deleted_again(self):
        def lost(value):
            raise OSError("no connection")
        router = FakeRouter()
        with self.assertRaises(OSError):
            ai.mint(router, "presenter-pp", "presenter", 10.0, lost)
        self.assertEqual(router.deleted, "/keys/a69425ec99")
        with self.assertRaisesRegex(RuntimeError, "presenter-pp .*a69425ec.* still active"):
            ai.mint(FakeRouter(no_delete=True), "presenter-pp", "presenter", 10.0, lost)

    def test_a_name_that_exists_is_not_made_twice(self):
        with self.assertRaisesRegex(RuntimeError, "exists"):
            ai.mint(FakeRouter(), "old", "presenter", 10.0, print)

    def test_an_unknown_workspace_is_named(self):
        with self.assertRaisesRegex(RuntimeError, "presenter, odoo"):
            ai.mint(FakeRouter(), "x", "nowhere", 10.0, print)

    def test_a_file_is_written_once_and_only_its_owner_can_read_it(self):
        with tempfile.TemporaryDirectory() as d:
            def ssh(argv, input, text, check):           # the values have a space: no random folder name holds one
                self.assertEqual(argv[-2], "newlevel@100.82.64.27")
                self.assertNotIn(input.strip(), " ".join(argv))
                return subprocess.run(["bash", "-c", argv[-1]], input=input, text=text, check=check, env={"HOME": d, "PATH": os.environ["PATH"]}, stderr=subprocess.DEVNULL)
            deliver = ai.to_file("newlevel@100.82.64.27:~/a b", run=ssh)
            deliver("ONE KEY")
            self.assertEqual((Path(d) / "a b").read_text(), "ONE KEY\n")
            self.assertEqual(stat.S_IMODE((Path(d) / "a b").stat().st_mode), 0o600)
            with self.assertRaises(subprocess.CalledProcessError):
                deliver("TWO KEY")
            self.assertEqual((Path(d) / "a b").read_text(), "ONE KEY\n")

    def made(self, *target):
        """The command itself; the target that got the key and the list of places afterwards."""
        got = []
        with tempfile.TemporaryDirectory() as d:
            places = Path(d) / "places.json"
            places.write_text('{"fa8ad1f3": {"who": "presenter", "where": []}}')
            with mock.patch.object(ai, "PLACES", str(places)), mock.patch.object(ai, "router", FakeRouter()), \
                    mock.patch.object(ai, "to_file", lambda t, **k: lambda v: got.append(("file", t))), \
                    mock.patch.object(ai, "to_secret", lambda t: lambda v: got.append(("secret", t))), \
                    contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(ai.main(["mint", "presenter-pp", "--workspace", "presenter", "--limit", "5", *target]), 0)
            self.assertEqual(stat.S_IMODE(places.stat().st_mode), 0o600)
            known = json.loads(places.read_text())
        self.assertIn("fa8ad1f3", known)
        return got, known["a69425ec"]

    def test_no_key_is_made_when_it_could_not_be_registered(self):
        router = FakeRouter()
        with tempfile.TemporaryDirectory() as d, mock.patch.object(ai, "PLACES", d + "/none.json"), mock.patch.object(ai, "router", router):
            with self.assertRaises(OSError):
                ai.main(["mint", "x", "--workspace", "presenter", "--limit", "5", "--secret", "o/r:N"])
        self.assertEqual(router.asked, [])

    def test_a_key_registered_meanwhile_by_another_run_stays(self):
        with tempfile.TemporaryDirectory() as d:
            places = Path(d) / "places.json"
            places.write_text("{}")

            def deliver(target):
                return lambda value: places.write_text('{"11111111": {"who": "other", "where": []}}')
            with mock.patch.object(ai, "PLACES", str(places)), mock.patch.object(ai, "router", FakeRouter()), \
                    mock.patch.object(ai, "to_secret", deliver), contextlib.redirect_stdout(io.StringIO()):
                ai.main(["mint", "x", "--workspace", "presenter", "--limit", "5", "--secret", "o/r:N"])
            self.assertEqual(sorted(json.loads(places.read_text())), ["11111111", "a69425ec"])

    def test_the_new_key_is_registered_with_its_place(self):
        self.assertEqual(self.made("--to", "newlevel@100.82.64.27:~/x/key"),
                         ([("file", "newlevel@100.82.64.27:~/x/key")], {"who": "presenter-pp", "where": ["dev2:/home/newlevel/x/key"]}))
        self.assertEqual(self.made("--to", "root@100.82.64.27:~/key")[1]["where"], ["dev2:/root/key"])
        self.assertEqual(self.made("--secret", "o/r:NAME"), ([("secret", "o/r:NAME")], {"who": "presenter-pp", "where": []}))


class Warning(unittest.TestCase):
    def test_a_week_of_credit_is_enough_less_is_a_warning(self):
        self.assertIsNone(ai.warning(left=7.0, last_week=7.0))
        self.assertIn("about 6 days", ai.warning(left=6.9, last_week=7.0))
        self.assertIn("less than a day", ai.warning(left=0.4, last_week=7.0))

    def test_an_empty_account_warns_even_when_nothing_is_spent_any_more(self):
        self.assertIn("empty", ai.warning(left=-0.05, last_week=0.0))

    def test_the_last_two_dollars_are_always_a_warning(self):
        """An empty account spends nothing: a week later the little that is left would look like enough."""
        self.assertIn("0.30 USD", ai.warning(left=0.3, last_week=0.0))
        self.assertIn("1.90 USD", ai.warning(left=1.9, last_week=0.1))
        self.assertIsNone(ai.warning(left=2.0, last_week=0.1))


class TheTicket(unittest.TestCase):
    """One open ticket per title that always says how it is now."""

    def test_new_then_changed_then_closed(self):
        gh = FakeGh()
        ai.ticket(gh, "T", "body")
        self.assertEqual(gh.did("create"), [["issue", "create", "-R", disk_guard_exhausted.REPO, "--title", "T", "--body", "body"]])
        gh = FakeGh(["T"])
        ai.ticket(gh, "T", "new body")
        self.assertEqual((gh.did("create"), gh.did("edit")), ([], [["issue", "edit", "7", "-R", disk_guard_exhausted.REPO, "--body", "new body"]]))
        ai.ticket(gh, "T", None)
        self.assertEqual(gh.did("close")[0][2], "7")
        gh = FakeGh()
        ai.ticket(gh, "T", None)
        self.assertEqual([c[1] for c in gh.calls], ["list"])

    def test_a_failed_gh_is_an_error(self):
        for broken in ("list", "create"):
            with self.assertRaisesRegex(RuntimeError, broken):
                ai.ticket(FakeGh(broken=broken), "T", "body")


class Search(unittest.TestCase):
    """The program that runs as root on every box, here on a small tree."""
    KEY = "sk-or-v1-" + "0123456789abcdef" * 4
    SONIOX = "4f9a1c7be2d8035566aa77bb88cc99dd00ee11ff2233445566778899aabbccd1"

    def found(self, files, links=()):
        with tempfile.TemporaryDirectory() as d:
            for name, text in files.items():
                (Path(d) / name).parent.mkdir(parents=True, exist_ok=True)
                (Path(d) / name).write_text(text)
            for link, target in links:
                (Path(d) / link).symlink_to(Path(d) / target)
            r = subprocess.run([sys.executable, "-", d + "/root"], input=ai.SEARCH, capture_output=True, text=True, check=True)
            self.assertNotIn(self.KEY, r.stdout + r.stderr)
            return sorted(line.replace(d + "/", "") for line in r.stdout.splitlines())

    @staticmethod
    def fp(key):
        return hashlib.sha256(key.encode()).hexdigest()[:8]

    def test_a_key_is_found_wherever_it_lies(self):
        line = "OPENROUTER_API_KEY=%s\n" % self.KEY
        for name in ("root/x/ai.env", "root/x/ecosystem.config.js", "root/a/devel/projects/shop/.env", "root/a/images/.env"):
            self.assertEqual(self.found({name: line, "root/note.md": "no key here\n"}), ["%s %s" % (self.fp(self.KEY), name)])

    def test_the_keys_of_the_other_services_too(self):
        self.assertEqual(self.found({"root/a.env": 'SONIOX_API_KEY="%s"\n' % self.SONIOX, "root/.secrets/listen-soniox-api-key": self.SONIOX + "\n"}),
                         ["%s root/.secrets/listen-soniox-api-key" % self.fp(self.SONIOX), "%s root/a.env" % self.fp(self.SONIOX)])

    def test_a_key_without_a_shape_of_its_own_is_found_by_its_name(self):
        for name, line in ((".bashrc", "export SONIOX_API_KEY=%s"), ("run.sh", "SONIOX_API_KEY='%s' ./x"), ("default", "SONIOX_API_KEY=%s"),
                           ("a.toml", 'soniox_api_key = "%s"'), ("a.json", '{"sonioxApiKey": "%s"}'),
                           ("b.toml", 'SONIOX_API_KEY                    = "%s"'), ("a.yaml", "soniox-api-key: %s"),
                           ("c.toml", '[soniox]\napi_key = "%s"'), ("b.json", '{"soniox": {"apiKey": "%s"}}'), (".env.d/ai.txt", "SONIOX_API_KEY=%s")):
            self.assertEqual(self.found({"root/" + name: line % self.SONIOX + "\n"}), ["%s root/%s" % (self.fp(self.SONIOX), name)])

    def test_a_long_run_of_one_word_does_not_hold_it_up(self):
        began = time.monotonic()
        self.found({"root/a.json": "OPENAI" * 33000})
        self.assertLess(time.monotonic() - began, 5)

    def test_a_model_name_and_an_example_are_no_keys(self):
        self.assertEqual(self.found({"root/a.env": "ANTHROPIC_MODEL=claude-opus-5-6-and-some-more-text-1\nOPENAI_API_KEY=your-key-goes-here-0123456789abcdef\n"
                                                   "OPENROUTER_API_KEY=sk-or-v1-%s\n" % ("0" * 64)}), [])

    def test_conversations_plugins_and_what_a_browser_kept_are_not_read(self):
        """A plugin's tests hold invented keys, a browser the public ones of the pages it opened."""
        for path in (".claude/projects/x/s.jsonl", ".claude/plugins/marketplaces/m/a_test.go", "p/.playwright-mcp/console.log", "p/chrome-profile/x.ldb"):
            self.assertEqual(self.found({"root/a/" + path: self.KEY}), [], path)

    def test_a_home_that_was_moved_behind_a_link_is_searched(self):
        self.assertEqual(self.found({"disk/runner/.env": self.KEY, "root/x": ""}, [("root/runner", "disk/runner")]), ["%s disk/runner/.env" % self.fp(self.KEY)])
        self.assertEqual(self.found({"disk/s/.env": self.KEY, "root/x": ""}, [("root/simap1", "disk/s")]), [])

    def test_what_a_build_wrote_is_left_out_whatever_its_folder_is_called(self):
        tree = {"root/target-win/" + name: self.KEY for name in ("d/x.env", "y.env")}
        inside, beside = ("%s %s" % (self.fp(self.KEY), path) for path in tree)
        for marker, text, left in (("CACHEDIR.TAG", "Signature: 8a477f597d28d172789f06886806bc55\n", [beside]), (".rustc_info.json", "{}", [beside]),
                                   ("CACHEDIR.TAG", "", [inside, beside]), ("a.txt", "x", [inside, beside])):
            self.assertEqual(self.found({**tree, "root/target-win/" + marker: text}), left, (marker, text))

    def test_the_servers_are_searched_at_the_same_time(self):
        together = threading.Barrier(3, timeout=10)

        def run(argv, **kw):
            together.wait()
            return subprocess.CompletedProcess(argv, 0, "aaaaaaaa /x\n", "")
        hosts = [{"name": n, "host": n, "identity": "k"} for n in ("a", "b")]
        self.assertEqual(ai.search(hosts, run=run), ([(n, "aaaaaaaa", "/x") for n in ("a", "b", "controller")], []))

    def test_a_line_break_in_a_file_name_breaks_nothing(self):
        for odd in "\n\r\f\x85\u2028":
            self.assertEqual(self.found({"root/a%sb/x.env" % odd: self.KEY}), ["%s root/a?b/x.env" % self.fp(self.KEY)])


class Places(unittest.TestCase):
    KNOWN = {"fa8ad1f3": {"who": "presenter", "where": ["dev2:/etc/presenter/", "dev1:/etc/presenter-prba/"]}, "2b621ec0": {"who": "an example", "where": [""]}}
    HOSTS = [{"name": "dev1", "host": "192.0.2.1", "identity": "~/k", "admin_user": "newlevel", "sudo": True}, {"name": "gk", "host": "192.0.2.2", "identity": "~/k"}]

    def test_what_lies_outside_its_places_is_named(self):
        found = [("dev2", "fa8ad1f3", "/etc/presenter/ai.env"), ("dev1", "fa8ad1f3", "/etc/presenter/ai.env"),
                 ("dev1", "0badf00d", "/home/a/.env"), ("gk", "2b621ec0", "/anywhere")]
        self.assertEqual(ai.misplaced(found, self.KNOWN), [("presenter", "fa8ad1f3", "dev1", "/etc/presenter/ai.env"), ("unregistered", "0badf00d", "dev1", "/home/a/.env")])

    def test_every_box_and_the_controller_are_searched_as_root(self):
        asked = []

        def run(argv, **kw):
            asked.append((argv[-2:] if argv[0] == "ssh" else argv, kw["input"] == ai.SEARCH))
            return subprocess.CompletedProcess(argv, 0, "fa8ad1f3 /a b.env\n", "")
        found, silent = ai.search(self.HOSTS, run=run)
        gentle = "nice -n 15 ionice -c3 python3 -"
        self.assertCountEqual(asked, [(["newlevel@192.0.2.1", "sudo -n " + gentle], True), (["root@192.0.2.2", gentle], True), (["sudo", "-n", *gentle.split()], True)])
        self.assertEqual((found, silent), ([(b, "fa8ad1f3", "/a b.env") for b in ("dev1", "gk", "controller")], []))

    def test_an_answer_that_is_no_utf8_costs_nothing(self):
        def run(argv, **kw):
            return subprocess.run([sys.executable, "-c", "import sys; sys.stdout.buffer.write(b'fa8ad1f3 /caf\\xe9\\n')"], **kw)
        found, silent = ai.search(self.HOSTS[:1], run=run)
        self.assertEqual((found[0], silent), (("dev1", "fa8ad1f3", "/caf\ufffd"), []))

    def test_a_box_that_does_not_answer_is_named_and_the_others_are_searched(self):
        def run(argv, **kw):
            if "root@192.0.2.2" in argv:
                raise subprocess.TimeoutExpired(argv, 1)
            return subprocess.CompletedProcess(argv, 255 if argv[0] == "ssh" else 0, "fa8ad1f3 /x\n", "timed out")
        found, silent = ai.search(self.HOSTS, run=run)
        self.assertEqual(([b for b, _f, _p in found], [s.split(":")[0] for s in silent]), (["controller"], ["dev1", "gk"]))

    def command(self, *argv, found=(("dev1", "fa8ad1f3", "/home/songplayer/private.env"),), silent=(), known_text=None, before=None, gh_works=True):
        said = []

        def ticket(gh, title, body, label=None):
            if not gh_works:
                raise RuntimeError("gh issue list failed")
            said.append(body)
            return "filed"
        with tempfile.TemporaryDirectory() as d:
            known = Path(d) / "known.json"
            known.write_text(json.dumps(self.KNOWN) if known_text is None else known_text)
            last = Path(d) / "found.json"
            if before is not None:
                last.write_text(json.dumps(before))
            with mock.patch.object(ai, "PLACES", str(known)), mock.patch.object(ai, "search", lambda hosts: (list(found), list(silent))), \
                    mock.patch.object(ai, "ticket", ticket), mock.patch.object(ai, "FOUND", str(last)), contextlib.redirect_stdout(io.StringIO()) as out:
                try:
                    rc = ai.main(["where", *argv])
                finally:
                    self.kept = json.loads(last.read_text()) if last.exists() else None
        return rc, out.getvalue(), said

    def test_the_command_shows_the_file_and_fails(self):
        rc, out, said = self.command()
        self.assertEqual((rc, said), (1, []))
        self.assertIn("presenter's key fa8ad1f3 lies in dev1:/home/songplayer/private.env", out)

    def test_the_public_ticket_names_project_and_box_but_not_the_file(self):
        _rc, _out, (body,) = self.command("--ticket")
        self.assertIn("- presenter's key fa8ad1f3 on dev1", body)
        self.assertNotIn("private.env", body)

    def test_a_box_that_was_not_searched_is_on_the_ticket(self):
        _rc, _out, (body,) = self.command("--ticket", found=(), silent=["dev2: rc=255"])
        self.assertIn("- dev2 was not searched", body)

    def test_what_lay_on_a_box_that_is_off_today_stays_on_the_ticket(self):
        before = [["dev2", "fa8ad1f3", "/home/songplayer/x"], ["gk", "fa8ad1f3", "/old"]]
        _rc, _out, (body,) = self.command("--ticket", found=(), silent=["dev2: rc=255"], before=before)
        self.assertIn("- presenter's key fa8ad1f3 on dev2", body)
        self.assertNotIn("on gk", body)
        self.assertEqual(self.kept, before[:1])

    def test_a_search_counts_only_once_its_ticket_is_written(self):
        self.command("--ticket")
        self.assertEqual(self.kept, [["dev1", "fa8ad1f3", "/home/songplayer/private.env"]])
        self.command()
        self.assertIsNone(self.kept)
        self.command("--ticket", known_text="{damaged")
        self.assertIsNone(self.kept)
        with self.assertRaises(RuntimeError):
            self.command("--ticket", gh_works=False)
        self.assertIsNone(self.kept)

    def test_a_search_that_failed_is_on_the_ticket(self):
        _rc, _out, (body,) = self.command("--ticket", known_text="{damaged")
        self.assertIn("The search failed: JSONDecodeError", body)
        with self.assertRaises(ValueError):
            self.command(known_text="{damaged")

    def test_a_clean_search_closes_the_ticket(self):
        self.assertEqual(self.command("--ticket", found=())[2], [None])


class DailyJob(unittest.TestCase):
    T = 1798275600.0
    DAY = 86400

    def run_job(self, left, week, open_titles=(), state=None, starts=True, searched=0, **kw):
        self.gh, self.started, self.saved = FakeGh(open_titles), [], []
        self.router = FakeRouter([{"api_key_id": "presenter", "total_usage": week, "request_count": 3}], left=left)
        self.state = {} if state is None else state
        kw = {"present": True, "soniox": False, "searched": searched, **kw}
        return job.run_job(self.T, self.state, ask=self.router, gh=self.gh, launch=lambda *a: self.started.append(a) or (starts, "why"),
                           persist=lambda: self.saved.append(dict(self.state[job.STATE_KEY])), **kw)

    def test_little_credit_becomes_one_ticket(self):
        self.run_job(left=1.0, week=7.0)
        (argv,) = self.gh.did("create")
        self.assertNotIn("--label", argv)                       # a review comes before the owner is asked (#1658)
        self.assertIn("A review comes before any question to the owner", argv[-1])
        self.assertRegex(" ".join(argv), r"lasts about 1 day\.")
        start = self.router.asked[-1][1]["time_range"]["start"]
        self.assertEqual((self.T - dt.datetime.fromisoformat(start.replace("Z", "+00:00")).timestamp()) // self.DAY, 7)

    def test_the_open_ticket_says_how_it_is_now_and_closes_when_the_credit_lasts(self):
        for left, week, says in ((0.0, 7.0, "empty"), (0.3, 0.0, "0.30 USD"), (4.5, 7.0, "about 4 days")):
            self.run_job(left, week, open_titles=[job.TITLE])
            self.assertEqual((self.gh.did("create"), self.gh.did("close")), ([], []))
            self.assertIn(says, self.gh.did("edit")[0][-1])
        self.run_job(left=3.5, week=1.0, open_titles=[job.TITLE])
        self.assertEqual(len(self.gh.did("close")), 1)

    def test_one_step_a_sweep_the_credit_daily_the_search_weekly(self):
        self.run_job(30.0, 3.0)
        self.assertEqual((self.state[job.STATE_KEY], self.started), ({"credit": self.T + self.DAY}, []))
        self.assertEqual(self.saved, [{"credit": self.T + 3600}])
        self.run_job(30.0, 3.0, state=self.state)
        self.assertEqual((self.router.asked, len(self.started), self.started[0][-2:]), ([], 1, ("where", "--ticket")))
        self.assertEqual(self.state[job.STATE_KEY]["places"], self.T + self.DAY)
        self.assertEqual(self.run_job(1.0, 7.0, state=self.state), [])

    def test_a_search_that_did_not_reach_its_ticket_is_repeated_the_next_day(self):
        for days, starts in ((8, 1), (7, 1), (6, 0)):
            self.run_job(30.0, 3.0, state={job.STATE_KEY: {"credit": self.T + 1, "places": self.T}}, searched=self.T - days * self.DAY)
            self.assertEqual(len(self.started), starts, days)

    def test_what_failed_is_tried_again_in_an_hour_and_is_loud(self):
        def broken(path, body=None, method=None):
            raise RuntimeError("OpenRouter /credits: 500")
        state = {}
        with self.assertRaises(RuntimeError):
            job.run_job(self.T, state, ask=broken, gh=FakeGh(), present=True, soniox=False)
        self.assertEqual(state[job.STATE_KEY], {"credit": self.T + 3600})
        self.run_job(30.0, 3.0, state={job.STATE_KEY: {"credit": self.T + 1}}, starts=False)
        self.assertEqual(self.state[job.STATE_KEY]["places"], self.T + 3600)

    def test_a_dry_run_changes_nothing(self):
        self.run_job(1.0, 7.0, dry_run=True)
        self.assertEqual((self.state, self.gh.calls, self.saved), ({}, [], []))
        self.run_job(1.0, 7.0, state={job.STATE_KEY: {"credit": self.T + 1}}, dry_run=True)
        self.assertEqual((self.state, self.started), ({job.STATE_KEY: {"credit": self.T + 1}}, []))

    def test_a_box_without_the_management_key_does_nothing(self):
        self.assertEqual(self.run_job(1.0, 7.0, present=False), [])
        self.assertEqual((self.gh.calls, self.router.asked), ([], []))


class TheWholeSweep(unittest.TestCase):
    """The job as the timer runs it."""
    LATER = 600         # a calm box runs such jobs every five minutes only

    def sweep(self, enabled=True, dry_run=False):
        gh, router, units = FakeGh(), FakeRouter([{"api_key_id": "presenter", "total_usage": 7.0, "request_count": 3}], left=1.0), []
        with tempfile.TemporaryDirectory() as d:
            key = Path(d) / "key"
            key.write_text("k")
            state = Path(d) / "state.json"
            with mock.patch.object(ai, "KEY_FILE", str(key)), mock.patch.object(ai, "router", router), mock.patch.object(ai, "FOUND", d + "/found.json"), \
                    mock.patch.object(ai, "SONIOX_ORG_FILE", d + "/none", create=True), \
                    mock.patch.object(disk_guard_exhausted, "default_gh", gh), \
                    mock.patch("watchdog.disk_guard_escalation.running_under_pytest", return_value=False), \
                    mock.patch.object(user_unit, "launch", lambda *a, **k: units.append(a) or (True, "started")):
                for at in (DailyJob.T, DailyJob.T + self.LATER):
                    logs = watchdog.run_once(now=at, run=lambda *_a, **_k: "", send_fn=lambda *_a, **_k: None, projects_dir=Path(d) / "p", state_path=state,
                                             burn_snapshot_path=Path(d) / "snap.jsonl", ai_credit_enabled=enabled, dry_run=dry_run)
            saved = json.loads(state.read_text()).get(job.STATE_KEY) if state.exists() else None
        return gh, units, saved, [x for x in logs if "ai-credit" in x]

    def test_the_first_sweep_warns_the_second_starts_the_search(self):
        gh, units, saved, logs = self.sweep()
        self.assertEqual(len(gh.did("create")), 1, logs)
        self.assertEqual([(u[0], u[2][-2:]) for u in units], [("airuleset-ai-keys-where", ["where", "--ticket"])])
        self.assertEqual(saved, {"credit": DailyJob.T + 86400, "places": DailyJob.T + self.LATER + 86400})

    def test_a_dry_run_and_a_switched_off_job_do_nothing(self):
        for kw in ({"dry_run": True}, {"enabled": False}):
            gh, units, saved, _logs = self.sweep(**kw)
            self.assertEqual((gh.calls, units, saved), ([], [], None), kw)

    def test_the_timer_switches_it_on(self):
        import inspect

        import airuleset
        self.assertIn("ai_credit_enabled=True", inspect.getsource(airuleset.cmd_watchdog))


if __name__ == "__main__":
    unittest.main()
