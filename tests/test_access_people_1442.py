"""Issue 1442 — `publish-app --sync-people`: the per-app people list of an Access app.

Design 21.12.2026 (approach 1): the allow policy of every host listed in the
PRIVATE controller config `~/.config/airuleset/access-people.json` is
reconciled to the default pair (`PUBLISH_ALLOWED_EMAILS`) + that host's extra
addresses. The repo is public, so nothing here prints or stores a third-party
address: every fake address is built by concatenation and every test asserts
that no address reaches stdout/stderr. No real Cloudflare call is possible:
the transport is a fake, and the real HTTP layer and sockets raise.
"""
import copy
import http.client
import io
import json
import re
import socket
import sys
import tempfile
import types
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import cli_drop_gateway as dg               # noqa: E402
import cli_publish_app as pa                 # noqa: E402
import cli_service_routes as sr              # noqa: E402
import cli_venue_bypass_apps as table        # noqa: E402
import cli_webterm_access as wa              # noqa: E402

AT = "@"
READER = "reader" + AT + "example.org"
HELPER = "helper" + AT + "example.net"
OLD = "former" + AT + "example.org"
PAIR = list(table.PUBLISH_ALLOWED_EMAILS)
NAME = table.PUBLISH_ALLOW_POLICY_NAME
SNV, PP, BA = ("prsnv.newlevel.media", "prpp.newlevel.media", "prba.newlevel.media")
SERVICE_TOKEN = {"service_token": {"token_id": "tok-1"}}
_REAL_HTTP = wa.AccessClient._http          # the real HTTP layer, before any patch


def _emails(addresses):
    return [{"email": {"email": a}} for a in addresses]


def _allow(pid, addresses, name="presenter allowed users", **extra):
    pol = {"id": pid, "name": name, "decision": "allow", "precedence": 2,
           "include": _emails(addresses), "exclude": [], "require": [],
           "created_at": "2026-11-01T00:00:00Z", "updated_at": "2026-12-05T00:00:00Z"}
    pol.update(extra)
    return pol


def _bypass(pid):
    return {"id": pid, "name": "venue LAN", "decision": "bypass", "precedence": 1,
            "include": [{"ip": {"ip": "192.0.2.1/32"}}], "exclude": [], "require": []}


def _app(host, *policies):
    return {"id": "app-" + host.split(".")[0], "domain": host, "type": "self_hosted",
            "policies": list(policies)}


class FakeAccess:
    """The Access API as one transport: the app listing, and per app-scoped
    policy a GET and a PUT (the PUT replaces the stored policy, like Cloudflare).
    Any other route fails the test, so a create, a delete or a write to a
    second policy can never pass unnoticed."""

    def __init__(self, apps, readback=None, put_status=200, put_message="bad",
                 list_status=200, list_message="denied", get_statuses=(),
                 listing_omits=(), put_raises_for=None, fresh=None,
                 get_raises=None, list_raises=None, list_body=None,
                 readback_raises=None, put_reply=None, list_reply=None):
        self.apps = copy.deepcopy(apps)
        self.writes = []
        self.reads = []
        self.readback = readback            # applied to a GET after the PUT only
        self.put_status = put_status
        self.put_message = put_message
        self.list_status = list_status
        self.list_message = list_message
        self.get_statuses = list(get_statuses)    # consumed per policy GET
        self.listing_omits = listing_omits  # policy keys the app listing leaves out
        self.put_raises_for = put_raises_for
        self.fresh = fresh                  # applied to a GET before the PUT only
        self.get_raises = get_raises        # {app_id: exception} on a policy GET
        self.list_raises = list_raises
        self.list_body = list_body
        self.readback_raises = readback_raises  # {app_id: exception}, GET after PUT
        self.put_reply = put_reply          # {app_id: (status, raw body)} for a PUT
        self.list_reply = list_reply        # (status, raw body) for the listing
        self.written = set()

    def _policy(self, app_id, pid):
        app = next(a for a in self.apps if a["id"] == app_id)
        return next(p for p in app["policies"] if p["id"] == pid)

    def _listing(self):
        apps = copy.deepcopy(self.apps)
        for app in apps:
            for pol in app["policies"]:
                for key in self.listing_omits:
                    pol.pop(key, None)
        return apps

    def __call__(self, method, path, body):
        if method == "GET" and path.endswith("/access/apps?per_page=1000"):
            if self.list_raises is not None:
                raise self.list_raises
            if self.list_reply is not None:
                return self.list_reply
            if self.list_status != 200:
                return self.list_status, (self.list_body or {
                    "success": False, "errors": [{"message": self.list_message}]})
            return 200, {"success": True, "result": self._listing(),
                         "result_info": {"total_count": len(self.apps)}}
        m = re.search(r"/access/apps/([^/]+)/policies/([^/?]+)$", path)
        if m and method == "PUT":
            self.writes.append((method, path, copy.deepcopy(body)))
            if self.put_raises_for == m.group(1):
                raise urllib.error.URLError("connection reset")
            if m.group(1) in (self.put_reply or {}):
                return self.put_reply[m.group(1)]
            if self.put_status != 200:
                return self.put_status, {"success": False,
                                         "errors": [{"message": self.put_message}]}
            pol = self._policy(m.group(1), m.group(2))
            pol.clear()
            pol.update(copy.deepcopy(body), id=m.group(2))
            self.written.add(path)
            return 200, {"success": True, "result": copy.deepcopy(pol)}
        if m and method == "GET":
            self.reads.append(path)
            if (self.get_raises or {}).get(m.group(1)) is not None:
                raise self.get_raises[m.group(1)]
            if path in self.written and m.group(1) in (self.readback_raises or {}):
                raise self.readback_raises[m.group(1)]
            status = self.get_statuses.pop(0) if self.get_statuses else 200
            if status != 200:
                return status, {"success": False,
                                "errors": [{"message": "gone " + READER}]}
            got = copy.deepcopy(self._policy(m.group(1), m.group(2)))
            if self.readback is not None and path in self.written:
                got = self.readback(got)
            if self.fresh is not None and path not in self.written:
                got = self.fresh(got)
            return 200, {"success": True, "result": got}
        raise AssertionError("unexpected route %s %s" % (method, path))


class _NoNetwork(unittest.TestCase):
    """Every test here: the real HTTP layer and any socket connect raise."""

    def setUp(self):
        boom = AssertionError("network call under pytest (issue 1442 tests)")
        for target in (mock.patch.object(wa.AccessClient, "_http", side_effect=boom),
                       mock.patch.object(socket.socket, "connect", side_effect=boom),
                       mock.patch.object(socket, "create_connection", side_effect=boom)):
            target.start()
            self.addCleanup(target.stop)

    def assertNoAddress(self, text):
        self.assertNotIn(AT, text)
        for a in (READER, HELPER, OLD, *PAIR):
            self.assertNotIn(a, text)


class TestSync(_NoNetwork):

    def _sync(self, apps, people, dry_run=False, **kw):
        fake = FakeAccess(apps, **kw)
        out = io.StringIO()
        rc = pa.sync_people(wa.AccessClient("acc", token="t", transport=fake), people,
                            dry_run=dry_run, out=out)
        log = out.getvalue()
        self.assertNoAddress(log)
        return rc, fake, log

    def test_dry_run_prints_counts_only_and_writes_nothing(self):
        apps = [_app(SNV, _allow("pol-snv", PAIR + [OLD]))]
        rc, fake, log = self._sync(apps, {SNV: (READER,)}, dry_run=True)
        self.assertEqual(rc, 0, log)
        self.assertEqual(fake.writes, [])
        self.assertIn("%s: allow policy" % SNV, log)
        self.assertIn("pol-snv", log)
        self.assertIn("+1 -1", log)
        self.assertIn("dry run", log)

    def test_apply_writes_the_exact_include_and_keeps_every_other_field(self):
        pol = _allow("pol-ba", PAIR, precedence=3, session_duration="24h",
                     require=[{"group": {"id": "grp-1"}}],
                     exclude=[{"geo": {"country_code": "XX"}}])
        pol["include"] = [SERVICE_TOKEN] + pol["include"]
        rc, fake, log = self._sync([_app(BA, _bypass("byp-ba"), pol)],
                                   {BA: (READER, HELPER)})
        self.assertEqual(rc, 0, log)
        (method, path, body), = fake.writes
        self.assertEqual(method, "PUT")
        self.assertTrue(path.endswith("/access/apps/app-prba/policies/pol-ba"), path)
        self.assertEqual(body["include"],
                         [SERVICE_TOKEN] + _emails(PAIR + [READER, HELPER]))
        kept = {k: v for k, v in pol.items()
                if k not in ("id", "created_at", "updated_at", "include")}
        self.assertEqual({k: v for k, v in body.items() if k != "include"}, kept)
        self.assertEqual(fake.reads, [path, path])     # fresh read + read-back
        self.assertIn("+2 -0", log)
        self.assertIn("1 other include(s) kept", log)
        self.assertIn("read back", log)

    def test_default_pair_is_always_present(self):
        rc, fake, _log = self._sync([_app(SNV, _allow("pol-snv", [OLD]))], {SNV: ()})
        self.assertEqual(rc, 0)
        (_m, _p, body), = fake.writes
        self.assertEqual(body["include"], _emails(PAIR))

    def test_an_only_list_takes_the_default_pair_out(self):
        rc, fake, log = self._sync([_app(SNV, _allow("p1", [*PAIR, OLD]))], {SNV: pa.WholeList((PAIR[0], READER))})
        self.assertEqual(rc, 0, log)
        self.assertEqual([i["email"]["email"] for i in fake.writes[0][2]["include"]], [PAIR[0], READER])
        self.assertIn("+1 -2 (2 e-mails)", log)

    def test_an_only_list_is_refused_while_others_still_get_in(self):
        """The list would be written and read back OK, and people outside it could log in all the same."""
        everyone = {"everyone": {}}
        for extra in (everyone, {"email_domain": {"domain": "example.org"}}):
            pol = _allow("p1", list(PAIR))
            pol["include"].append(extra)
            rc, fake, log = self._sync([_app(SNV, pol)], {SNV: pa.WholeList((READER,))})
            self.assertEqual((rc, fake.writes), (1, []), log)
            self.assertIn("lets in others", log)
        second = {"id": "p2", "name": "all", "decision": "allow", "precedence": 3, "include": [everyone]}
        for other in (second, _bypass("p3")):
            rc, fake, log = self._sync([_app(SNV, _allow("p1", list(PAIR)), other)], {SNV: pa.WholeList((READER,))})
            self.assertEqual((rc, fake.writes), (1, []), log)
        pol = _allow("p1", list(PAIR))
        pol["include"].append(SERVICE_TOKEN)
        rc, fake, log = self._sync([_app(SNV, pol)], {SNV: pa.WholeList((READER,))})
        self.assertEqual(rc, 0, log)

    def _step(self, app, extras, create=None):
        class Client:
            made = []

            def find_app_by_domain(self, host):
                return app, (200, {})

            def create_app(self, payload):
                self.made.append(payload)
                return create or (200, {"success": True, "result": {"id": "new"}})
        out = io.StringIO()
        ok, _app_ = pa.step_access(Client(), SNV, dry_run=False, out=out, extras=extras)
        self.assertNoAddress(out.getvalue())
        return ok, out.getvalue()

    def test_an_existing_app_with_another_list_stops_the_chain(self):
        app = _app(SNV, _allow("p1", list(PAIR)))
        ok, log = self._step(app, pa.WholeList((PAIR[0], READER)))
        self.assertFalse(ok)
        self.assertIn("--sync-people", log)
        self.assertTrue(self._step(app, None)[0])
        self.assertTrue(self._step(app, ())[0])
        self.assertTrue(self._step(_app(SNV, _allow("p1", [PAIR[0], READER])), pa.WholeList((PAIR[0], READER)))[0])
        self.assertFalse(self._step(_app(SNV, _allow("p1", [*PAIR, OLD])), ())[0])

    def test_an_existing_app_that_lets_in_others_stops_the_chain(self):
        only = pa.WholeList((PAIR[0], READER))
        wide = _allow("p1", list(only))
        wide["include"].append({"everyone": {}})
        everyone = {"id": "p2", "name": "all", "decision": "allow", "precedence": 3, "include": [{"everyone": {}}]}
        for app in (_app(SNV, wide), _app(SNV, _allow("p1", list(only)), everyone), _app(SNV, _allow("p1", list(only)), _bypass("p3"))):
            ok, log = self._step(app, only)
            self.assertFalse(ok, log)
            self.assertIn("lets in others", log)

    def test_a_refused_new_app_never_echoes_an_address(self):
        ok, log = self._step(None, (READER,), create=(400, {"errors": [{"message": "invalid email: " + READER}]}))
        self.assertFalse(ok)
        self.assertIn("create app FAILED", log)

    def test_matching_list_is_unchanged_and_never_written(self):
        apps = [_app(SNV, _allow("pol-snv", [READER] + PAIR))]
        rc, fake, log = self._sync(apps, {SNV: (READER,)})
        self.assertEqual(rc, 0, log)
        self.assertEqual(fake.writes, [])
        self.assertIn("unchanged", log)

    def test_named_publish_policy_is_found(self):
        apps = [_app(PP, _allow("pol-pp", PAIR, name=NAME))]
        rc, fake, _log = self._sync(apps, {PP: (READER,)})
        self.assertEqual(rc, 0)
        self.assertTrue(fake.writes[0][1].endswith("/policies/pol-pp"))

    def test_readback_mismatch_is_rc1(self):
        def drop_one(pol):
            pol["include"] = pol["include"][:-1]
            return pol
        rc, fake, log = self._sync([_app(SNV, _allow("pol-snv", PAIR))],
                                   {SNV: (READER,)}, readback=drop_one)
        self.assertEqual(rc, 1)
        self.assertEqual(len(fake.writes), 1)
        self.assertIn("read-back", log)

    def test_readback_losing_a_service_token_include_is_rc1(self):
        pol = _allow("pol-snv", PAIR)
        pol["include"] = [SERVICE_TOKEN] + pol["include"]

        def drop_token(got):
            got["include"] = [i for i in got["include"] if "service_token" not in i]
            return got
        rc, _fake, _log = self._sync([_app(SNV, pol)], {SNV: (READER,)},
                                     readback=drop_token)
        self.assertEqual(rc, 1)

    def test_bypass_and_service_token_policies_are_never_touched(self):
        token_rule = {"id": "svc-snv", "name": "egress bot", "decision": "non_identity",
                      "precedence": 3, "include": [SERVICE_TOKEN]}
        apps = [_app(SNV, _bypass("byp-snv"), _allow("pol-snv", PAIR), token_rule)]
        rc, fake, log = self._sync(apps, {SNV: (READER,)})
        self.assertEqual(rc, 0, log)
        self.assertEqual(len(fake.writes), 1)
        self.assertTrue(fake.writes[0][1].endswith("/policies/pol-snv"))
        stored = {p["id"]: p for p in fake.apps[0]["policies"]}
        self.assertEqual(stored["byp-snv"], _bypass("byp-snv"))
        self.assertEqual(stored["svc-snv"], token_rule)

    def test_two_people_policies_are_refused(self):
        apps = [_app(SNV, _allow("a1", PAIR), _allow("a2", [READER], name=NAME))]
        rc, fake, log = self._sync(apps, {SNV: (READER,)})
        self.assertEqual(rc, 1)
        self.assertEqual(fake.writes, [])
        self.assertIn("exactly one", log)

    def test_no_people_policy_is_refused(self):
        everyone = {"id": "e1", "name": "all", "decision": "allow", "precedence": 1,
                    "include": [{"everyone": {}}]}
        rc, fake, log = self._sync([_app(SNV, _bypass("b1"), everyone)], {SNV: ()})
        self.assertEqual(rc, 1)
        self.assertEqual(fake.writes, [])
        self.assertIn("exactly one", log)

    def test_reusable_policy_is_refused(self):
        rc, fake, log = self._sync([_app(SNV, _allow("pol-snv", PAIR, reusable=True))],
                                   {SNV: (READER,)})
        self.assertEqual(rc, 1)
        self.assertEqual(fake.writes, [])
        self.assertIn("REUSABLE", log)

    def test_missing_app_is_rc1_for_that_host_only(self):
        apps = [_app(BA, _allow("pol-ba", PAIR))]
        rc, fake, log = self._sync(apps, {SNV: (READER,), BA: (HELPER,)})
        self.assertEqual(rc, 1)
        (_m, path, body), = fake.writes
        self.assertTrue(path.endswith("/policies/pol-ba"))
        self.assertEqual(body["include"], _emails(PAIR + [HELPER]))
        self.assertIn("%s: no Access app" % SNV, log)

    def test_unreadable_listing_writes_nothing(self):
        rc, fake, log = self._sync([_app(SNV, _allow("p", PAIR))], {SNV: ()},
                                   list_status=403)
        self.assertEqual(rc, 1)
        self.assertEqual(fake.writes, [])

    def test_failed_write_never_echoes_an_address(self):
        rc, _fake, log = self._sync([_app(SNV, _allow("p", PAIR))], {SNV: (READER,)},
                                    put_status=400,
                                    put_message="invalid email " + READER)
        self.assertEqual(rc, 1)
        self.assertIn("FAILED", log)

    def test_only_the_allow_policy_is_written_when_deny_and_bypass_hold_emails(self):
        deny = dict(_allow("deny-1", [OLD]), decision="deny", name="blocked")
        byp = dict(_allow("byp-1", [HELPER]), decision="bypass", name="by mail")
        apps = [_app(SNV, deny, byp, _allow("pol-snv", PAIR))]
        rc, fake, log = self._sync(apps, {SNV: (READER,)})
        self.assertEqual(rc, 0, log)
        (_m, path, _b), = fake.writes
        self.assertTrue(path.endswith("/policies/pol-snv"))
        stored = {p["id"]: p for p in fake.apps[0]["policies"]}
        self.assertEqual((stored["deny-1"], stored["byp-1"]), (deny, byp))

    def test_deny_policy_with_emails_alone_is_refused(self):
        deny = dict(_allow("deny-1", PAIR), decision="deny")
        rc, fake, log = self._sync([_app(SNV, deny)], {SNV: ()})
        self.assertEqual((rc, fake.writes), (1, []))
        self.assertIn("exactly one", log)

    def test_policy_without_id_is_refused_and_never_created(self):
        rc, fake, log = self._sync([_app(SNV, _allow(None, PAIR))], {SNV: (READER,)})
        self.assertEqual((rc, fake.writes, fake.reads), (1, [], []))
        self.assertIn("no id", log)

    def test_failed_readback_get_is_rc1(self):
        rc, fake, log = self._sync([_app(SNV, _allow("p", PAIR))], {SNV: (READER,)},
                                   get_statuses=(200, 500))
        self.assertEqual((rc, len(fake.writes)), (1, 1))
        self.assertIn("read-back FAILED", log)

    def test_failed_fresh_read_writes_nothing(self):
        rc, fake, log = self._sync([_app(SNV, _allow("p", PAIR))], {SNV: (READER,)},
                                   get_statuses=(500,))
        self.assertEqual((rc, fake.writes), (1, []))

    def test_readback_with_the_decision_flipped_is_rc1(self):
        def flip(pol):
            pol["decision"] = "bypass"
            return pol
        rc, _fake, log = self._sync([_app(SNV, _allow("p", PAIR))], {SNV: (READER,)},
                                    readback=flip)
        self.assertEqual(rc, 1)
        self.assertIn("decision", log)

    def test_readback_names_the_field_that_differs(self):
        def shorten(pol):
            pol["session_duration"] = "1h"
            return pol
        rc, _fake, log = self._sync(
            [_app(SNV, _allow("p", PAIR, session_duration="24h"))], {SNV: (READER,)},
            readback=shorten)
        self.assertEqual(rc, 1)
        self.assertIn("session_duration", log)

    def test_read_only_fields_are_never_sent(self):
        pol = _allow("p", PAIR, uid="u-1", app_count=1, reusable=False)
        rc, fake, _log = self._sync([_app(SNV, pol)], {SNV: (READER,)})
        self.assertEqual(rc, 0)
        (_m, _p, body), = fake.writes
        for key in ("id", "uid", "app_count", "reusable", "created_at", "updated_at"):
            self.assertNotIn(key, body)

    def test_payload_is_built_from_the_fresh_policy_not_the_listing(self):
        pol = _allow("p", PAIR, session_duration="24h",
                     connection_rules={"ssh": {"usernames": ["x"]}})
        rc, fake, log = self._sync([_app(SNV, pol)], {SNV: (READER,)},
                                   listing_omits=("session_duration", "connection_rules"))
        self.assertEqual(rc, 0, log)
        (_m, _p, body), = fake.writes
        self.assertEqual(body["session_duration"], "24h")
        self.assertEqual(body["connection_rules"], {"ssh": {"usernames": ["x"]}})

    def test_two_apps_on_one_domain_are_refused(self):
        apps = [_app(SNV, _allow("p1", PAIR)), dict(_app(SNV, _allow("p2", PAIR)), id="x")]
        rc, fake, log = self._sync(apps, {SNV: (READER,)})
        self.assertEqual((rc, fake.writes), (1, []))
        self.assertIn("2 Access apps", log)

    def test_listing_error_never_echoes_an_address(self):
        rc, fake, _log = self._sync([_app(SNV, _allow("p", PAIR))], {SNV: ()},
                                    list_status=403, list_message="no " + READER)
        self.assertEqual((rc, fake.writes), (1, []))

    def test_transport_failure_stops_only_that_host(self):
        apps = [_app(SNV, _allow("p-snv", PAIR)), _app(BA, _allow("p-ba", PAIR))]
        rc, fake, log = self._sync(apps, {SNV: (READER,), BA: (HELPER,)},
                                   put_raises_for="app-prsnv")
        self.assertEqual(rc, 1)
        self.assertEqual(len(fake.writes), 2)
        self.assertIn("URLError", log)
        self.assertIn("may have landed", log)
        prba = next(a for a in fake.apps if a["domain"] == BA)
        self.assertEqual(prba["policies"][0]["include"], _emails(PAIR + [HELPER]))

    def test_long_error_without_errors_list_is_redacted_before_truncation(self):
        # "{'detail': '" + 182 x + " " puts the local part at char 195, so the
        # 200-char cut lands inside it, before the "@" a later redaction needs.
        address = "readerlongname" + AT + "example.org"
        body = {"detail": "x" * 182 + " " + address}
        self.assertEqual(str(body).index("reader"), 195)
        got = pa._safe_err(body)
        self.assertNotIn(AT, got)
        self.assertNotIn("read", got)

    def test_policy_name_never_prints_an_address(self):
        rc, _fake, log = self._sync([_app(SNV, _allow("p", PAIR, name="allow " + READER))],
                                    {SNV: (READER,)}, dry_run=True)
        self.assertEqual(rc, 0, log)

    def test_fresh_read_that_is_no_longer_an_allow_policy_writes_nothing(self):
        for change in ({"decision": "bypass"}, {"reusable": True}):
            with self.subTest(change=change):
                rc, fake, log = self._sync([_app(SNV, _allow("p", PAIR))],
                                           {SNV: (READER,)},
                                           fresh=lambda pol, c=change: dict(pol, **c))
                self.assertEqual((rc, fake.writes), (1, []))
                self.assertIn("changed since the listing", log)

    def test_payload_include_comes_from_the_fresh_read(self):
        def add_token(pol):
            pol["include"] = [SERVICE_TOKEN] + pol["include"]
            return pol
        rc, fake, log = self._sync([_app(SNV, _allow("p", PAIR))], {SNV: (READER,)},
                                   fresh=add_token)
        self.assertEqual(rc, 0, log)
        (_m, _p, body), = fake.writes
        self.assertEqual(body["include"], [SERVICE_TOKEN] + _emails(PAIR + [READER]))

    def test_listing_transport_failure_writes_nothing(self):
        rc, fake, log = self._sync([_app(SNV, _allow("p", PAIR))], {SNV: ()},
                                   list_raises=OSError("network down"))
        self.assertEqual((rc, fake.writes), (1, []))
        self.assertIn("OSError", log)

    def test_listing_error_without_errors_list_keeps_no_address_head(self):
        body = {"detail": "x" * 182 + " readerlongname" + AT + "example.org"}
        self.assertEqual(str(body).index("reader"), 195)
        rc, fake, log = self._sync([_app(SNV, _allow("p", PAIR))], {SNV: ()},
                                   list_status=500, list_body=body)
        self.assertEqual((rc, fake.writes), (1, []))
        self.assertNotIn("read", log.split("HTTP 500")[-1])

    def test_truncated_response_stops_only_that_host(self):
        apps = [_app(SNV, _allow("p-snv", PAIR)), _app(BA, _allow("p-ba", PAIR))]
        rc, fake, log = self._sync(
            apps, {SNV: (READER,), BA: (HELPER,)},
            get_raises={"app-prba": http.client.IncompleteRead(b"")})
        self.assertEqual(rc, 1)
        self.assertIn("IncompleteRead", log)
        self.assertTrue(fake.writes[0][1].endswith("/policies/p-snv"))

    def test_failed_fresh_read_in_a_dry_run_says_nothing_was_written(self):
        rc, fake, log = self._sync([_app(SNV, _allow("p", PAIR))], {SNV: (READER,)},
                                   dry_run=True,
                                   get_raises={"app-prsnv": OSError("reset")})
        self.assertEqual((rc, fake.writes), (1, []))
        self.assertIn("nothing written", log)
        self.assertNotIn("may have landed", log)

    def test_default_filled_in_on_write_is_not_a_mismatch(self):
        def fill(pol):
            pol["connection_rules"] = {}
            return pol
        rc, _fake, log = self._sync(
            [_app(SNV, _allow("p", PAIR, connection_rules=None))], {SNV: (READER,)},
            readback=fill)
        self.assertEqual(rc, 0, log)

    def test_readback_that_loosens_a_field_is_a_mismatch(self):
        cases = (("require", [{"group": {"id": "g-1"}}], []),
                 ("approval_required", False, True))
        for key, before, after in cases:
            with self.subTest(key=key):
                rc, _fake, log = self._sync(
                    [_app(SNV, _allow("p", PAIR, **{key: before}))], {SNV: (READER,)},
                    readback=lambda pol, k=key, v=after: dict(pol, **{k: v}))
                self.assertEqual(rc, 1, log)
                self.assertIn("DIFFERS in %s" % key, log)

    def _two_hosts(self, **kw):
        apps = [_app(SNV, _allow("p-snv", PAIR)), _app(BA, _allow("p-ba", PAIR))]
        rc, fake, log = self._sync(apps, {SNV: (READER,), BA: (HELPER,)}, **kw)
        self.assertEqual(rc, 1, log)
        self.assertIn("[changed] %s" % BA, log)
        self.assertTrue(any(p.endswith("/policies/p-ba") for _m, p, _b in fake.writes))
        return fake, log

    def test_readback_transport_failure_stops_only_that_host(self):
        _fake, log = self._two_hosts(readback_raises={"app-prsnv": OSError("reset")})
        self.assertIn("read-back FAILED (OSError)", log)

    def test_malformed_json_on_the_fresh_read_fails_only_that_host(self):
        fake, log = self._two_hosts(
            get_raises={"app-prsnv": json.JSONDecodeError("x", "", 0)})
        self.assertIn("JSONDecodeError", log)
        self.assertFalse(any(p.endswith("/policies/p-snv") for _m, p, _b in fake.writes))

    def test_reply_that_is_not_an_object_after_a_put_may_have_landed(self):
        _fake, log = self._two_hosts(put_reply={"app-prsnv": (200, None)})
        self.assertIn("ValueError", log)
        self.assertIn("may have landed", log)

    def test_server_error_on_the_put_may_have_landed(self):
        rc, _fake, log = self._sync([_app(SNV, _allow("p", PAIR))], {SNV: (READER,)},
                                    put_status=502)
        self.assertEqual(rc, 1, log)
        self.assertIn("may have landed", log)

    def test_fresh_read_whose_result_is_not_a_policy_writes_nothing(self):
        rc, fake, log = self._sync([_app(SNV, _allow("p", PAIR))], {SNV: (READER,)},
                                   fresh=lambda pol: ["not", "a", "policy"])
        self.assertEqual((rc, fake.writes), (1, []))
        self.assertIn("cannot read allow policy", log)

    def test_listing_that_is_not_an_object_writes_nothing(self):
        rc, fake, log = self._sync([_app(SNV, _allow("p", PAIR))], {SNV: ()},
                                   list_reply=(200, ["x"]))
        self.assertEqual((rc, fake.writes), (1, []))
        self.assertIn("ValueError", log)

    def test_listing_error_entry_that_is_a_string_writes_nothing(self):
        rc, fake, log = self._sync([_app(SNV, _allow("p", PAIR))], {SNV: ()},
                                   list_status=500,
                                   list_body={"success": False, "errors": ["no " + READER]})
        self.assertEqual((rc, fake.writes), (1, []))
        self.assertIn("HTTP 500", log)


class TestHttpErrorBody(_NoNetwork):
    """The real HTTP layer with `urlopen` patched: a non-JSON error body."""

    def test_non_json_error_body_reaches_the_message_cut_whole(self):
        page = "<html>" + "y" * 288 + " readerlongname" + AT + "example.org</html>"
        self.assertEqual(page.index("reader"), 295)
        err = urllib.error.HTTPError("https://example.invalid/x", 502, "Bad Gateway",
                                     {}, io.BytesIO(page.encode()))
        with mock.patch("urllib.request.urlopen", side_effect=err):
            st, body = _REAL_HTTP(wa.AccessClient("acc", token="t"), "GET", "/x", None)
        msg = body["errors"][0]["message"]
        self.assertEqual(st, 502)
        self.assertTrue(msg.startswith("<html>yyy"), msg[:20])
        self.assertLessEqual(len(msg), 300)
        self.assertNotIn("read", msg)
        self.assertNotIn(AT, msg)


class TestConfig(_NoNetwork):

    def _load(self, text):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        path = Path(d.name) / "access-people.json"
        path.write_text(text)
        return path

    def _refused(self, text):
        path = self._load(text)
        with self.assertRaises(pa.PeopleConfigError) as cm:
            pa.load_people(str(path))
        msg = str(cm.exception)
        self.assertNoAddress(msg)
        for bare in ("reader.example.org", "example.org"):
            self.assertNotIn(bare, msg)
        return msg

    def test_valid_config(self):
        path = self._load(json.dumps({"PRSNV.newlevel.media": [READER],
                                      BA: [HELPER, " " + OLD + " "], PP: []}))
        self.assertEqual(pa.load_people(str(path)),
                         {SNV: (READER,), BA: (HELPER, OLD), PP: ()})

    def test_only_is_the_whole_list(self):
        path = self._load(json.dumps({SNV: {"only": [PAIR[0], READER]}, BA: [HELPER]}))
        people = pa.load_people(str(path))
        self.assertEqual(pa.allowed(people[SNV]), (PAIR[0], READER))
        self.assertEqual(pa.allowed(people[BA]), (*PAIR, HELPER))
        self.assertEqual(pa.extras_of(SNV, str(path)), (PAIR[0], READER))
        self.assertIsNone(pa.extras_of(PP, str(path)))
        self.assertIsNone(pa.extras_of(SNV, str(path) + ".none"))

    def test_a_new_app_opens_to_its_list_and_to_nobody_else(self):
        path = self._load(json.dumps({SNV: {"only": [PAIR[0], READER]}}))
        for host, want in ((SNV, [PAIR[0], READER]), (PP, list(PAIR))):
            include = pa.access_payload(host, extras=pa.extras_of(host, str(path)))["policies"][0]["include"]
            self.assertEqual([i["email"]["email"] for i in include], want)

    def test_a_list_that_cannot_be_read_is_never_taken_for_none(self):
        path = self._load("{}")
        link = path.with_name("link.json")
        link.symlink_to(path.with_name("gone.json"))
        loop = path.with_name("loop.json")
        loop.symlink_to(loop)
        for bad in (link, loop, path / "below"):
            with self.assertRaises(pa.PeopleConfigError, msg=str(bad)):
                pa.extras_of(SNV, str(bad))

    def test_hosts_another_tool_reconciles_are_refused(self):
        webterm = next(iter(wa.WEBTERM_ACCESS_APPS.values()))["hostname"]
        drop = next(iter(dg.DROP_ACCESS_APPS))
        route = sr.CONTROLLER_SERVICE_ROUTES[0]["hostname"]
        for host, table_name in ((webterm, "WEBTERM_ACCESS_APPS"),
                                 (drop, "DROP_ACCESS_APPS"),
                                 (route, "CONTROLLER_SERVICE_ROUTES")):
            with self.subTest(host=host):
                self.assertIn(table_name, self._refused(json.dumps({host: [READER]})))

    def test_missing_file(self):
        with self.assertRaises(pa.PeopleConfigError) as cm:
            pa.load_people(str(Path(tempfile.gettempdir()) / "no-such-1442.json"))
        self.assertIn("no people config", str(cm.exception))

    def test_malformed_cases_name_the_problem_without_any_address(self):
        cases = {
            "valid JSON": "{" + json.dumps(READER),
            "a JSON object": json.dumps([READER]),
            "newlevel.media": json.dumps({"prsnv.example.com": [READER]}),
            "entry #1": json.dumps({READER: [HELPER]}),
            "a list": json.dumps({SNV: READER}),
            "a list ": json.dumps({SNV: {}}),
            "a list  ": json.dumps({SNV: {"only": READER}}),
            " a list": json.dumps({SNV: {"only": [READER], "also": [HELPER]}}),
            "lets nobody in": json.dumps({SNV: {"only": []}}),
            "address #2": json.dumps({SNV: [READER, "reader.example.org"]}),
            "address #1": json.dumps({SNV: [7]}),
            "twice": json.dumps({SNV: [READER, READER.upper()]}),
            "default pair": json.dumps({SNV: [PAIR[0]]}),
            "listed twice": '{"%s": ["%s"], "%s": ["%s"]}' % (SNV, READER, SNV.upper(),
                                                              HELPER),
        }
        for expect, text in cases.items():
            with self.subTest(expect=expect):
                self.assertIn(expect.strip(), self._refused(text))


class TestCli(_NoNetwork):

    def _args(self, people_file, **kw):
        base = dict(host=None, tunnel=None, origin=None, origin_server_name=None,
                    venue_bypass=False, public=False, apply=False, sync_people=True,
                    _people_file=str(people_file), _is_worktree_fn=lambda: False)
        base.update(kw)
        return types.SimpleNamespace(**base)

    def _people(self, people):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        path = Path(d.name) / "access-people.json"
        path.write_text(json.dumps(people))
        return path

    def _run(self, args):
        with mock.patch("sys.stdout", new_callable=io.StringIO) as out, \
                mock.patch("sys.stderr", new_callable=io.StringIO) as err:
            rc = pa.cmd_publish_app(args)
        log = out.getvalue() + err.getvalue()
        self.assertNoAddress(log)
        return rc, log

    def test_dry_run_through_the_cli(self):
        fake = FakeAccess([_app(SNV, _allow("pol-snv", PAIR))])
        client = wa.AccessClient("acc", token="t", transport=fake)
        rc, log = self._run(self._args(self._people({SNV: [READER]}),
                                       _access_client=client))
        self.assertEqual(rc, 0, log)
        self.assertEqual(fake.writes, [])
        self.assertIn("+1 -0", log)

    def test_publish_arguments_are_refused_with_sync_people(self):
        for kw in ({"host": SNV}, {"tunnel": "t"}, {"origin": "https://x"},
                   {"venue_bypass": True}, {"public": True}):
            with self.subTest(kw=kw):
                rc, log = self._run(self._args(self._people({}), **kw))
                self.assertEqual(rc, 2)
                self.assertIn("--sync-people", log)

    def test_malformed_config_is_rc1_before_any_client(self):
        path = self._people({SNV: [READER, READER]})
        with mock.patch.object(pa.vb, "load_client",
                               side_effect=AssertionError("token read")):
            rc, log = self._run(self._args(path))
        self.assertEqual(rc, 1)
        self.assertIn("twice", log)

    def test_missing_config_is_rc1(self):
        args = self._args(Path(tempfile.gettempdir()) / "absent-1442.json")
        with mock.patch.object(pa.vb, "load_client",
                               side_effect=AssertionError("token read")):
            rc, log = self._run(args)
        self.assertEqual(rc, 1)
        self.assertIn("no people config", log)

    def test_apply_from_a_worktree_is_refused_before_any_client(self):
        def refuse(*_a):
            raise AssertionError("an API call after the worktree refusal")
        args = self._args(self._people({SNV: [READER]}), apply=True,
                          _is_worktree_fn=lambda: True,
                          _access_client=wa.AccessClient("acc", token="t",
                                                         transport=refuse))
        with mock.patch.object(pa.vb, "load_client",
                               side_effect=AssertionError("token read")):
            rc, log = self._run(args)
        self.assertEqual(rc, 1)
        self.assertIn("from a git worktree checkout", log)

    def test_real_client_is_refused_under_pytest(self):
        with mock.patch.object(pa.vb, "load_client",
                               side_effect=AssertionError("token read")), \
                mock.patch.dict(pa.os.environ, {"PYTEST_CURRENT_TEST": "t"}):
            rc, log = self._run(self._args(self._people({SNV: [READER]})))
        self.assertEqual(rc, 1)
        self.assertIn("pytest", log)

    def test_a_host_with_a_list_is_never_published_without_a_login(self):
        for entry, flag in (({"only": [READER]}, "public"), ([READER], "public"), ([], "public"),
                            ({"only": [READER]}, "venue_bypass")):
            path = self._people({SNV: entry})
            with mock.patch.object(pa.table, "VENUE_BYPASS_APPS", {SNV: "x"}):
                rc, log = self._run(self._args(path, sync_people=False, host=SNV, origin="http://127.0.0.1:1", **{flag: True},
                                               tunnel="00000000-0000-0000-0000-000000000000", _clients=(None, None, None)))
            self.assertEqual(rc, 2, (entry, flag, log))
            self.assertIn("people config", log)

    def test_publish_without_tunnel_or_origin_is_refused(self):
        args = types.SimpleNamespace(host="newapp.newlevel.media", tunnel=None,
                                     origin=None, apply=False)
        with mock.patch.object(pa, "_clients", side_effect=AssertionError("token")):
            rc, log = self._run(args)
        self.assertEqual(rc, 2)
        self.assertIn("--tunnel", log)

    def test_parser_takes_both_shapes(self):
        import argparse
        parser = argparse.ArgumentParser()
        pa.register_parser(parser.add_subparsers(dest="cmd"))
        a = parser.parse_args(["publish-app", "--sync-people", "--apply"])
        self.assertTrue(a.sync_people and a.apply)
        self.assertIsNone(a.host)
        b = parser.parse_args(["publish-app", SNV, "--tunnel", "u", "--origin", "o"])
        self.assertEqual((b.host, b.tunnel, b.origin, b.sync_people), (SNV, "u", "o", False))


if __name__ == "__main__":
    unittest.main()
