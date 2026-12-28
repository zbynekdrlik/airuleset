"""#1299 — every drop lane gets a second Access app on `<drop-host>/s/` with the
host's human include PLUS a `non_identity` policy for ONE fleet service token.

The token id is a constant (`cli_drop_golive.FLEET_FETCH_SERVICE_TOKEN_ID`); unset
means PENDING (no API call for the /s/ app, a loud line, the lane stays live).
Create-or-update, never delete. All Cloudflare traffic goes through a FAKE,
stateful transport — zero network (asserted).
"""
import io
import unittest
from contextlib import redirect_stdout
from unittest import mock

import cli_drop_gateway as dg
import cli_drop_golive as gl
import cli_webterm_access as acc

HOST = "drop-dev1-fohmixer.newlevel.media"
SPEC = {"hostname": HOST, "name": "drop — dev1-fohmixer",
        "allowed_emails": ["drlik.zbynek@gmail.com", "x@example.org"],
        "session_duration": "720h"}
TOKEN_ID = "0b0a3c1e-1111-4222-8333-944455556666"


class StatefulAccess:
    """GET /apps lists the apps so far; POST adds one; PUT replaces; DELETE is
    recorded (and must never happen)."""

    def __init__(self, apps=None):
        self.apps = list(apps or [])
        self.calls = []

    def __call__(self, method, path, body):
        base = path.split("?", 1)[0]
        self.calls.append((method, base))
        if method == "GET" and base.endswith("/apps"):
            return 200, {"success": True, "result": list(self.apps)}
        if method == "POST" and base.endswith("/apps"):
            app = dict(body, id="app-%d" % (len(self.apps) + 1))
            self.apps.append(app)
            return 201, {"success": True, "result": app}
        if method == "PUT" and "/apps/" in base:
            app_id = base.rsplit("/", 1)[-1]
            self.apps = [dict(body, id=app_id) if a["id"] == app_id else a
                         for a in self.apps]
            return 200, {"success": True, "result": dict(body, id=app_id)}
        return 404, {"success": False, "errors": [{"message": "unexpected"}]}


def _lane(access=True):
    return dg.DropLane(
        host=HOST, port=8873, tunnel_uuid="u", tunnel_config=None,
        tunnel_service=None, tunnel_system_unit=False, access=access,
        gateway_account=None, topology="controller", origin_host="127.0.0.1",
        filedrop_port=8790)


def _client(transport):
    return acc.AccessClient("acct", token="tok", transport=transport)


def _no_network():
    """Any real HTTP attempt fails the test."""
    return mock.patch("urllib.request.urlopen",
                      side_effect=AssertionError("live network call"))


class TestPayload(unittest.TestCase):
    def test_path_app_with_human_and_service_token_policies(self):
        p = gl.share_fetch_app_payload(HOST, SPEC, TOKEN_ID)
        self.assertEqual(p["domain"], HOST + "/s/")
        self.assertEqual(p["type"], "self_hosted")
        self.assertEqual(p["session_duration"], "720h")
        human, svc = p["policies"]
        # the human include is byte-identical to the host app's own policy
        self.assertEqual(human, acc.build_policy_payload(SPEC, precedence=1))
        self.assertEqual(svc["decision"], "non_identity")
        self.assertEqual(svc["include"], [{"service_token": {"token_id": TOKEN_ID}}])
        self.assertEqual(svc["precedence"], 2)

    def test_refuses_bad_host_empty_include_and_bad_token_id(self):
        with self.assertRaises(ValueError):
            gl.share_fetch_app_payload(HOST + "/x", SPEC, TOKEN_ID)
        with self.assertRaises(ValueError):
            gl.share_fetch_app_payload(HOST, dict(SPEC, allowed_emails=[]), TOKEN_ID)
        for bad in ("", "abc", "../x", TOKEN_ID + " "):
            with self.assertRaises(ValueError):
                gl.share_fetch_app_payload(HOST, SPEC, bad)

    def test_token_id_is_the_live_fleet_fetch_token(self):
        # created 5.12.2026 (Cloudflare "fleet-fetch · claude", 1 year); a uuid, never a secret
        self.assertEqual(gl.FLEET_FETCH_SERVICE_TOKEN_ID, "56d31584-1303-4829-bfb8-3d99a45b4eb1")


class TestReconcile(unittest.TestCase):
    def reconcile(self, transport, dry_run=False, token_id=TOKEN_ID, lane=None):
        with _no_network(), \
                mock.patch.object(gl, "FLEET_FETCH_SERVICE_TOKEN_ID", token_id):
            return gl.reconcile_access_for_lane(
                lane or _lane(), dry_run=dry_run,
                access_client=_client(transport), access_specs={HOST: SPEC})

    def test_a_guest_opens_the_shared_files_and_nothing_else_of_the_lane(self):
        """The person who posts the clips (#1617): an address of the private file, in no output."""
        t = StatefulAccess()
        with mock.patch.object(acc, "private_people", lambda lane: ["guest@example.org"] if lane == HOST else []):
            ok, _a, msg = self.reconcile(t)
        self.assertTrue(ok, msg)
        doms = {a["domain"]: a["policies"][0]["include"] for a in t.apps}
        mails = lambda include: [i["email"]["email"] for i in include if "email" in i]  # noqa: E731
        self.assertEqual(mails(doms[HOST + "/s/"]), [*SPEC["allowed_emails"], "guest@example.org"])
        self.assertEqual(mails(doms[HOST]), SPEC["allowed_emails"])
        self.assertNotIn("guest", msg)

    def test_creates_host_healthz_and_share_apps(self):
        t = StatefulAccess()
        ok, _a, msg = self.reconcile(t)
        self.assertTrue(ok, msg)
        doms = {a["domain"]: a for a in t.apps}
        self.assertEqual(set(doms), {HOST, HOST + "/healthz", HOST + "/s/"})
        decisions = [p["decision"] for p in doms[HOST + "/s/"]["policies"]]
        self.assertEqual(decisions, ["allow", "non_identity"])
        self.assertIn("share-fetch", msg)

    def test_second_run_updates_never_duplicates_never_deletes(self):
        t = StatefulAccess()
        self.reconcile(t)
        n = len(t.apps)
        t.calls.clear()
        ok, _a, msg = self.reconcile(t)
        self.assertTrue(ok, msg)
        self.assertEqual(len(t.apps), n)
        methods = [m for m, _p in t.calls]
        self.assertNotIn("POST", methods)
        self.assertNotIn("DELETE", methods)

    def test_dry_run_only_reads_and_prints_the_plan(self):
        t = StatefulAccess()
        ok, _a, msg = self.reconcile(t, dry_run=True)
        self.assertTrue(ok, msg)
        self.assertEqual({m for m, _p in t.calls}, {"GET"})
        self.assertIn("would create %s/s/" % HOST, msg)

    def test_unset_token_is_pending_no_share_call_lane_still_ok(self):
        t = StatefulAccess()
        ok, _a, msg = self.reconcile(t, token_id=None)
        self.assertTrue(ok, msg)
        self.assertNotIn(HOST + "/s/", {a["domain"] for a in t.apps})
        self.assertIn("PENDING", msg)

    def test_share_app_failure_is_loud_but_never_unlives_the_lane(self):
        t = StatefulAccess()
        real = t.__call__

        def flaky(method, path, body):
            if method == "POST" and body and body.get("domain", "").endswith("/s/"):
                return 500, {"success": False, "errors": [{"message": "boom"}]}
            return real(method, path, body)
        err = io.StringIO()
        with mock.patch("sys.stderr", err):
            ok, _a, msg = self.reconcile(flaky)
        self.assertTrue(ok, msg)
        self.assertIn("share-fetch", err.getvalue())
        self.assertIn("FAILED", msg)

    def test_token_only_lane_gets_no_share_app(self):
        t = StatefulAccess()
        ok, action, _m = self.reconcile(t, lane=_lane(access=False))
        self.assertTrue(ok)
        self.assertEqual(action, "none")
        self.assertEqual(t.calls, [])


class TestDropLanesSummary(unittest.TestCase):
    def test_pending_summary_line_once_per_run(self):
        t = StatefulAccess()
        dns = mock.Mock()
        dns.get_zone_id.return_value = ("zone", (200, {"success": True}))
        dns.find_record.return_value = (None, (200, {"success": True}))
        out = io.StringIO()
        lanes = {("dev1", "fohmixer"): _lane()}
        with _no_network(), redirect_stdout(out), \
                mock.patch.object(gl, "FLEET_FETCH_SERVICE_TOKEN_ID", None):
            gl.reconcile_drop_lanes(
                dry_run=True, drop_lanes=lanes, access_specs={HOST: SPEC},
                dns_client=dns, access_client=_client(t), out=out,
                is_worktree_fn=lambda: False)
        self.assertEqual(out.getvalue().count("FLEET_FETCH_SERVICE_TOKEN_ID"), 1)


if __name__ == "__main__":
    unittest.main()
