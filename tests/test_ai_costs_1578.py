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

    def __init__(self, left="4.3186", week="0.41", projects=("Zbor SNV", "Vlastne"), keys=(), no_delete=False):
        self.left, self.week, self.projects, self.names, self.no_delete = left, week, list(projects), list(keys), no_delete
        self.asked, self.made = [], []

    def __call__(self, path, body=None, method=None):
        self.asked.append((path, body, method))
        if method == "DELETE":
            if self.no_delete:
                raise RuntimeError("Soniox: 500")
            return {}
        if path == "/balance":
            return {"available_balance_usd": self.left, "used_balance_usd": "25.68", "autopay_enabled": False}
        if path.startswith("/usage/summary?"):
            return {"total": {"total_cost_usd": self.week}, "projects": []}
        if path == "/projects":
            return {"projects": [{"id": "p%d" % i, "name": n} for i, n in enumerate(self.projects)]}
        if path.endswith("/api-keys") and body:
            self.made.append((path.split("/")[2], body))
            return {"id": "k9", "key": "snx_%s_%d" % (path.split("/")[2], len(self.made)), "name": body["name"]}
        if path.endswith("/api-keys"):
            return {"api_keys": [{"id": "k1", "name": n} for n in self.names]}
        raise AssertionError(path)


class Tmp(unittest.TestCase):
    def setUp(self):
        self.dir = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(mock.patch.object(ai, "SONIOX_READ", str(self.dir / "read.json")))


class Organization(Tmp):
    def test_the_credit_and_the_last_week(self):
        org = FakeOrg()
        self.assertEqual(ai.soniox_credit(org, NOW), (4.3186, 0.41))
        self.assertIn("start_time=2026-12-23T12%3A00%3A00Z&end_time=2026-12-30T12%3A00%3A00Z", org.asked[-1][0] + org.asked[0][0])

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
        self.assertEqual(list(first), ["Zbor SNV", "Vlastne"])
        self.assertEqual([b["permissions"] for _p, b in org.made], [["usage:read"]] * 2)
        self.assertEqual((self.dir / "read.json").stat().st_mode & 0o777, 0o600)
        org.projects.append("Zbor PP")                     # the owner has added one
        self.assertEqual({**first, "Zbor PP": "snx_p2_3"}, ai.readers(org))
        org.projects = ["Kostol", "Vlastne", "Zbor PP"]        # renamed: the same project, the same key
        self.assertEqual(ai.readers(org)["Kostol"], first["Zbor SNV"])
        self.assertEqual(len(org.made), 3)

    def test_the_log_of_every_project_is_read_with_its_own_key(self):
        logs = {"snx_p0_1": [("presenter snv study-audio", "tts-rt-v2", "0.5")], "snx_p1_2": [("", "stt-async-v6", "0.25"), ("airuleset-webterm", "stt-rt-v6", "1")]}

        def get(key, path, **query):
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

    def test_a_line_of_a_settings_file_is_replaced_here_and_elsewhere(self):
        old = self.dir / "s.env"
        old.write_text(NAME + "=old\n")
        with self.assertRaises(subprocess.CalledProcessError), contextlib.redirect_stderr(io.StringIO()):
            ai.to_file("here:%s" % old, line=NAME)("new")
        self.assertEqual(old.read_text(), NAME + "=old\n")
        ai.to_file("here:%s" % old, line=NAME, replace=True)("new")
        self.assertEqual((old.read_text(), old.stat().st_mode & 0o777), (NAME + "=new\n", 0o600))
        self.assertEqual([p.name for p in self.dir.iterdir()], ["s.env"])
        calls = []
        ai.to_file("a@h:~/x y", run=lambda argv, **k: calls.append((argv, k["input"])), line="K", replace=True)("v")
        self.assertEqual((calls[0][0][0], calls[0][1]), ("ssh", "K=v\n"))
        self.assertIn("mv", calls[0][0][-1])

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
        for wrong in (argv[:4], ["mint", "x", "--workspace", "w", "--to", "a@h:f"], argv[:4] + ["--to", "a@h:f"]):
            with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
                ai.main(wrong)


class Page(Tmp):
    ROUTER = [{"api_key_id": "presenter-snv", "model": "google/gemini-3.8-flash-20260902", "total_usage": 1.3559, "request_count": 161},
              {"api_key_id": "songplayer", "model": "google/gemini-4-hydrogen", "total_usage": 0.004, "request_count": 2}]
    SONIOX = [("Zbor SNV", "presenter snv study-audio", "tts-rt", 8000, 11.58), ("Vlastne", "meeting-analysis david3", "stt-async", 2, 0.5),
              ("Vlastne", "airuleset-webterm", "stt-rt", 6, 0.01), ("My First Project", "no tag", "stt-rt", 200, 1.5), ("Vlastne", "<b>x</b>", "stt-rt", 1, 0.02)]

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
            gw._PWA_ASSETS = {}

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

    def run_job(self, state, org=None, open_titles=(), **kw):
        self.gh, self.started, self.org = FakeGh(open_titles), [], org or FakeOrg()
        return job.run_job(self.T, state, ask=FakeRouter(left=30.0), gh=self.gh, org=self.org, present=True, soniox=True, searched=self.T,
                           launch=lambda *a: self.started.append(a) or (True, "why"), **kw)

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
        self.assertEqual(state[job.STATE_KEY]["page"], self.T + self.DAY)
        self.assertEqual(self.run_job(state), [])

    def test_a_dry_run_starts_nothing(self):
        for due in ({"credit": self.T + 1}, {"credit": self.T + 1, "soniox": self.T + 1}):
            state = {job.STATE_KEY: dict(due)}
            self.assertEqual(len(self.run_job(state, FakeOrg(left="0"), dry_run=True)), 1)
            self.assertEqual((state, self.gh.calls, self.started), ({job.STATE_KEY: due}, [], []))


if __name__ == "__main__":
    unittest.main()
