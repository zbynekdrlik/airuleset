"""#1414 — job 47 also watches presenter's local HTTPS (`/healthz.https`).

presenter#1011: tablets at church depend on the SNV certificate once the router
entry exists, so a failed or expired certificate must reach the owner. A probe
declared `"https": true` reads `https.ok` / `https.problem` from the SAME
/healthz body (no second GET): two consecutive `ok:false` samples alert once,
a new problem re-alerts, recovery sends one line, a MISSING `https` object counts
as a problem, an unmeasurable read never alerts. A probe without the flag never
looks at `https` (PP and PRBA have no local HTTPS).
"""
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import cli_fleet                         # noqa: E402
import watchdog.healthz_probe as hp      # noqa: E402
from test_healthz_probe import NOW, FIVE_MIN, Recorder, fetch_returning  # noqa: E402

SNV = {"name": "presenter-snv", "url": "http://10.77.9.205/healthz",
       "path": ".ai", "owner": "zbynek", "https": True}
PP = {"name": "presenter-pp", "url": "http://100.101.72.101/healthz",
      "path": ".ai", "owner": "zbynek"}


def body(https="ok", problem=None, ai=True):
    doc = {"ai": {"connected": ai, "error": None}, "status": "ok"}
    if https == "ok":
        doc["https"] = {"ok": True, "problem": None, "state": "serving"}
    elif https == "bad":
        doc["https"] = {"ok": False, "problem": problem, "state": "failed"}
    elif https == "nonbool":
        doc["https"] = {"ok": "yes"}
    return json.dumps(doc)


def run(state, probes, text, send, now=NOW, owner_send=None):
    # owner 1.12.2026: an HTTPS problem is presenter's to fix, never the owner's
    # Discord; the https check delivers through its own channel (`https_send`)
    return hp.healthz_probe_job(now, state, probes, fetch=fetch_returning(200, text),
                                send_fn=owner_send or send, https_send=send)


def https_calls(send):
    return [c for c in send.calls if "HTTPS" in c["body"]]


class TestHttpsWatch(unittest.TestCase):

    def test_two_bad_samples_alert_once_with_the_problem(self):
        state, send = {}, Recorder()
        run(state, [SNV], body("bad", "certificate expired"), send)
        self.assertEqual(https_calls(send), [])
        logs = run(state, [SNV], body("bad", "certificate expired"), send, NOW + FIVE_MIN)
        calls = https_calls(send)
        self.assertEqual(len(calls), 1)
        self.assertIn("certificate expired", calls[0]["body"])
        self.assertEqual(calls[0]["owner"], "zbynek")
        self.assertTrue(any("https" in ln and "alerted" in ln for ln in logs), logs)
        run(state, [SNV], body("bad", "certificate expired"), send, NOW + 2 * FIVE_MIN)
        self.assertEqual(len(https_calls(send)), 1)

    def test_new_problem_realerts_and_recovery_sends_one_line(self):
        state, send = {}, Recorder()
        run(state, [SNV], body("bad", "a"), send)
        run(state, [SNV], body("bad", "a"), send, NOW + FIVE_MIN)
        run(state, [SNV], body("bad", "b"), send, NOW + 2 * FIVE_MIN)
        self.assertEqual(len(https_calls(send)), 2)
        run(state, [SNV], body("ok"), send, NOW + 3 * FIVE_MIN)
        calls = https_calls(send)
        self.assertEqual(len(calls), 3)
        self.assertEqual(calls[-1]["body"], hp.compose_https_recovery("presenter-snv"))

    def test_missing_https_object_is_a_problem_when_declared(self):
        state, send = {}, Recorder()
        run(state, [SNV], body(https=None), send)
        run(state, [SNV], body(https=None), send, NOW + FIVE_MIN)
        calls = https_calls(send)
        self.assertEqual(len(calls), 1)
        self.assertIn("missing", calls[0]["body"])

    def test_undeclared_probe_never_reads_https(self):
        state, send = {}, Recorder()
        for i in range(3):
            logs = run(state, [PP], body(https=None), send, NOW + i * FIVE_MIN)
        self.assertEqual(https_calls(send), [])
        self.assertFalse(any("https" in ln for ln in logs), logs)
        self.assertNotIn("presenter-pp:https", state.get("healthz_probes", {}))

    def test_nonbool_ok_is_unmeasurable_never_alerts(self):
        state, send = {}, Recorder()
        for i in range(3):
            logs = run(state, [SNV], body("nonbool"), send, NOW + i * FIVE_MIN)
        self.assertEqual(https_calls(send), [])
        self.assertTrue(any("https" in ln and "unmeasurable" in ln for ln in logs), logs)

    def test_one_get_serves_both_checks(self):
        seen = []

        def fetch(url, timeout=None):
            seen.append(url)
            return 200, body("ok")
        hp.healthz_probe_job(NOW, {}, [SNV], fetch=fetch, send_fn=Recorder())
        self.assertEqual(seen, [SNV["url"]])

    def test_ai_alerting_is_unchanged_on_an_https_probe(self):
        state, send = {}, Recorder()
        run(state, [SNV], body("ok", ai=False), send)
        run(state, [SNV], body("ok", ai=False), send, NOW + FIVE_MIN)
        ai = [c for c in send.calls if "AI" in c["body"]]
        self.assertEqual(len(ai), 1)
        self.assertEqual(https_calls(send), [])


class TestReviewEdges(unittest.TestCase):

    def test_json_null_body_is_a_body_not_a_fetch_failure(self):
        state, send = {}, Recorder()
        logs = run(state, [SNV], "null", send)
        self.assertIn("missing/!bool .ai.connected", logs[0])
        self.assertIn("arming", logs[1])            # https object missing = down

    def test_a_non_bool_https_flag_is_journaled_loudly(self):
        logs = hp.healthz_probe_job(NOW, {}, [dict(PP, https="true")],
                                    fetch=fetch_returning(200, body("ok")), send_fn=Recorder())
        self.assertTrue(any("https flag" in ln and "not a bool" in ln for ln in logs), logs)


class TestNeverTheOwner(unittest.TestCase):
    """Owner 1.12.2026: "kam mi akoze niekto posle spravu a co ja s nou? chces mi
    pridavat robotu?!" The https alert goes to presenter (a ticket in its repo),
    never through the owner-routed Discord send."""

    def test_https_alert_never_uses_the_owner_send(self):
        state, owner, presenter = {}, Recorder(), Recorder()
        for i in range(2):
            run(state, [SNV], body("bad", "expired"), presenter, NOW + i * FIVE_MIN, owner_send=owner)
        self.assertEqual(https_calls(owner), [])
        self.assertEqual(len(https_calls(presenter)), 1)

    def _gh(self, open_issues):
        calls = []

        def run(argv, **kw):
            calls.append(argv)
            out = json.dumps(open_issues) if "list" in argv else ""

            class R:
                returncode, stdout, stderr = 0, out, ""
            return R()
        return calls, run

    def test_ticket_created_when_none_open(self):
        calls, fake = self._gh([])
        self.assertEqual(hp.https_ticket_send("🛑 x HTTPS", dedup_key="healthz:presenter-snv:https:down:1",
                                              run=fake), "sent")
        create = [c for c in calls if "issue" in c and "create" in c]
        self.assertEqual(len(create), 1)
        self.assertIn("zbynekdrlik/presenter", create[0])

    def test_comment_when_one_is_open_and_close_on_recovery(self):
        calls, fake = self._gh([{"number": 7}])
        hp.https_ticket_send("🛑 y HTTPS", dedup_key="healthz:presenter-snv:https:down:2", run=fake)
        self.assertTrue(any("comment" in c and "7" in c for c in calls), calls)
        calls2, fake2 = self._gh([{"number": 7}])
        hp.https_ticket_send("✅ HTTPS back", dedup_key="healthz:presenter-snv:https:recovery:3", run=fake2)
        self.assertTrue(any("close" in c and "7" in c for c in calls2), calls2)

    def test_default_delivery_refuses_under_pytest(self):
        self.assertEqual(hp.https_ticket_send("x", dedup_key="healthz:a:https:down:1"), "error")


class TestDeclaration(unittest.TestCase):

    def test_https_flag_must_be_bool(self):
        self.assertEqual(cli_fleet.validate_health_probes([SNV]), [])
        bad = dict(SNV, https="yes")
        self.assertTrue(cli_fleet.validate_health_probes([bad]))

    def test_only_snv_is_https_on(self):
        dev2 = next(r for r in cli_fleet.REMOTE_HOSTS if r.get("health_probes"))
        flags = {p["name"]: p.get("https") is True for p in dev2["health_probes"]}
        self.assertEqual(flags, {"presenter-snv": True, "presenter-pp": False})

    def test_composers_are_one_slovak_line(self):
        a = hp.compose_https_alert("presenter-snv", "line1\nline2", "2026-11-30 21:00")
        self.assertNotIn("\n", a)
        self.assertIn("HTTPS", a)
        self.assertIn("HTTPS", hp.compose_https_recovery("presenter-snv"))


if __name__ == "__main__":
    unittest.main()
