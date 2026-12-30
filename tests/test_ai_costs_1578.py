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


class Page(Tmp):
    ROUTER = [{"api_key_id": "presenter-snv", "model": "google/gemini-3.8-flash-20260902", "total_usage": 1.3559, "request_count": 161},
              {"api_key_id": "songplayer", "model": "google/gemini-4-hydrogen", "total_usage": 0.004, "request_count": 2}]
    SONIOX = [("Zbor SNV", "presenter snv study-audio", "tts-rt", 8000, 11.58), ("Vlastne", "meeting-analysis david3", "stt-async", 2, 0.5),
              ("Vlastne", "airuleset-webterm", "stt-rt", 6, 0.01), ("My First Project", "no tag", "stt-rt", 200, 1.5), ("Vlastne", "<b>x</b>", "stt-rt", 1, 0.02)]

    def test_rows_without_a_name_and_the_same_row_twice(self):
        router = [{"api_key_id": None, "model": None, "total_usage": 1.0, "request_count": 1}, *({**self.ROUTER[0], "model": "google/gemini-3.8-flash-2026%s" % d} for d in ("0902", "1101"))]
        rows = costs.by_program(router, [("My First Project", "presenter snv x", "tts-rt", 1, 0.5), ("Zbor SNV", "presenter snv x", "tts-rt", 2, 0.25)])
        self.assertEqual([(p, [(what, n) for what, n, _usd in parts]) for p, _n, _usd, parts in rows],
                         [("presenter-snv", [("OpenRouter · gemini-3.8-flash", 322), ("Soniox · čítanie nahlas · x", 3)]), ("bez mena", [("OpenRouter · ?", 1)])])
        self.assertIn("bez mena", costs.render(router, [], {}, NOW))

    def html(self):
        return costs.render(self.ROUTER, self.SONIOX, {"OpenRouter": 5.9, "Soniox": 4.3186}, NOW)

    def test_a_program_is_one_sum_over_both_services(self):
        self.assertEqual([(p, n, round(usd, 4)) for p, n, usd, _parts in costs.by_program(self.ROUTER, self.SONIOX)], [
            ("presenter-snv", 8161, 12.9359), ("bez mena", 200, 1.5), ("david3", 2, 0.5), ("<b>x</b>", 1, 0.02), ("airuleset", 6, 0.01), ("songplayer", 2, 0.004)])

    def test_what_the_owner_reads(self):
        html = self.html()
        for text in ("12,94", "Soniox", "čítanie nahlas", "study-audio", "gemini-3.8-flash", "prepis porád", "diktovanie", "&lt; 0,01", "5,90", "4,32", "30. 12. 2026 13:00", "Zbor SNV"):
            self.assertIn(text, html)
        self.assertIn("&lt;b&gt;x&lt;/b&gt;", html)
        self.assertNotIn("<b>x</b>", html)
        self.assertNotIn("20260902", html)
        self.assertNotIn("http", html.replace('http-equiv', ''))        # it asks nobody for anything

    def test_the_command_writes_the_page_whole(self):
        page = self.dir / "dash/naklady.html"
        page.parent.mkdir()
        router = FakeRouter([{"api_key_id": "presenter-snv", "model": "google/x", "total_usage": 1.0, "request_count": 3}], left=5.9)
        with mock.patch.object(costs, "PAGE", page), mock.patch.object(ai, "router", router), mock.patch.object(ai, "soniox_org", FakeOrg()), \
                mock.patch.object(ai, "soniox_get", lambda key, path, **q: {"usage_logs": [], "next_page_cursor": None}), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(costs.main(), 0)
            self.assertIn("presenter-snv", page.read_text())
            page.write_text("before")
            router.truncated = True
            with self.assertRaises(RuntimeError):
                costs.main()
        self.assertEqual((page.read_text(), [p.name for p in page.parent.iterdir()]), ("before", ["naklady.html"]))

    def test_it_lies_where_the_owners_web_terminal_looks_for_it(self):
        import cli_webterm_zbynek
        self.assertEqual(costs.PAGE, cli_webterm_zbynek.WEBTERM_ZBYNEK_DASH_DIR / gateway.COSTS_FILE)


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
        self.assertEqual(argv[-1], "needs-owner-action")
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
        self.assertEqual(self.run_job(state), [])
        for hours, starts in ((23, 0), (25, 1)):
            self.run_job({job.STATE_KEY: {"credit": self.T + 1, "soniox": self.T + 1}}, written=self.T - hours * 3600)
            self.assertEqual(len(self.started), starts, hours)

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
