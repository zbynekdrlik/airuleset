"""#1646 -- Discord gets only what stands on a list.

Owner, 31.12.2026: Claude sends far too much into Discord, it should stop as far as
possible. In the seven days before, 1090 machine messages reached the server; 420 of them
were pages (`page:<any name>`) of one project, and what a sender of unknown owner sent went
to the shared thread, because the policy listed who is restricted instead of who may.

Now nobody gets messages (`notify.DISCORD_READERS` is empty; the last one, David, could not
see the channel since September), and two kinds of page ring: a customer's production is
down, and picture or sound is lost at an event (dcontroller, which holds the plan of the
events). An alarm about our own machines goes to the footer `U` instead, and leaves it when
it is over.
"""
import datetime
import io
import json
import os
import sys
import time
import unittest
import unittest.mock as m
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import cli_fleet                                          # noqa: E402
import cli_owner_notice                                   # noqa: E402
import notify                                             # noqa: E402
from notify import relay                                  # noqa: E402
from test_owner_policy_1137 import _Home                  # noqa: E402
from watchdog import conformance_heartbeat, goal, healthz_probe   # noqa: E402


class _Production(_Home):
    """As it runs on the machines: without the readers the suite has for its delivery tests."""

    def setUp(self):
        super().setUp()
        os.environ.pop("AIRULESET_TEST_DISCORD_READERS", None)


class WhoGetsDiscord(_Production):

    def test_no_sender_reaches_anybody(self):
        for owner in ("david", "david3", "zbynek", "", "proj", "artrial", "marek", "dstack", "newlevel"):
            for key in (None, "done:1", "%s#5" % owner, "healthz:x:down:1"):
                with self.subTest(owner=owner, key=key):
                    self.assertEqual(notify.send("hotovo", owner=owner, dedup_key=key), "suppressed")
        self.assertEqual(self.posts, [])

    def test_the_shell_path_asks_the_same_question(self):
        for owner in ("david", "david5", "zbynek", "marek", "proj", "miva1", ""):
            self.assertTrue(notify.question_ping_off(owner), owner)

    def test_a_question_nobody_gets_is_one_of_the_footer(self):
        self.assertEqual(notify.send("❓", owner="david3", kind="questions", dedup_key="waiting:%5:1"), "suppressed")
        self.assertEqual(self.posts, [])


class TwoPages(_Production):

    def page(self, key, owner="zbynek"):
        return notify.send("výpadok", owner=owner, dedup_key=key)

    def test_the_two_pages_ring(self):
        for key in ("page:prod-slovnormal", "page:prod-miva:77", "page:lost-snv:5",
                    "page:dcontroller.lost-pp:5", "page:mcontrol.lost-pp:5"):
            with self.subTest(key=key):
                self.assertEqual(self.page(key), "sent")
        self.assertEqual(len(self.posts), 5)

    def test_no_other_name_does(self):
        for key in ("page:dante-clock-pp:1", "page:capture-loss-cam5:1", "page:clocks-snv:1",
                    "page:dcontroller.clocks-snv:1", "page:mediabox.lost-snv:1", "page:x.prod-miva:1",
                    "page:production:1", "page:lost:1", "page:prod-:1", "page:disk:1"):
            with self.subTest(key=key):
                self.assertEqual(self.page(key), "suppressed")
        self.assertEqual(self.posts, [])

    def test_the_caller_hears_that_the_name_is_not_taken(self):
        args = m.Mock(dedup_key="page:dante-clock-pp:1", dry_run=False)
        with m.patch.object(sys, "stderr", io.StringIO()) as err:
            self.assertEqual(relay.page_exit(args, "suppressed"), 1)
        self.assertIn("prod-<instance>", err.getvalue())
        self.assertIn("--owner-notice", err.getvalue())


class OurOwnAlarmsGoToTheFooter(_Production):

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

    def test_a_dry_run_leaves_the_footer_alone(self):
        self.sweep({}, time.time(), "down", dry_run=True)
        self.assertEqual(self.notes(), {})

    def test_a_dead_box_of_the_fleet_too(self):
        now = time.time()

        def rows(fresh):
            def row(at, dev1):
                stamp = datetime.datetime.fromtimestamp(at, datetime.timezone.utc).isoformat()
                return {"ts": stamp, "per_host": {"dev1": dev1, "gk": {"total_usd": 1.0}}}
            return [row(now - 5 * 86400, {"total_usd": 1.0}), row(now, fresh)]

        def run(state, at, fresh):
            return conformance_heartbeat.run_conformance_heartbeat_check(
                at, state, send_fn=notify.send, fleet_rows_fn=lambda: rows(fresh),
                hosts_fn=lambda: [{"name": "dev1"}, {"name": "gk"}], persist=lambda: None,
                interval=0, lookback=10 * 86400, collection_stale=10 * 86400, stale=86400,
                feed_mtimes_fn=lambda: (None, None))
        state = {}
        logs = run(state, now, {"error": "x"})
        self.assertIn("dev1", self.notes().get("conformance-hb-dev1", ""), logs)
        run(state, now + 60, {"total_usd": 1.0})
        self.assertEqual(self.notes(), {})
        self.assertEqual(self.posts, [])

    def test_a_blocked_account_shows_in_the_project_it_blocks(self):
        proj = self.home / "proj"
        (proj / ".git").mkdir(parents=True)
        with m.patch("watchdog.pane_owner", return_value="zbynek"):
            goal._account_limit_notify_owner(notify.send, "%1", None, "5e55", str(proj), False, 1, "loc")
        self.assertIn("zablokovaný", self.notes().get("account-blocked", ""))
        self.assertEqual(self.posts, [])

    def test_a_reader_of_discord_gets_the_message_and_no_notice(self):
        os.environ["AIRULESET_TEST_DISCORD_READERS"] = "david"
        status = cli_owner_notice.tell(notify.send, "text", "x", str(ROOT), owner="david", dedup_key="a:1")
        self.assertEqual((status, self.notes()), ("sent", {}))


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
        self.assertNotIn("david gets", text)


if __name__ == "__main__":
    unittest.main()
