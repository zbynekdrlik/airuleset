"""#1370: publish-app with injected fake Cloudflare clients: a published app = Access FIRST,
then tunnel ingress, then a proxied CNAME."""
import copy
import io
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import cli_cloudflare_dns as dns            # noqa: E402
import cli_publish_app as pa                 # noqa: E402
import cli_published_apps as table           # noqa: E402
import cli_tunnel_remote_config as trc       # noqa: E402
import cli_webterm_access as wa              # noqa: E402

TUN = "e2332e11-6408-4568-a1ed-a097492a1356"


def _app(host, app_id=None):
    return {"id": app_id or "app-" + host, "domain": host, "policies": [
        {"id": "allow-" + host, "name": "allowed", "decision": "allow", "precedence": 1,
         "include": [{"email": {"email": "o@x"}}]}]}


RULE = "No app opens without a login because of the address"


class FakeCF:
    """One fake for Access, Tunnel and DNS routes; records every write."""

    def __init__(self, apps, tunnel_remote=True, ingress=None, records=None,
                 list_status=200):
        self.apps = copy.deepcopy(apps)
        self.writes = []
        self.order = []
        self.tunnel_remote = tunnel_remote
        self.tunnel_info = {"name": "othertunnel", "status": "healthy"}
        self.connectors = [{"id": "0a0b0c0d-1111", "conns": [{}, {}]}]
        self.config = {"ingress": ingress if ingress is not None else
                       [{"hostname": "other.newlevel.media", "service": "http://a"},
                        {"service": "http_status:404"}],
                       "warp-routing": {"enabled": False}}
        self.records = records or {}
        self.list_status = list_status
        self.slept = 0

    def sleep(self, seconds):
        self.slept += seconds

    def __call__(self, method, path, body):
        if method != "GET":
            self.writes.append((method, path, copy.deepcopy(body)))
        if "/access/apps" in path:
            self.order.append("access")
            if method == "GET":
                if self.list_status != 200:
                    return self.list_status, {"success": False,
                                              "errors": [{"message": "boom"}]}
                return 200, {"success": True, "result": copy.deepcopy(self.apps),
                             "result_info": {"total_count": len(self.apps)}}
            if path.endswith("/access/apps") and method == "POST":
                app = dict(body, id="new-app")
                self.apps.append(app)
                return 200, {"success": True, "result": app}
            return 200, {"success": True, "result": {}}
        if "/cfd_tunnel/" in path:
            self.order.append("ingress")
            if path.endswith("/configurations"):
                if method == "GET":
                    return 200, {"success": True, "result": {"config": self.config,
                                                             "version": 3}}
                return 200, {"success": True, "result": {"version": 4}}
            if path.endswith("/connections"):
                return 200, {"success": True, "result": self.connectors}
            return 200, {"success": True, "result": dict(self.tunnel_info,
                                                         remote_config=self.tunnel_remote)}
        if path.startswith("/zones"):
            self.order.append("dns")
            if path.startswith("/zones?name="):
                return 200, {"success": True, "result": [{"id": "z1"}]}
            if method == "GET":
                rtype = path.rsplit("type=", 1)[1]
                rec = self.records.get(rtype)
                return 200, {"success": True, "result": [rec] if rec else []}
            return 200, {"success": True, "result": {"id": "r1"}}
        raise AssertionError("unexpected route %s %s" % (method, path))


def _access(fake):
    return wa.AccessClient("acc", token="t", transport=fake)


def _clients(fake):
    return (_access(fake), trc.TunnelConfigClient("acc", token="t", transport=fake),
            dns.DnsClient(token="t", transport=fake))


APPS = [_app("prsnv.newlevel.media"), _app("prpp.newlevel.media")]


class TestTable(unittest.TestCase):

    def test_default_allow_list_is_the_claudy_pair(self):
        self.assertEqual(list(table.PUBLISH_ALLOWED_EMAILS),
                         wa.WEBTERM_ACCESS_APPS["claudy"]["allowed_emails"])

    def test_data_leaf_imports_nothing(self):
        src = (ROOT / "cli_published_apps.py").read_text()
        self.assertNotIn("\nimport ", src)
        self.assertNotIn("\nfrom ", src)


class TestListing(unittest.TestCase):

    def test_an_unreadable_listing_is_no_empty_one(self):
        with self.assertRaisesRegex(pa.ListingError, "HTTP 403"):
            pa.list_apps(_access(FakeCF(APPS, list_status=403)))

    def test_a_paged_listing_is_refused(self):
        fake = FakeCF(APPS)

        def paged(method, path, body):
            st, d = fake(method, path, body)
            d["result_info"] = {"total_count": 500}
            return st, d
        with self.assertRaisesRegex(pa.ListingError, "paged"):
            pa.list_apps(_access(paged))

    def test_apply_from_a_worktree_is_refused_before_any_client(self):
        args = types.SimpleNamespace(host="newapp.newlevel.media", tunnel=TUN, origin="https://127.0.0.1:443",
                                     apply=True, _is_worktree_fn=lambda: True)
        with mock.patch.object(pa, "_clients", side_effect=AssertionError("token read")), \
                mock.patch("sys.stdout", new_callable=io.StringIO):
            self.assertEqual(pa.cmd_publish_app(args), 1)


class TestPublishApp(unittest.TestCase):

    def _publish(self, host, fake, **kw):
        a, t, d = _clients(fake)
        out = io.StringIO()
        kw.setdefault("login", lambda h: fake.order.append("login") or True)
        rc = pa.publish(host, TUN, "https://127.0.0.1:443", access_client=a,
                        tunnel_client=t, dns_client=d, out=out, sleep=fake.sleep, **kw)
        return rc, out.getvalue()

    def test_order_is_access_then_dns_then_the_login_answers_then_ingress(self):
        fake = FakeCF(APPS)
        rc, log = self._publish("newapp.newlevel.media", fake, dry_run=False,
                                origin_server_name="newapp.newlevel.media")
        self.assertEqual(rc, 0, log)
        kinds = [p.split("/")[3] if "/accounts/" in p else "zones"
                 for _m, p, _b in fake.writes]
        self.assertEqual(kinds, ["access", "zones", "cfd_tunnel"])
        self.assertGreater(fake.order.index("login"), max(i for i, k in enumerate(fake.order) if k == "dns"))
        self.assertEqual(fake.order[-1], "ingress")
        _m, _p, app = fake.writes[0]
        self.assertEqual(app["session_duration"], "730h")
        self.assertEqual([i["email"]["email"] for i in app["policies"][0]["include"]],
                         list(table.PUBLISH_ALLOWED_EMAILS))
        self.assertFalse(any(p["decision"] == "bypass" for p in app["policies"]))
        _m, _p, cfg = fake.writes[2]
        ing = cfg["config"]["ingress"]
        self.assertEqual(ing[-1], {"service": "http_status:404"})
        self.assertEqual(ing[-2], {"hostname": "newapp.newlevel.media",
                                   "service": "https://127.0.0.1:443",
                                   "originRequest": {"originServerName":
                                                     "newapp.newlevel.media"}})
        self.assertEqual(ing[0]["hostname"], "other.newlevel.media")
        self.assertEqual(cfg["config"]["warp-routing"], {"enabled": False})
        _m, _p, rec = fake.writes[1]
        self.assertEqual(rec["content"], TUN + ".cfargotunnel.com")
        self.assertTrue(rec["proxied"])

    def test_the_way_stays_shut_while_the_login_does_not_answer(self):
        """#1633: some 20 s after the publish the new name answered without a login."""
        fake = FakeCF(APPS)
        rc, log = self._publish("newapp.newlevel.media", fake, dry_run=False, login=lambda h: False)
        self.assertEqual(rc, 1, log)
        self.assertFalse(any("cfd_tunnel" in p for _m, p, _b in fake.writes))
        self.assertIn("the way to the app stays shut", log)
        self.assertGreaterEqual(fake.slept, 120)

    def test_the_login_has_to_answer_several_times_in_a_row(self):
        fake, said = FakeCF(APPS), [True, True, False, False] + [True] * 40
        asked = []
        rc, log = self._publish("newapp.newlevel.media", fake, dry_run=False,
                                login=lambda h: asked.append(h) or said[len(asked) - 1])
        self.assertEqual(rc, 0, log)
        self.assertEqual(asked, ["newapp.newlevel.media"] * (4 + pa.LOGIN_IN_A_ROW))
        self.assertGreaterEqual(pa.LOGIN_IN_A_ROW, 3)

    def test_the_plan_and_an_app_that_is_there_do_not_ask_for_the_login(self):
        host = "newapp.newlevel.media"
        there = FakeCF(APPS + [_app(host)],
                       ingress=[{"hostname": host, "service": "https://127.0.0.1:443"}, {"service": "http_status:404"}],
                       records={"CNAME": {"id": "c", "content": TUN + ".cfargotunnel.com"}})
        for fake, dry in ((FakeCF(APPS), True), (there, False)):
            rc, log = self._publish(host, fake, dry_run=dry)
            self.assertEqual(rc, 0, log)
            self.assertNotIn("login", fake.order)

    def test_a_public_app_has_no_login_to_wait_for(self):
        host = "newapp.newlevel.media"
        fake = FakeCF(APPS)
        rc, log = self._publish(host, fake, dry_run=False, public=True, public_table={host: "x"})
        self.assertEqual(rc, 0, log)
        self.assertNotIn("login", fake.order)
        self.assertTrue(any("cfd_tunnel" in p for _m, p, _b in fake.writes))

    def test_what_counts_as_the_login(self):
        """At every address of the name; anything else is no login yet."""
        gate = (302, "https://church.cloudflareaccess.com/cdn-cgi/access/login/newapp.newlevel.media?x=1")
        for answers, want in (({"a": gate, "b": gate}, True), ({"a": gate, "b": (502, "")}, False),
                              ({"a": (200, "")}, False), ({"a": (302, "https://elsewhere.example/login")}, False),
                              ({"a": (302, "https://evil.example/?x=.cloudflareaccess.com/")}, False),
                              ({"a": OSError("no way")}, False), ({}, False)):
            def ask(address, host):
                if isinstance(answers[address], Exception):
                    raise answers[address]
                return answers[address]
            self.assertIs(pa.login_answers("newapp.newlevel.media", addresses=lambda h: sorted(answers), ask=ask), want, answers)

    def test_a_name_that_nobody_resolves_yet_has_no_login(self):
        def nobody(host):
            raise OSError("no answer")
        self.assertIs(pa.login_answers("newapp.newlevel.media", addresses=nobody, ask=None), False)

    def test_the_plan_says_which_computer_the_tunnel_is(self):
        """#1561: an app of the MBC computer went into the FOH computer's tunnel;
        the plan showed a bare UUID and the login page came all the same."""
        for dry in (True, False):
            rc, log = self._publish("newapp.newlevel.media", FakeCF(APPS), dry_run=dry)
            self.assertEqual(rc, 0, log)
            line = [ln for ln in log.splitlines() if "tunnel:" in ln]
            self.assertEqual(len(line), 1, log)
            for part in ("othertunnel", "healthy", "other.newlevel.media", "connector 0a0b0c0d"):
                self.assertIn(part, line[0])
            self.assertLess(log.index("tunnel:"), log.index("ingress:"))

    def test_a_tunnel_without_a_connector_is_named_so(self):
        fake = FakeCF(APPS)
        fake.tunnel_info, fake.connectors = {"name": "new", "status": "inactive"}, None
        fake.config["ingress"] = [{"service": "http_status:404"}]
        _rc, log = self._publish("newapp.newlevel.media", fake, dry_run=True)
        self.assertIn("tunnel: new, inactive, serves nothing yet, connector NONE", log)

    def test_dry_run_writes_nothing(self):
        fake = FakeCF(APPS)
        rc, log = self._publish("newapp.newlevel.media", fake, dry_run=True)
        self.assertEqual(rc, 0, log)
        self.assertEqual(fake.writes, [])
        self.assertEqual(log.count("[would]"), 3)

    def test_locally_managed_tunnel_is_refused_and_dns_never_runs(self):
        fake = FakeCF(APPS, tunnel_remote=False)
        rc, log = self._publish("newapp.newlevel.media", fake, dry_run=False)
        self.assertEqual(rc, 1)
        self.assertNotIn("dns", fake.order)
        self.assertFalse(any("cfd_tunnel" in p for _m, p, _b in fake.writes))
        self.assertIn("LOCALLY managed", log)

    def test_existing_a_record_is_a_conflict(self):
        fake = FakeCF(APPS, records={"A": {"id": "a", "content": "10.77.9.202"}})
        rc, log = self._publish("newapp.newlevel.media", fake, dry_run=False)
        self.assertEqual(rc, 1)
        self.assertFalse(any(p.startswith("/zones") and m == "POST"
                             for m, p, _b in fake.writes))
        self.assertIn("10.77.9.202", log)

    def test_second_run_is_idempotent(self):
        host = "newapp.newlevel.media"
        fake = FakeCF(APPS + [_app(host)],
                      ingress=[{"hostname": host, "service": "https://127.0.0.1:443"},
                               {"service": "http_status:404"}],
                      records={"CNAME": {"id": "c", "content": TUN + ".cfargotunnel.com"}})
        rc, log = self._publish(host, fake, dry_run=False)
        self.assertEqual(rc, 0, log)
        self.assertEqual(fake.writes, [])

    def test_host_routed_elsewhere_is_refused(self):
        host = "newapp.newlevel.media"
        fake = FakeCF(APPS, ingress=[{"hostname": host, "service": "http://b"},
                                        {"service": "http_status:404"}])
        rc, log = self._publish(host, fake, dry_run=False)
        self.assertEqual(rc, 1)
        self.assertFalse(any("cfd_tunnel" in p for _m, p, _b in fake.writes))

    def test_validation(self):
        self.assertIn("ONE flat label", pa.validate("a.b.newlevel.media", TUN, "http://x"))
        self.assertIn("zone", pa.validate("a.example.com", TUN, "http://x"))
        self.assertIn("UUID", pa.validate("a.newlevel.media", "abc", "http://x"))
        self.assertIsNone(pa.validate("a.newlevel.media", TUN, "https://127.0.0.1:443"))


class TestGlobalRule(unittest.TestCase):
    """The rule reaches every session: one always-on pointer line + the full
    doctrine injected on the publish action (and a prompt asking for it)."""

    COMPANION = ROOT / "skills" / "cloudflare-api-tokens" / "published-apps.md"

    def _hook(self, payload):
        import json
        import subprocess
        import tempfile
        sys.path.insert(0, str(ROOT / "tests"))
        from _hook_state_cleanup import hermetic_hook_env
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = hermetic_hook_env(self, TMPDIR=tmp.name)
        r = subprocess.run(["bash", str(ROOT / "hooks" / "inject-situational-rule.sh")],
                           input=json.dumps(payload), capture_output=True, text=True,
                           env=env)
        out = r.stdout.strip()
        return json.loads(out)["hookSpecificOutput"]["additionalContext"] if out else ""


    def test_companion_states_the_rule(self):
        body = " ".join(self.COMPANION.read_text().split())
        for phrase in ("CNAME to a local-only name", "never a plain A record",
                       "renewed in-process", "no external probe, alert or ticket", "check_lan_dns",
                       "after the owner confirms that app", RULE,
                       "does not ask the owner how",
                       "gh issue create -R zbynekdrlik/airuleset", "Access app first"):
            self.assertIn(phrase, body)
        self.assertNotIn("Never a router change", body)

    def test_publish_command_injects_the_companion(self):
        ctx = self._hook({"session_id": "s1370a", "tool_name": "Bash", "tool_input": {
            "command": "python3 airuleset.py publish-app x.newlevel.media --tunnel u "
                       "--origin https://127.0.0.1:443"}})
        self.assertIn(RULE, ctx)

    def test_cofits_with_the_cloudflare_token_body(self):
        ctx = self._hook({"session_id": "s1370b", "tool_name": "Bash", "tool_input": {
            "command": "curl -s https://api.cloudflare.com/client/v4/zones; "
                       "python3 airuleset.py publish-app x.newlevel.media"}})
        self.assertIn(RULE, ctx)
        self.assertIn("published-apps.md", ctx)
        self.assertIn("cloudflare-api-tokens/SKILL.md", ctx)

    def test_prompt_asking_for_access_injects(self):
        ctx = self._hook({"session_id": "s1370c", "hook_event_name": "UserPromptSubmit",
                          "prompt": "daj appku za Cloudflare Access a bez hesla v zbore"})
        self.assertIn(RULE, ctx)

    def test_unrelated_command_does_not_inject(self):
        ctx = self._hook({"session_id": "s1370d", "tool_name": "Bash",
                          "tool_input": {"command": "python3 -m pytest tests/test_publish.py"}})
        self.assertNotIn(RULE, ctx)


if __name__ == "__main__":
    unittest.main()
