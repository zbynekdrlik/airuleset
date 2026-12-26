"""#369 — the WIRING layer: the call-site families the ticket names
explicitly (run-cards, idle ✅/❓, gk-request/bounce backstop) must
actually PASS `project=` through to `notify.send()` / `--channel-id`, not just
have the underlying mechanism exist. bounce/gk-request backstop wiring is
covered directly in tests/test_bounce_backstop.py and tests/test_gk_request.py
(their own `send_fn` fakes already capture kwargs); this file covers the
rest: `_notify_run_card` and `notify --autopilot-done`, plus the SHELL hook
wiring (`notify-discord-send.sh`).
"""

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import unittest.mock as m
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import notify                                              # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
AIRULESET = ROOT / "airuleset.py"
SEND_HOOK = ROOT / "hooks" / "notify-discord-send.sh"


class _HomeIsolated(unittest.TestCase):

    def setUp(self):
        self.home = Path(tempfile.mkdtemp(prefix="airuleset-pwiring-"))
        self.addCleanup(shutil.rmtree, self.home, True)
        (self.home / ".claude").mkdir(parents=True, exist_ok=True)
        # #687: per-test ✅ content-dedup store — TestSendHookProjectRouting's
        # send-hook tests send the IDENTICAL ✅ ("hotovo") which the cross-session
        # dedup would coalesce under a shared store. Dual-runner (setUp runs under
        # both pytest and `unittest discover`).
        self.cdedup = self.home / "content-dedup"

    @property
    def log(self):
        return self.home / ".claude" / "notify-delivery.log"

    def log_lines(self):
        if not self.log.exists():
            return []
        return [ln for ln in self.log.read_text().splitlines() if ln.strip()]


# --------------------------------------------------------------------------- #
# 1. _notify_run_card routes via the stream-qualified bare repo name
# --------------------------------------------------------------------------- #

class TestRunCardPassesProject(unittest.TestCase):

    def _args(self, **over):
        base = dict(run_card=True, autopilot_done=False, mention_prefix=False, content_dedup_claim=False,
                    repo_name=False, newest_card=False, backfill_digest=False,
                    provision_question_thread=False, provision_project_thread=False,
                    project_label=False, record_question=False,
                    edit_question=False, channel_id=False, owner=False,
                    mirror_owners=False, question_ping_off=False, body=None, run=None,
                    repo="zbynekdrlik/odoo-erp", issue=5, pr=None,
                    achieved="a", result=None, goal="g", version="v1",
                    merge_sha=None, url=None, review="ok", handoff=False,
                    dedup_key=None, dry_run=False)
        base.update(over)
        return m.Mock(**base)

    def test_send_receives_the_stream_qualified_project(self):
        import airuleset
        captured = {}

        def fake_send(body, **k):
            captured.update(k)
            return "sent"

        with m.patch.object(airuleset, "_gh_out",
                            side_effect=lambda *a, **k: "T" if "view" in a else "1"):
            with m.patch("notify.send", side_effect=fake_send):
                with m.patch("getpass.getuser", return_value="david2"):
                    airuleset.cmd_notify(self._args())
        self.assertEqual(captured.get("project"), "odoo-erp-david2")

    def test_record_card_message_uses_the_project_aware_channel(self):
        # The channel `record_card_message` stores must be the SAME one
        # send() actually posted to (#297/#298) -- resolved via the SAME
        # project label, or a later Discord reply/reaction on the card
        # would be looked up against the wrong channel.
        import airuleset
        seen_channel_calls = []

        def fake_channel(*a, **k):
            seen_channel_calls.append(k)
            return "777001"

        def fake_send(body, **k):
            return "sent", "555666777"

        recorded = {}

        def fake_record(message_id, channel, repo, issue, **k):
            recorded["channel"] = channel

        with m.patch.object(airuleset, "_gh_out",
                            side_effect=lambda *a, **k: "T" if "view" in a else "1"):
            with m.patch("notify.send", side_effect=fake_send):
                with m.patch("notify.notification_channel",
                             side_effect=fake_channel):
                    with m.patch("notify.record_card_message",
                                 side_effect=fake_record):
                        with m.patch("getpass.getuser", return_value="david2"):
                            airuleset.cmd_notify(self._args())
        self.assertEqual(recorded["channel"], "777001")
        self.assertTrue(seen_channel_calls, "notification_channel was never called")
        self.assertEqual(seen_channel_calls[-1].get("project"), "odoo-erp-david2")

    def test_personal_box_project_is_unqualified(self):
        import airuleset
        captured = {}

        def fake_send(body, **k):
            captured.update(k)
            return "sent"

        with m.patch.object(airuleset, "_gh_out",
                            side_effect=lambda *a, **k: "T" if "view" in a else "1"):
            with m.patch("notify.send", side_effect=fake_send):
                with m.patch("getpass.getuser", return_value="newlevel"):
                    airuleset.cmd_notify(self._args(repo="zbynekdrlik/airuleset"))
        self.assertEqual(captured.get("project"), "airuleset")


# --------------------------------------------------------------------------- #
# 2. hooks/notify-discord-send.sh: project label computed via python,
#    passed to --channel-id ONLY on the default (non-question) kind.
# --------------------------------------------------------------------------- #

def _path_with_fake_curl_capturing_channel(log_path, http_code="200"):
    """A fake curl that also records which channel URL it posted to, so a
    subprocess-level test can prove WHICH thread a message actually landed
    in — the SAME shape as the existing `_path_with_fake_curl` fixture in
    tests/test_notify_delivery_log.py, extended to capture the URL."""
    d = Path(tempfile.mkdtemp(prefix="airuleset-fakecurl2-"))
    fake = d / "curl"
    fake.write_text(
        "#!/usr/bin/env bash\n"
        "for a in \"$@\"; do\n"
        "  case \"$a\" in\n"
        "    https://discord.com/*) echo \"$a\" >> '%s' ;;\n"
        "  esac\n"
        "done\n"
        "printf '%%s\\n%%s' '{\"id\":\"999\"}' '%s'\n" % (log_path, http_code))
    fake.chmod(0o755)
    return str(d) + os.pathsep + os.environ.get("PATH", "")


class TestSendHookProjectRouting(_HomeIsolated):

    def _write_env(self, project_channel=None, q_channel=None, owner="zbynek"):
        # #369 review m7 (TRIGGERED): the project env KEY must be derived
        # via the SAME functions the hook itself calls
        # (`project_label_for`/`_owner_project_key`) rather than the
        # hardcoded literal "AIRULESET" — that literal is only correct
        # when the box's REAL unix user is newlevel/root (stream_qualified
        # leaves it unqualified); on a stream box (marek/david/...) running
        # this suite, `project_label_for(ROOT)` returns "airuleset-<user>"
        # and the hardcoded key would never match, silently falling
        # through to the shared channel and looking like project routing
        # was broken.
        d = self.home / ".claude" / "channels" / "discord"
        d.mkdir(parents=True, exist_ok=True)
        lines = ["DISCORD_BOT_TOKEN=xxtokenxx",
                "DISCORD_NOTIFICATION_CHANNEL_ID=100"]
        label = notify.project_label_for(str(ROOT))
        if project_channel:
            lines.append("%s=%s" % (notify._owner_project_key(owner, label),
                                    project_channel))
        if q_channel:
            lines.append("DISCORD_NOTIFICATION_CHANNEL_%s_Q=%s"
                         % (owner.upper(), q_channel))
        (d / ".env").write_text("\n".join(lines) + "\n")

    def _run(self, emoji, cwd, curl_path):
        env = {**os.environ, "HOME": str(self.home), "ND_EMOJI": emoji,
              "ND_TEXT": "hotovo", "ND_CWD": cwd,
              # #1137: a zbynek ✅ is suppressed; routing runs on david
              "AIRULESET_NOTIFY_OWNER": "david", "PATH": curl_path,
              "AIRULESET_CONTENT_DEDUP_DIR": str(self.cdedup)}
        env.pop("DISCORD_NOTIFY_DRYRUN", None)
        return subprocess.run(["bash", str(SEND_HOOK)], input="",
                              capture_output=True, text=True, env=env)

    def test_default_kind_routes_to_the_configured_project_thread(self):
        self._write_env(project_channel="333", owner="david")
        urls_log = self.home / "urls.log"
        curl_path = _path_with_fake_curl_capturing_channel(str(urls_log))
        self.addCleanup(shutil.rmtree, curl_path.split(os.pathsep)[0], True)
        r = self._run("✅", str(ROOT), curl_path)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        urls = urls_log.read_text() if urls_log.exists() else ""
        self.assertIn("/channels/333/messages", urls, urls)

    def test_questions_kind_never_reads_the_project_channel(self):
        # A ❓ ping must land in the QUESTIONS thread even though a project
        # thread is ALSO configured -- #369's own design decision. #710: uses
        # owner `david`, whose question delivery stays ON (zbynek/marek are now
        # owner-scoped OFF -- a zbynek/marek ❓ POSTs nothing; that suppression
        # is locked in tests/test_question_ping_off_710.py).
        self._write_env(project_channel="333", q_channel="222", owner="david")
        urls_log = self.home / "urls.log"
        curl_path = _path_with_fake_curl_capturing_channel(str(urls_log))
        self.addCleanup(shutil.rmtree, curl_path.split(os.pathsep)[0], True)
        env = {**os.environ, "HOME": str(self.home), "ND_EMOJI": "❓",
              "ND_TEXT": "otazka", "ND_CWD": str(ROOT), "ND_CONFIRM": "1",
              "AIRULESET_NOTIFY_OWNER": "david", "PATH": curl_path}
        env.pop("DISCORD_NOTIFY_DRYRUN", None)
        r = subprocess.run(["bash", str(SEND_HOOK)], input="",
                           capture_output=True, text=True, env=env)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        urls = urls_log.read_text() if urls_log.exists() else ""
        self.assertIn("/channels/222/messages", urls, urls)
        self.assertNotIn("/channels/333/messages", urls, urls)

    def test_project_label_falls_back_to_shared_when_unconfigured(self):
        self._write_env()   # no project thread configured
        urls_log = self.home / "urls.log"
        curl_path = _path_with_fake_curl_capturing_channel(str(urls_log))
        self.addCleanup(shutil.rmtree, curl_path.split(os.pathsep)[0], True)
        r = self._run("✅", str(ROOT), curl_path)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        urls = urls_log.read_text() if urls_log.exists() else ""
        self.assertIn("/channels/100/messages", urls, urls)   # shared fallback


# --------------------------------------------------------------------------- #
# 3. notify --autopilot-done (#369 review M1) also passes project=
# --------------------------------------------------------------------------- #

class TestAutopilotDonePassesProject(unittest.TestCase):

    def _args(self, **over):
        base = dict(run_card=False, autopilot_done=True, mention_prefix=False, content_dedup_claim=False,
                    repo_name=False, newest_card=False, backfill_digest=False,
                    provision_question_thread=False, provision_project_thread=False,
                    project_label=False, record_question=False,
                    edit_question=False, channel_id=False, owner=False,
                    mirror_owners=False, question_ping_off=False, body=None, run=None,
                    repo="zbynekdrlik/odoo-erp", pr=None, tickets_json="[]",
                    version="v1", merge_sha=None, review="ok",
                    done=None, remaining=None, dedup_key=None, dry_run=False)
        base.update(over)
        return m.Mock(**base)

    def test_send_receives_the_stream_qualified_project(self):
        import airuleset
        captured = {}

        def fake_send(body, **k):
            captured.update(k)
            return "sent"

        with m.patch("notify.send", side_effect=fake_send):
            with m.patch("getpass.getuser", return_value="david2"):
                airuleset.cmd_notify(self._args())
        self.assertEqual(captured.get("project"), "odoo-erp-david2")

    def test_no_repo_means_no_project_guessed(self):
        import airuleset
        captured = {}

        def fake_send(body, **k):
            captured.update(k)
            return "sent"

        with m.patch("notify.send", side_effect=fake_send):
            airuleset.cmd_notify(self._args(repo=None))
        self.assertIsNone(captured.get("project"))


if __name__ == "__main__":
    unittest.main()
