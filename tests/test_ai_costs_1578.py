"""#1578: Soniox with the key of the organization, the page of all AI costs, and a key for each program."""
import asyncio
import contextlib
import datetime as dt
import hashlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import cli_ai_costs as costs  # noqa: E402
import cli_ai_keys as ai  # noqa: E402
import cli_webterm_gateway as gateway  # noqa: E402
from test_ai_keys_1578 import FakeGh, FakeRouter  # noqa: E402
from watchdog import ai_credit as job  # noqa: E402

NAME = "SONIOX_API_KEY"
NOW = dt.datetime(2026, 12, 30, 12, 0, tzinfo=dt.timezone.utc)


class FakeOrg:
    """The organization API of Soniox, in the shapes of its documentation and of the live answers of 30.12.2026."""

    def __init__(self, left="4.3186", week="0.41", projects=("Zbor SNV", "Vlastne"), keys=(), no_delete=False, deleted=(), **balance):
        self.left, self.week, self.projects, self.names, self.no_delete = left, week, list(projects), list(keys), no_delete
        self.deleted, self.balance = deleted, balance
        self.asked, self.made = [], []

    def __call__(self, path, body=None, method=None):
        self.asked.append((path, body, method))
        if method == "DELETE":
            if self.no_delete:
                raise RuntimeError("Soniox: 500")
            return {}
        if path == "/balance":
            return {"available_balance_usd": self.left, "used_balance_usd": "25.68", "autopay_enabled": False, "has_payment_error": False,
                    "invoice_billing_enabled": False, "balance_exhausted": False, **self.balance}
        if path.startswith("/usage/summary?"):
            there = [{"id": "p%d" % i, "name": n, "models": [{"model": "tts-rt-v2", "total_cost_usd": "9", "total_num_requests": 9}]} for i, n in enumerate(self.projects)]
            gone = [{"id": "x%d" % i, "name": n, "models": [{"model": "tts-rt-v2", "total_cost_usd": "12.2", "total_num_requests": 8459},
                                                            {"model": "stt-rt-v6", "total_cost_usd": "0", "total_num_requests": 0}]} for i, n in enumerate(self.deleted)]
            return {"total": {"total_cost_usd": self.week}, "projects": there + gone}
        if path == "/projects":
            return {"projects": [{"id": "p%d" % i, "name": n} for i, n in enumerate(self.projects)]}
        if path.endswith("/api-keys") and body:
            self.made.append((path.split("/")[2], body))
            return {"id": "k9", "key": "snx_%s_%d" % (path.split("/")[2], len(self.made)), "name": body["name"]}
        if path.endswith("/api-keys"):
            return {"api_keys": [{"id": "k%d" % i, "name": n} for i, n in enumerate(self.names, 1)]}
        raise AssertionError(path)


class Tmp(unittest.TestCase):
    def setUp(self):
        self.dir = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(mock.patch.object(ai, "SONIOX_READ", str(self.dir / "read.json")))


class Organization(Tmp):
    def test_the_credit_and_the_last_week(self):
        org = FakeOrg()
        self.assertEqual(ai.soniox_credit(org, NOW), (4.3186, 0.41, False))
        self.assertIn("start_time=2026-12-24T00%3A00%3A00Z&end_time=2026-12-30T12%3A00%3A00Z", org.asked[0][0])        # it counts whole days: seven
        for balance, refilled in (({"autopay_enabled": True}, True), ({"autopay_enabled": True, "has_payment_error": True}, False),
                                  ({"autopay_enabled": True, "balance_exhausted": True}, False), ({"invoice_billing_enabled": True}, True)):
            self.assertEqual(ai.soniox_credit(FakeOrg(**balance), NOW)[2], refilled, balance)

    def test_an_answer_without_a_body_is_no_error(self):
        key = self.dir / "key"
        key.write_text("snx_org_x\n")
        with mock.patch.object(ai, "SONIOX_ORG_FILE", str(key)), mock.patch.object(ai.urllib.request, "urlopen", return_value=io.BytesIO(b"")) as opened:
            self.assertEqual(ai.soniox_org("/projects/p/api-keys/k", method="DELETE"), {})
        request = opened.call_args[0][0]
        self.assertEqual((request.full_url, request.get_method(), request.get_header("Authorization")),
                         ("https://api.soniox.com/v1/organization/projects/p/api-keys/k", "DELETE", "Bearer snx_org_x"))

    def test_each_project_gets_one_key_that_can_only_read(self):
        org = FakeOrg()
        first = ai.readers(org)
        self.assertEqual(first, [("p0", "Zbor SNV", "snx_p0_1"), ("p1", "Vlastne", "snx_p1_2")])
        self.assertEqual([b["permissions"] for _p, b in org.made], [["usage:read"]] * 2)
        self.assertEqual((self.dir / "read.json").stat().st_mode & 0o777, 0o600)
        org.projects.append("Zbor PP")                     # the owner has added one
        self.assertEqual([*first, ("p2", "Zbor PP", "snx_p2_3")], ai.readers(org))
        org.projects = ["Kostol", "Vlastne", "Zbor PP"]        # renamed: the same project, the same key
        self.assertEqual(ai.readers(org)[0], ("p0", "Kostol", "snx_p0_1"))
        self.assertEqual(len(org.made), 3)

    def test_a_reading_key_that_nobody_holds_goes_away_first(self):
        org = FakeOrg(projects=["Vlastne"], keys=["presenter-snv", "airuleset-usage"])
        ai.readers(org)
        self.assertEqual([path for path, _body, method in org.asked if method == "DELETE"], ["/projects/p0/api-keys/k2"])

    def test_a_reading_key_that_cannot_be_kept_is_deleted(self):
        org = FakeOrg()
        with mock.patch.object(ai, "_write", side_effect=OSError("disk full")), self.assertRaises(OSError):
            ai.readers(org)
        self.assertEqual(org.asked[-1], ("/projects/p0/api-keys/k9", None, "DELETE"))

    def test_a_damaged_key_is_not_in_the_error(self):
        with self.assertRaisesRegex(RuntimeError, "damaged") as e:
            ai.soniox_get("snx_SECRET\n1", "/usage-logs")
        self.assertNotIn("SECRET", str(e.exception))

    def test_what_a_deleted_project_cost_stays_in_the_sum(self):
        with mock.patch.object(ai, "soniox_get", lambda key, path, **q: {"usage_logs": [], "next_page_cursor": None}):
            for name in ("My First Project", "Zbor SNV"):          # the second was made again under its name
                self.assertEqual(ai.soniox_all(FakeOrg(deleted=[name]), 30, NOW), [(name, "no tag", "tts-rt", 8459, 12.2)])

    def test_two_projects_of_one_name_are_both_read(self):
        with mock.patch.object(ai, "soniox_get", lambda key, path, **q: {"usage_logs": [{"client_reference_id": key, "model": "tts-rt-v2", "cost_usd": "1"}], "next_page_cursor": None}):
            self.assertEqual(len(ai.soniox_all(FakeOrg(projects=["Zbor", "Zbor"]), 30, NOW)), 2)

    def test_the_log_of_every_project_is_read_with_its_own_key(self):
        logs = {"snx_p0_1": [("presenter snv study-audio", "tts-rt-v2", "0.5")], "snx_p1_2": [(" ", "stt-async-v6", "0.25"), ("airuleset-webterm", "stt-rt-v6", "1")]}

        def get(key, path, **query):
            self.assertEqual(query["start_time"], "2026-11-30T00:00:00Z")            # as OpenRouter counts them on the same page
            return {"usage_logs": [{"client_reference_id": t, "model": m, "cost_usd": u} for t, m, u in logs[key]], "next_page_cursor": None}
        with mock.patch.object(ai, "soniox_get", get):
            rows = ai.soniox_all(FakeOrg(), 30, NOW)
        self.assertEqual(rows, [("Vlastne", "airuleset-webterm", "stt-rt", 1, 1.0), ("Zbor SNV", "presenter snv study-audio", "tts-rt", 1, 0.5),
                                ("Vlastne", "no tag", "stt-async", 1, 0.25)])
        self.assertRegex(ai.soniox_text(rows, 30), r"Zbor SNV +presenter snv study-audio +tts-rt +1 +0\.50\n")


class Mint(Tmp):
    def mint(self, org, deliver, name="airuleset"):
        return ai.mint_soniox(org, name, "Vlastne", ["stt_rt:write"], deliver)

    def test_the_key_goes_to_its_place_and_only_its_fingerprint_comes_back(self):
        got, org = [], FakeOrg()
        self.assertEqual(self.mint(org, got.append), hashlib.sha256(b"snx_p1_1").hexdigest()[:8])
        self.assertEqual((got, org.made), (["snx_p1_1"], [("p1", {"name": "airuleset", "permissions": ["stt_rt:write"]})]))

    def test_one_that_did_not_arrive_is_deleted(self):
        def lost(value):
            raise OSError("no way")
        org = FakeOrg()
        with self.assertRaises(OSError):
            self.mint(org, lost)
        self.assertEqual(org.asked[-1], ("/projects/p1/api-keys/k9", None, "DELETE"))
        with self.assertRaisesRegex(RuntimeError, "still active") as e:
            self.mint(FakeOrg(no_delete=True), lost)
        self.assertNotIn("snx_", str(e.exception))

    def test_a_wrong_project_or_a_name_that_exists_makes_nothing(self):
        for org, words in ((FakeOrg(projects=["Iny"]), "no project"), (FakeOrg(keys=["airuleset"]), "exists")):
            with self.assertRaisesRegex(RuntimeError, words):
                self.mint(org, print)
            self.assertEqual(org.made, [])

    def test_a_file_that_exists_stays_without_replace(self):
        old = self.dir / "s.env"
        old.write_text(NAME + "=old\n")
        with self.assertRaises(subprocess.CalledProcessError), contextlib.redirect_stderr(io.StringIO()):
            ai.to_file("here:%s" % old, line=NAME)("new")
        self.assertEqual(old.read_text(), NAME + "=old\n")

    def test_only_its_line_is_replaced(self):
        old, link = self.dir / "a b.env", self.dir / "link"
        link.symlink_to(old)
        for before, after in (("A=1 2\n%s=old\n\n# $B `c`\nB='x\\y'\n", "A=1 2\n%s=new\n\n# $B `c`\nB='x\\y'\n"), ("export %s=old", "export %s=new\n"),
                              ("A=1\nOTHER_%s=x\n", "A=1\nOTHER_%s=x\n" + NAME + "=new\n"), ("", NAME + "=new\n")):
            old.write_text(before % NAME if "%s" in before else before)
            old.chmod(0o640)
            ai.to_file("here:%s" % link, line=NAME, replace=True)("new")
            self.assertEqual((old.read_text(), old.stat().st_mode & 0o777), (after % NAME if "%s" in after else after, 0o640))
        self.assertTrue(link.is_symlink())
        self.assertEqual(sorted(p.name for p in self.dir.iterdir()), ["a b.env", "link"])

    def test_a_bare_key_replaces_only_a_bare_key(self):
        old = self.dir / "key"
        old.write_text("old\n")
        ai.to_file("here:%s" % old, replace=True)("new")
        self.assertEqual(old.read_text(), "new\n")
        for more in ("A=1\nB=2\n", "A=1\nB=2"):
            old.write_text(more)
            with self.assertRaises(subprocess.CalledProcessError), contextlib.redirect_stderr(io.StringIO()):
                ai.to_file("here:%s" % old, replace=True)("new")
            self.assertEqual(old.read_text(), more)

    def test_a_full_disk_and_a_file_that_cannot_be_read_change_nothing(self):
        old = self.dir / "s.env"
        text = "A=1\n%s=old\n" % NAME
        def sh(argv, **k):
            script = argv[-1].replace('done < "$f"', 'done < /none') if before == "unread" else before + argv[-1]
            return subprocess.run([*argv[:-1], script], stderr=subprocess.DEVNULL, **k)
        for before in ("ulimit -f 0; trap '' XFSZ; ", "cat() { return 1; }; ", "unread"):        # no mode bits: root reads all, and CI is root
            old.write_text(text)
            with self.assertRaises(subprocess.CalledProcessError), contextlib.redirect_stderr(io.StringIO()):
                ai.to_file("here:%s" % old, run=sh, line=NAME, replace=True)("new")
            self.assertIn(old.read_text(), (text, "") if before.startswith("cat") else (text,))
            new = self.dir / "s.env.new"
            self.assertEqual(new.read_text() if new.exists() else "", "A=1\n%s=new\n" % NAME if before.startswith("cat") else "")
            new.unlink(missing_ok=True)

    def test_a_connection_that_drops_changes_nothing(self):
        old = self.dir / "s.env"
        old.write_text(NAME + "=old\n")
        for arrives in ("", "ne", "ne\n"):
            with self.assertRaises(subprocess.CalledProcessError), contextlib.redirect_stderr(io.StringIO()):
                ai.to_file("here:%s" % old, run=lambda argv, input, **k: subprocess.run(argv, input=arrives, **k), line=NAME, replace=True)("new")
            self.assertEqual(old.read_text(), NAME + "=old\n")

    def test_on_another_account_the_value_goes_over_stdin(self):
        calls = []
        ai.to_file("a@h:~/x y", run=lambda argv, **k: calls.append((argv, k["input"])), line="K", replace=True)("secret-value")
        (argv, given), = calls
        self.assertEqual((argv[0], argv[-2], given), ("ssh", "a@h", "secret-value\n"))
        self.assertIn("~/'x y'", argv[-1])
        self.assertNotIn("secret-value", " ".join(argv))

    def test_the_command(self):
        places = self.dir / "places.json"
        places.write_text("{}")
        old = self.dir / "s.env"
        old.write_text(NAME + "=old\n")
        argv = ["mint", "airuleset", "--soniox", "Vlastne", "--can", "stt_rt:write,files:write", "--to", "here:%s" % old, "--line", NAME, "--replace"]
        with mock.patch.object(ai, "soniox_org", FakeOrg()) as org, mock.patch.object(ai, "PLACES", str(places)), contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(ai.main(argv), 0)
        self.assertEqual(org.made[0][1]["permissions"], ["stt_rt:write", "files:write"])
        self.assertEqual(old.read_text(), NAME + "=snx_p1_1\n")
        self.assertNotIn("snx_", out.getvalue())
        (entry,) = json.loads(places.read_text()).values()
        self.assertEqual(entry, {"who": "Soniox, airuleset", "where": ["controller:%s" % old]})
        for wrong in (argv[:4], ["mint", "x", "--workspace", "w", "--to", "a@h:f"], argv[:4] + ["--to", "a@h:f"],
                      ["mint", "x", "--soniox", "p", "--workspace", "w", "--limit", "5", "--to", "a@h:f"], argv + ["--limit", "5"]):
            with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
                ai.main(wrong)


class Clock(dt.datetime):
    @classmethod
    def now(cls, tz=None):
        return Page.NOW


class Page(Tmp):
    """This month and the last one, by project and by what the calls were for."""
    NOW = dt.datetime(2027, 1, 2, 11, 30, tzinfo=dt.timezone.utc)
    ROUTER = {"2027-01": [("2027-01-01T00:00:00.000Z", "odoo-ai-slovnormal", "delivery_note", 0.6913, 22), ("2027-01-02", "presenter-snv", "deploy_check", 0.004, 1),
                          ("2027-01-02", "presenter-pp", None, 0.3, 3), ("2027-01-01", "songplayer", "<b>x</b>", 0.02, 1)],
              "2026-12": [("2026-12-28", "restreamer", None, 0.62, 317), ("2026-12-26", "presenter-dev", "ai_trial", 0.75, 60), ("2026-12-03", None, None, 0.1, 1)]}
    SONIOX = {"2027-01": [("2027-01-01T18:00:00Z", "presenter snv listening", "stt-rt-v6", "0.1"), ("2027-01-02T08:00:00Z", "airuleset-webterm", "stt-rt-v6", "0.01")],
              "2026-12": [("2026-12-10T09:00:00Z", "", "tts-rt-v2", "11.58"), ("2026-12-14T09:00:00Z", None, "stt-async-v6", "0.5"), ("2026-12-15T09:00:00Z", "meeting-analysis david3", "stt-async-v6", "0.25")]}
    BUDGETS = {"presenter": 9, "odoo": 0.5, "songplayer": 2}
    KEYS = [{"name": n, "limit": limit, "limit_remaining": left, "limit_reset": "monthly", "disabled": off} for n, limit, left, off in (
        ("presenter-snv", 3, 0.5, False), ("odoo-ai-miva", 1, 0, False), ("songplayer", 2, 0.41, False), ("old", 1, 0, True), ("no-limit", None, None, False),
        ("not-told", 1, None, False), ("jan@firma.sk", 1, -0.1, False))]

    def setUp(self):
        super().setUp()
        for name in ("BUDGETS", "REVIEW", "KNOWN", "TOLD"):
            self.enterContext(mock.patch.object(costs, name, self.dir / name))
        self.enterContext(mock.patch.object(ai, "soniox_get", self.log))
        self.asked = []

    def router(self, path, body=None, method=None):
        if path == "/credits":
            return {"data": {"total_credits": 40.0, "total_usage": 34.89}}
        if body is None:
            return FakeRouter(keys=self.KEYS)(path)
        self.asked.append(body)
        if body["granularity"] == "month":
            rows = [{"date__month": "2026-12-01", "total_usage": 12.58, "request_count": 9}, {"date__month": "2027-01-01", "total_usage": 1.0, "request_count": 9}]
        else:
            self.assertEqual(body["dimensions"], ["api_key_id", "external_user"])
            rows = [{"created_at__day": d, "api_key_id": k, "external_user": u, "total_usage": c, "request_count": n} for d, k, u, c, n in self.ROUTER[body["time_range"]["start"][:7]]]
        return {"data": {"data": rows, "metadata": {"truncated": False}}}

    def log(self, key, path, **query):
        if not key.startswith("snx_p0_"):
            return {"usage_logs": [], "next_page_cursor": None}
        return {"usage_logs": [{"start_time": at, "client_reference_id": tag, "model": m, "cost_usd": c} for at, tag, m, c in self.SONIOX[query["start_time"][:7]]], "next_page_cursor": None}

    def org(self, path, body=None, method=None):
        answer = FakeOrg(left="4.01")(path, body, method)
        if path.startswith("/usage/summary?start_time=2026-08"):
            answer["total"].update(days=["2026-11-30", "2026-12-10", "2026-12-14"], cost_usd=["3.9", "11.58", "0.75"])
        return answer

    def both(self):
        return [costs.rows(start, end, self.router, self.org) for start, end in ((costs.month_of(self.NOW), self.NOW), (costs.month_of(self.NOW, 1), costs.month_of(self.NOW)))]

    def html(self, review=None, budgets=None, **kw):
        return costs.render(*self.both(), costs.months(self.NOW, self.router, self.org), self.BUDGETS if budgets is None else budgets, review or {}, {"OpenRouter": 5.114, "Soniox": 4.01}, self.NOW, **kw)

    def test_the_months_are_whole_and_as_the_services_count(self):
        self.both()
        self.assertEqual([b["time_range"] for b in self.asked], [{"start": "2027-01-01T00:00:00Z", "end": "2027-01-02T11:30:00Z"}, {"start": "2026-12-01T00:00:00Z", "end": "2027-01-01T00:00:00Z"}])
        self.assertEqual([costs.month_of(dt.datetime(2027, 3, 31, tzinfo=dt.timezone.utc), n).strftime("%Y-%m") for n in (0, 1, 2, 3, 15)], ["2027-03", "2027-02", "2027-01", "2026-12", "2025-12"])

    def test_a_project_is_one_sum_over_both_services_and_all_its_keys(self):
        table = [(p, round(a, 4), round(b, 4), [w for w, _a, _b in parts]) for p, a, b, parts in costs.by_project(*self.both())]
        self.assertEqual(table, [
            ("presenter", 0.404, 12.33, ["účel neoznačený · PP", "živý prepis · SNV", "čítanie nahlas", "skúšky pri vývoji · vývoj"]),
            ("odoo", 0.6913, 0.25, ["dodacie listy z fotky · slovnormal", "prepis porád"]),
            ("restreamer", 0, 0.62, ["účel neoznačený"]), ("prepisy nahrávok", 0, 0.5, ["účel neoznačený"]),
            ("zmazaný kľúč", 0, 0.1, ["účel neoznačený"]), ("songplayer", 0.02, 0, ["<b>x</b>"]), ("airuleset", 0.01, 0, ["diktovanie"])])

    def test_what_a_review_found_out_takes_the_place_of_a_line_without_a_purpose(self):
        known = {"2026-12": {"presenter": {"čítanie nahlas": [["evanjeliá", 11.0], ["skúšky", 0.5]], "nič také": [["x", 1]]}, "restreamer": {"účel neoznačený": [["skúšky", 9]]}, "nikto": {"x": [["y", 1]]}}}
        parts = {p: (round(b, 2), [(w, round(x, 2)) for w, _a, x in some]) for p, _a, b, some in costs.by_project(*self.both(), ({}, known["2026-12"]))}
        self.assertEqual(parts["presenter"], (12.33, [("účel neoznačený · PP", 0), ("živý prepis · SNV", 0), ("evanjeliá", 11.0), ("skúšky pri vývoji · vývoj", 0.75), ("skúšky", 0.5), ("čítanie nahlas", 0.08)]))
        self.assertEqual(parts["restreamer"], (0.62, [("skúšky", 0.62)]))          # never more than was spent
        self.assertEqual(len(parts), 7)
        self.assertIn("evanjeliá</td><td></td><td></td><td>11,00", self.html(known=({}, known["2026-12"])))

    def test_a_deleted_project_of_soniox_stays_in_the_sum(self):
        got = costs.rows(costs.month_of(self.NOW), self.NOW, self.router, FakeOrg(deleted=["My First Project"]))
        self.assertIn(costs.Row(None, "presenter", "čítanie nahlas", 8459, 12.2), got)

    def test_what_the_owner_reads(self):
        html = self.html(review={"when": "1. 1. 2027", "span": "posledných 30 dní", "total": 28.7, "items": [{"what": "Evanjeliá <nahlas>", "usd": 11.6, "why": "dvakrát", "then": "strop"}]})
        for text in ("stav 2. 1. 2027 12:30", "1,13 USD <small>január, rozpočet 11,50 USD", "OpenRouter <b>5,11 USD</b>, Soniox <b>4,01 USD</b>", "Posledný rozbor, 1. 1. 2027", "Evanjeliá &lt;nahlas&gt;",
                     "11,60 USD", "dvakrát", "strop", "<th>január</th><th>rozpočet</th><th>december</th>", "živý prepis · SNV", '<span class="red">0,69</span>', "december 2026", "24,91", "&lt;b&gt;x&lt;/b&gt;"):
            self.assertIn(text, html)
        self.assertNotIn("<b>x</b>", html)
        self.assertNotIn("http", html.replace("http-equiv", ""))         # it asks nobody for anything
        self.assertIn('<div class="">', html)
        self.assertIn('<div class="over">', self.html(budgets={"presenter": 1}))
        self.assertNotIn("Posledný rozbor", self.html())
        self.assertIn("width:100%", self.html(budgets={}))
        self.assertIn("rozpočet 9 USD", self.html(budgets={"presenter": 9}))

    def test_what_stands_out(self):
        now, before = self.both()
        later = self.NOW + dt.timedelta(days=5)
        ((title, body),) = costs.cases(now, before, self.BUDGETS, later)
        self.assertEqual(title, "AI costs: odoo in 2027-01")
        self.assertTrue(body.startswith("0.69 USD, and 0.50 is the limit.\n\n- 0.69 USD, 22 calls: dodacie listy z fotky · slovnormal\n"), body)
        # what the old month spent after its last reading shows in the first two days of the new one
        self.assertEqual([t for t, _b in costs.cases(now, before, self.BUDGETS, self.NOW)], [
            "AI costs: odoo in 2027-01", "AI costs: presenter in 2026-12", "AI costs: restreamer in 2026-12"])
        then = dt.datetime(2026, 12, 11, 11, 0, tzinfo=dt.timezone.utc)
        found = costs.cases(before, [], {"presenter": 99, "odoo": 0.25, "zmazaný kľúč": 0}, then)
        self.assertEqual([(t, b.split(".\n")[0]) for t, b in found], [
            ("AI costs: presenter on 2026-12-10", "11.58 USD, and 1.00 is the limit"),
            ("AI costs: restreamer in 2026-12", "0.62 USD, and 0.50 is the limit of a project without a budget"),
            ("AI costs: zmazaný kľúč in 2026-12", "0.10 USD, and 0.00 is the limit")])

    def test_a_key_close_to_its_limit_is_told_before_its_project_stands(self):
        """The limits are the budgets since 2.1.2027: nobody gets above a budget any more, the calls are refused first."""
        found = costs.near(self.KEYS, self.NOW)
        self.assertEqual([(t, b.split(".\n")[0]) for t, b in found], [
            ("AI costs: the key presenter-snv is close to its limit of 3.00 in 2027-01", "2.50 of 3.00 USD are used (monthly)"),
            ("AI costs: the key odoo-ai-miva has used up its limit of 1.00 in 2027-01", "1.00 of 1.00 USD are used (monthly), and OpenRouter refuses its calls until the limit starts anew"),
            ("AI costs: the key with an unknown name has used up its limit of 1.00 in 2027-01", "1.10 of 1.00 USD are used (monthly), and OpenRouter refuses its calls until the limit starts anew")])
        self.assertNotIn("@", str(found))

    def test_the_keys_and_the_page_do_not_silence_each_other(self):
        """What failed is tried again in an hour: the watchdog goes by the page's age, a day."""
        page, gh = self.dir / "naklady.html", FakeGh()

        def run(gh, org=self.org, **keys):
            with mock.patch.object(costs, "PAGE", page), mock.patch.object(ai, "router", self.router), mock.patch.object(ai, "soniox_org", org), \
                    mock.patch.object(ai, "keys", **(keys or {"wraps": ai.keys})), mock.patch.object(costs.dt, "datetime", Clock), \
                    contextlib.redirect_stdout(io.StringIO()), self.assertRaises(RuntimeError) as err:
                costs.main([], gh)
            return str(err.exception), page.exists() and round((self.NOW.timestamp() - page.stat().st_mtime) / 3600)

        def broken(*_a, **_k):
            raise RuntimeError("Soniox: 401")
        self.assertEqual(run(gh, broken), ("Soniox: 401", False))
        self.assertEqual(len([a for a in gh.did("create") if "the key" in str(a)]), 3)
        costs.TOLD.unlink()
        self.assertEqual(run(FakeGh(broken="create"))[1], 23)
        page.unlink()
        gh = FakeGh()
        self.assertEqual(run(gh, side_effect=RuntimeError("/keys: 500")), ("/keys: 500", 23))
        self.assertEqual(len([a for a in gh.did("create") if "the key" not in str(a)]), 3)      # the projects
        os.utime(page, (self.NOW.timestamp() - 50 * 3600,) * 2)
        self.assertEqual(run(gh, broken)[1], 50)            # an old page stays old, its age has a ticket of its own

    def test_a_public_ticket_says_only_words_of_ours(self):
        """The word for the purpose comes from the project, and what stands on GitHub cannot be taken back."""
        some = [costs.Row("2027-01-02", "odoo", costs.label(tag, "miva"), 3, 1.2) for tag in ("jan.novak@firma.sk", "@octocat", "trial")]
        found = dict(costs.cases(some + [costs.Row("2027-01-02", "jan@firma.sk", "x", 1, 2)], [], {}, self.NOW))
        self.assertEqual(sorted(found), ["AI costs: an unknown project in 2027-01", "AI costs: an unknown project on 2027-01-02",
                                         "AI costs: odoo in 2027-01", "AI costs: odoo on 2027-01-02"])
        self.assertEqual(found["AI costs: odoo in 2027-01"].count("another purpose, see the page · miva"), 2)
        self.assertIn("skúšky pri vývoji · miva", found["AI costs: odoo in 2027-01"])
        self.assertNotIn("@", str(found))

    def test_a_tag_that_is_missing_today_is_nobodys(self):
        self.assertEqual(costs.of_tag("no tag", "tts-rt", "2026-12-10")[0], "presenter")
        self.assertEqual(costs.of_tag("no tag", "tts-rt", "2027-01-02"), ("neoznačené volania", "tts-rt", ""))

    def test_a_case_has_one_ticket_that_says_how_it_is_now(self):
        gh = FakeGh()
        costs.tell([("T", "1.05 USD")], gh)
        self.assertEqual(gh.did("create"), [["issue", "create", "-R", "zbynekdrlik/airuleset", "--title", "T", "--body", "1.05 USD"]])
        gh = FakeGh(["T"])
        costs.tell([("T", "11.58 USD")], gh)
        self.assertEqual((gh.did("create"), [a[-1] for a in gh.did("edit")]), ([], ["11.58 USD"]))
        gh = FakeGh()                                         # closed by hand: that was the answer
        costs.tell([("T", "11.58 USD")], gh)
        self.assertEqual((gh.did("create"), gh.did("edit")), ([], []))
        with self.assertRaises(RuntimeError):
            costs.tell([("K", "B")], FakeGh(broken="create"))
        costs.tell([("K", "B")], gh)                          # it was not told, so it is tried again
        self.assertEqual(len(gh.did("create")), 1)

    def test_the_command_writes_the_page_whole_and_then_tells(self):
        page, gh = self.dir / "dash/naklady.html", FakeGh()
        page.parent.mkdir()
        costs.BUDGETS.write_text(json.dumps(self.BUDGETS))

        with mock.patch.object(costs, "PAGE", page), mock.patch.object(ai, "router", self.router), mock.patch.object(ai, "soniox_org", self.org), \
                mock.patch.object(costs.dt, "datetime", Clock), contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(costs.main([], gh), 0)
            self.assertIn("rozpočet 11,50 USD", page.read_text())
            self.assertEqual(len(gh.did("create")), 6)                      # three projects, three keys
            self.assertEqual(costs.main(["--help"], gh), 2)
            self.assertEqual(costs.main(["text"], gh), 0)
            self.assertRegex(out.getvalue(), r"presenter +0\.40 +12\.33\n  účel neoznačený · PP +0\.30")
            page.write_text("before")
            costs.TOLD.unlink()
            with mock.patch.object(costs, "months", side_effect=RuntimeError("truncated")), self.assertRaises(RuntimeError):
                costs.main([], gh)
            self.assertEqual(len(gh.did("create")), 12)                     # the warnings do not hang on the page
        self.assertEqual((page.read_text(), [p.name for p in page.parent.iterdir()]), ("before", ["naklady.html"]))

    def test_it_lies_where_the_owners_web_terminal_looks_for_it(self):
        import cli_webterm_zbynek
        self.assertEqual(costs.PAGE, cli_webterm_zbynek.WEBTERM_ZBYNEK_DASH_DIR / gateway.COSTS_FILE)

    def test_only_his_web_terminal_has_the_link(self):
        import cli_webterm
        pages = [cli_webterm.render_dashboard_html(cli_webterm.webterm_inventory(), ttyd_base="/t", human=human) for human in ("zbynek", "marek", None)]
        self.assertEqual(['<a id="costs" href="/naklady" target="_blank"' in p and 'onmousedown="event.preventDefault()"' in p for p in pages], [True, False, False])
        self.assertNotIn("@@", "".join(pages))


class Route(Tmp):
    """`/naklady` behind the login, and only in a web terminal that has the file."""

    def ask(self, path, authed=True, page="Náklady <b>1</b>"):
        (self.dir / "index.html").write_text("dash")
        (self.dir / "naklady.html").unlink(missing_ok=True)
        if page is not None:
            (self.dir / "naklady.html").write_text(page, encoding="utf-8")
        sent = []

        async def go():
            gw = gateway.Gateway.__new__(gateway.Gateway)
            gw.dash_dir, gw.dash_index, gw.trust_access_header, gw.voice, gw.base_path = self.dir, str(self.dir / "index.html"), None, None, "/t"
            gw._authed = lambda headers: authed

            async def read_head(reader):
                return ("GET %s HTTP/1.1\r\nHost: x\r\n\r\n" % path).encode()

            async def send(writer, data):
                sent.append(data)
            gw._read_head, gw._send = read_head, send
            await gw._handle(None, mock.Mock(get_extra_info=lambda name: None))
        asyncio.run(go())
        return sent[0].decode("utf-8")

    def test_the_owner_gets_it_fresh(self):
        answer = self.ask("/naklady")
        self.assertIn("200 OK", answer.splitlines()[0])
        self.assertIn("no-store", answer)
        self.assertTrue(answer.endswith("Náklady <b>1</b>"))

    def test_nobody_else(self):
        self.assertIn("303", self.ask("/naklady", authed=False).splitlines()[0])
        self.assertIn("404", self.ask("/naklady", page=None).splitlines()[0])


class Job(Tmp):
    T = 1798628400.0
    DAY = 86400

    def run_job(self, state, org=None, open_titles=(), written=0, **kw):
        self.gh, self.started, self.org = FakeGh(open_titles), [], org or FakeOrg()
        kw = {"present": True, "soniox": True, "searched": self.T, "written": written, **kw}
        return job.run_job(self.T, state, ask=FakeRouter(left=30.0), gh=self.gh, org=self.org, launch=lambda *a: self.started.append(a) or (True, "why"), **kw)

    def test_the_soniox_credit_has_its_own_ticket(self):
        state = {job.STATE_KEY: {"credit": self.T + 1}}
        self.run_job(state, FakeOrg(left="1.5"))
        (argv,) = self.gh.did("create")
        self.assertIn(job.SONIOX_TITLE, argv)
        self.assertNotIn("--label", argv)                       # a review comes before the owner is asked (#1658)
        self.assertIn("A review comes before any question to the owner", argv[-1])
        self.assertIn("the Soniox credit is down to 1.50 USD", " ".join(argv).replace("The Soniox", "the Soniox"))
        self.assertIn("https://console.soniox.com", " ".join(argv))
        self.assertEqual(state[job.STATE_KEY]["soniox"], self.T + self.DAY)

    def test_enough_credit_closes_it(self):
        self.run_job({job.STATE_KEY: {"credit": self.T + 1}}, FakeOrg(left="4.3"), open_titles=[job.SONIOX_TITLE])
        self.assertEqual(len(self.gh.did("close")), 1)

    def test_then_the_page_once_a_day(self):
        state = {job.STATE_KEY: {"credit": self.T + 1, "soniox": self.T + 1}}
        self.run_job(state)
        self.assertEqual([[os.path.basename(x) for x in a] for a in self.started], [["airuleset-ai-costs", "cli_ai_costs.py"]])
        self.assertEqual(state[job.STATE_KEY]["page"], self.T + 3600)              # a day after it was written, not after it was started
        self.assertEqual(state[job.STATE_KEY]["late"], self.T + self.DAY)          # and the first one has a day before its age is judged
        self.assertEqual(self.run_job(state), [])
        for hours, starts in ((23, 0), (25, 1)):
            self.run_job({job.STATE_KEY: {"credit": self.T + 1, "soniox": self.T + 1, "late": self.T + 1}}, written=self.T - hours * 3600)
            self.assertEqual(len(self.started), starts, hours)

    def test_a_page_that_is_not_made_any_more_gets_a_ticket(self):
        due = {"credit": self.T + 1, "soniox": self.T + 1, "page": self.T + 1}
        for days, open_titles, did in ((3, (), "create"), (3, [job.LATE_TITLE], "edit"), (1.5, [job.LATE_TITLE], "close"), (1.5, (), None), (1e9, (), "create")):
            state = {job.STATE_KEY: dict(due)}
            self.run_job(state, written=max(0, self.T - days * self.DAY), open_titles=open_titles)
            self.assertEqual([c[1] for c in self.gh.calls if c[1] != "list"], [did] if did else [], days)
            self.assertEqual((state[job.STATE_KEY]["late"], self.started), (self.T + self.DAY, []))

    def test_a_credit_that_fills_itself_up_is_no_warning(self):
        self.run_job({job.STATE_KEY: {"credit": self.T + 1}}, FakeOrg(left="10", week="11.58", autopay_enabled=True), open_titles=[job.SONIOX_TITLE])
        self.assertEqual((len(self.gh.did("close")), self.gh.did("edit")), (1, []))
        self.run_job({job.STATE_KEY: {"credit": self.T + 1}}, FakeOrg(left="1", autopay_enabled=True, has_payment_error=True))
        self.assertEqual(len(self.gh.did("create")), 1)

    def test_soniox_is_watched_without_the_key_of_openrouter(self):
        state = {}
        self.assertEqual(len(self.run_job(state, present=False)), 1)
        self.assertEqual(list(state[job.STATE_KEY]), ["soniox"])
        self.assertEqual(self.run_job(state, present=False), [])            # and no page: it shows both

    def test_a_dry_run_starts_nothing(self):
        for due in ({"credit": self.T + 1}, {"credit": self.T + 1, "soniox": self.T + 1}):
            state = {job.STATE_KEY: dict(due)}
            self.assertEqual(len(self.run_job(state, FakeOrg(left="0"), dry_run=True)), 1)
            self.assertEqual((state, self.gh.calls, self.started), ({job.STATE_KEY: due}, [], []))


class Delivery(Tmp):
    """Soniox counts per project of its own, so whose work it is decides which key an account gets with a release."""

    def deliver(self, own):
        import airuleset
        import cli_remote
        stream, flagged = {"name": "david3", "host": "5.6.7.8", "user": "david3"}, {"name": "dev2", "host": "1.2.3.4", "user": "newlevel", "soniox": True}
        theirs, got = self.dir / "theirs", {}
        theirs.write_text(NAME + "=theirs\n")

        def run(argv, **k):
            got[argv[-2].split("@")[1]] = k["input"].strip().split("=")[1]
            return subprocess.CompletedProcess(argv, 0, "", "")
        with mock.patch.object(cli_remote, "SONIOX_KEY_SOURCE", theirs), mock.patch.object(cli_remote, "SONIOX_OWN_SOURCE", own), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertEqual(airuleset.provision_subdev_soniox_key(hosts=[flagged, stream], run=run), [])
        return got, err.getvalue()

    def test_a_flagged_box_gets_the_owners_own_key_and_a_stream_the_one_of_slovnormal(self):
        own = self.dir / "own"
        own.write_text(NAME + "=own\n")
        self.assertEqual(self.deliver(own), ({"1.2.3.4": "own", "5.6.7.8": "theirs"}, ""))

    def test_without_the_own_key_they_get_the_other_one_and_it_is_said(self):
        got, err = self.deliver(self.dir / "none")
        self.assertEqual(got, {"1.2.3.4": "theirs", "5.6.7.8": "theirs"})
        self.assertIn("none is missing", err)


if __name__ == "__main__":
    unittest.main()
