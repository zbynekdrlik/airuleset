"""#1646 -- two kinds of page ring on the owner's phone, everything else is for the footer.

Owner, 31.12.2026: Claude sends far too much into Discord, it should stop as far as
possible. In the seven days before, 1090 machine messages reached the server; 420 of them
were pages (`page:<any name>`) of one project.

A page rings by a name on a list, from the account that knows: a customer's production is
down, and picture or sound is lost at an event (dcontroller, which holds the plan of the
events). An alarm about our own machines goes to the footer `U` and leaves it when it is over.
"""
import datetime
import io
import json
import os
import sys
import tempfile
import time
import unittest
import unittest.mock as m
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import cli_fleet                                          # noqa: E402
import notify                                             # noqa: E402
from notify import relay                                  # noqa: E402
from watchdog import conformance_heartbeat, healthz_probe, questions   # noqa: E402


class _Home(unittest.TestCase):
    """A home with the bot's settings; what would be posted is in `posts`."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home, self.posts = Path(tmp.name), []
        d = self.home / ".claude" / "channels" / "discord"
        d.mkdir(parents=True)
        (d / ("." + "env")).write_text("DISCORD_NOTIFICATION_CHANNEL_ID=123\n%s=x\n" % "DISCORD_BOT_TOKEN")
        for p in (m.patch.dict(os.environ, {"HOME": str(self.home)}),
                  m.patch.object(notify, "_claude_dir", lambda: str(self.home / ".claude")),
                  m.patch.object(notify, "_post_discord", lambda *a: self.posts.append(a) or True)):
            p.start()
            self.addCleanup(p.stop)


class ThePost(unittest.TestCase):
    """What Discord gets. Both headers were learned from pages that did not arrive."""

    def test_the_request(self):
        sent = []
        with m.patch.object(notify.urllib.request, "urlopen", lambda req, timeout: (sent.append(req), io.BytesIO(b""))[1]):
            self.assertTrue(notify._post_discord("tok", "123", "text s https://example.com"))
        (req,) = sent
        self.assertEqual(req.full_url, "https://discord.com/api/v10/channels/123/messages")
        self.assertIn("DiscordBot", req.get_header("User-agent"))       # Cloudflare refuses Python's own name
        self.assertEqual(json.loads(req.data), {"content": "text s https://example.com", "flags": 4})     # 4: no preview

    def test_a_refusal_is_no_delivery(self):
        def refused(req, timeout):
            raise OSError("403")
        with m.patch.object(notify.urllib.request, "urlopen", refused):
            self.assertFalse(notify._post_discord("tok", "123", "x"))

    def test_the_relay_looks_for_project_accounts_where_they_are_marked(self):
        import cli_account_hardening
        self.assertEqual(notify.PROJECT_ACCOUNT_MARKER_DIR, cli_account_hardening.MARKER_DIR)


class TwoPages(_Home):

    def page(self, key, account="newlevel"):
        with m.patch.object(notify, "_current_user", lambda: account):
            return notify.send("výpadok", dedup_key=key)

    def test_the_two_pages_ring_from_the_account_that_knows(self):
        for account, key in (("gatekeeper", "page:prod-slovnormal"), ("gatekeeper", "page:prod-erp.example.sk:77"),
                             ("dcontroller", "page:lost-snv:5"), ("mcontrol", "page:lost-snv-2:5"),
                             ("newlevel", "page:prod-forestshop:5"),
                             # as the relay of `newlevel` sees them, the account before the name
                             ("newlevel", "page:dcontroller.lost-pp:5"), ("newlevel", "page:mcontrol.lost-pp:5")):
            with self.subTest(account=account, key=key):
                self.assertEqual(self.page(key, account), "sent")
        self.assertEqual(len(self.posts), 7)

    def test_a_name_the_relay_shortened_rings_too(self):
        key = relay.own_key("dcontroller", "page:lost-%s:5" % ("v" * 58))
        self.assertEqual(self.page(key), "sent")

    def test_no_other_account_makes_one_ring_by_its_name(self):
        for account in ("newlevel", "mediabox", "david3", "odoo-erp"):
            for key in ("page:prod-my-tests:1" if account != "newlevel" else "page:prod-:1", "page:lost-anything:1", "page:mediabox.lost-snv:1",
                        "page:odoo-erp.prod-miva:1", "page:dante-clock-pp:1", "page:capture-loss-cam5:1"):
                with self.subTest(account=account, key=key):
                    self.assertEqual(self.page(key, account), "suppressed")
        self.assertEqual(self.posts, [])

    def test_nor_do_these_two_ring_with_another(self):
        for account, key in (("dcontroller", "page:clocks-snv:1"), ("dcontroller", "page:prod-miva:1"),
                             ("gatekeeper", "page:lost-snv:1"), ("gatekeeper", "page:production:1"),
                             ("newlevel", "page:dcontroller.clocks-snv:1")):
            with self.subTest(account=account, key=key):
                self.assertEqual(self.page(key, account), "suppressed")

    def test_the_caller_hears_that_the_name_is_not_taken(self):
        args = m.Mock(dedup_key="page:dante-clock-pp:1", dry_run=False)
        with m.patch.object(sys, "stderr", io.StringIO()) as err:
            self.assertEqual(relay.page_exit(args, "suppressed"), 1)
        self.assertIn("prod-<instance>", err.getvalue())
        self.assertIn("--owner-notice", err.getvalue())


class OurOwnAlarmsGoToTheFooter(_Home):

    def setUp(self):
        super().setUp()
        self.map = self.home / ".claude" / "discord-questions.json"

    def notes(self):
        got = json.loads(self.map.read_text()) if self.map.exists() else {}
        return {k.rsplit(":", 1)[-1]: v["question"] for k, v in got.items()}

    def sweep(self, state, at, verdict, dry_run=False):
        probe = {"name": "dev1", "ssh": "192.0.2.1:22", "down_samples": 1, "owner": "zbynek"}

        def banner(*_):
            if verdict == "down":
                raise ConnectionRefusedError
            return b"SSH-2.0"
        return healthz_probe.healthz_probe_job(at, state, [probe], fetch=None, send_fn=notify.send,
                                               ssh_probe=banner, dry_run=dry_run)

    def test_a_dead_machine_is_in_the_footer_until_it_is_back(self):
        state, now = {}, time.time()
        self.sweep(state, now, "down")
        self.assertIn("dev1", self.notes().get("healthz-dev1", ""))
        self.sweep(state, now + 300, "up")
        self.assertEqual(self.notes(), {})
        self.assertEqual(self.posts, [])

    def test_a_lost_notice_is_written_again_while_it_lasts(self):
        state, now = {}, time.time()
        self.sweep(state, now, "down")
        self.map.unlink()                                  # evicted, or a write that failed
        self.sweep(state, now + 300, "down")
        self.assertIn("dev1", self.notes().get("healthz-dev1", ""))

    def test_a_good_look_clears_a_notice_the_state_forgot(self):
        self.sweep({}, time.time(), "down")
        self.sweep({}, time.time() + 300, "up")            # killed between the two writes
        self.assertEqual(self.notes(), {})

    def test_a_probe_that_is_gone_takes_its_notice_along(self):
        state, now = {}, time.time()
        self.sweep(state, now, "down")
        healthz_probe.healthz_probe_job(now + 300, state, [{"name": "x", "ssh": "192.0.2.2:22"}], fetch=None,
                                        send_fn=notify.send, ssh_probe=lambda *_: b"SSH-2.0")
        self.assertEqual(self.notes(), {})
        self.assertNotIn("dev1", state["healthz_probes"])

    def test_what_the_owner_types_does_not_end_an_alarm(self):
        """A notice has no conversation of its own; the newest prompt of the folder is no answer to it."""
        self.sweep({}, time.time() - 600, "down")
        with m.patch("cli_switch.typed_at", lambda *a, **k: time.time() + 60):
            logs = questions.prune_answered_questions(time.time(), str(self.home / ".claude" / "projects"))
        self.assertIn("healthz-dev1", self.notes(), logs)

    def test_a_dry_run_leaves_the_footer_alone(self):
        self.sweep({}, time.time(), "down", dry_run=True)
        self.assertEqual(self.notes(), {})

    def test_a_dead_box_of_the_fleet_too(self):
        now, hosts = time.time(), [{"name": "dev1"}, {"name": "gk"}]

        def rows(fresh):
            def row(at, dev1):
                stamp = datetime.datetime.fromtimestamp(at, datetime.timezone.utc).isoformat()
                return {"ts": stamp, "per_host": {"dev1": dev1, "gk": {"total_usd": 1.0}}}
            return [row(now - 5 * 86400, {"total_usd": 1.0}), row(now, fresh)]

        def run(state, at, fresh):
            return conformance_heartbeat.run_conformance_heartbeat_check(
                at, state, send_fn=notify.send, fleet_rows_fn=lambda: rows(fresh),
                hosts_fn=lambda: hosts, persist=lambda: None,
                interval=0, lookback=10 * 86400, collection_stale=10 * 86400, stale=86400,
                feed_mtimes_fn=lambda: (None, None))
        state = {}
        logs = run(state, now, {"error": "x"})
        self.assertIn("dev1", self.notes().get("conformance-hb-dev1", ""), logs)
        self.map.unlink()
        run(state, now + 60, {"error": "x"})
        self.assertIn("conformance-hb-dev1", self.notes())
        hosts[:] = [{"name": "gk"}, {"name": "other"}]                   # taken out of the fleet while dead
        run(state, now + 120, {"error": "x"})
        self.assertEqual((self.notes(), self.posts), ({}, []))
        hosts[:] = [{"name": "dev1"}, {"name": "gk"}]
        run(state, now + 180, {"error": "x"})
        run(state, now + 240, {"total_usd": 1.0})
        self.assertEqual((self.notes(), self.posts), ({}, []))


class TheOutsideLookRunsOnTheController(unittest.TestCase):

    def test_only_there(self):
        names = [p["name"] for p in cli_fleet.box_health_probes("airuleset", hostname="airuleset")]
        self.assertEqual(names, ["presenter-snv", "presenter-pp", "dev1", "companion-snv", "companion-pp",
                                 "rig-alarm-watch-dev1"])
        for user, host in (("newlevel", "dev2"), ("newlevel", "dev1"), ("claudy", "airuleset"),
                           ("airuleset", "elsewhere"), ("", "airuleset")):
            self.assertEqual(cli_fleet.box_health_probes(user, hostname=host), [], (user, host))

    def test_by_addresses_the_controller_reaches(self):
        for p in cli_fleet.CONTROLLER_HEALTH_PROBES:
            for key in ("url", "ssh", "file"):
                self.assertNotIn(".lan", p.get(key, ""))
        self.assertEqual(cli_fleet.validate_health_probes(cli_fleet.CONTROLLER_HEALTH_PROBES), [])


class TheTextsSayIt(unittest.TestCase):

    def test_projects_read_where_a_result_belongs(self):
        text = (ROOT / "modules/core/milestone-notifications.md").read_text()
        self.assertIn("--owner-notice", text)


if __name__ == "__main__":
    unittest.main()
