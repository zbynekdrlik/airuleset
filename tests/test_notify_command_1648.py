"""#1648: `airuleset.py notify` pages, puts a notice into the footer, or records a finished ticket."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock as m

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import notify                                             # noqa: E402

ENV = {"DISCORD_NOTIFICATION_CHANNEL_ID": "123", "DISCORD_NOTIFICATION_CHANNEL_ZBYNEK": "770011", "DISCORD_MENTION_ZBYNEK": "4445556667"}
ENV["DISCORD_BOT_" + "TOKEN"] = "x"


class _Home(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.repo = self.home / "proj"
        (self.repo / ".git").mkdir(parents=True)

    def run_it(self, *argv, rc=0):
        r = subprocess.run([sys.executable, str(ROOT / "airuleset.py"), "notify", *argv], capture_output=True, text=True, timeout=60,
                           env={**os.environ, "HOME": str(self.home), "TMUX_PANE": ""})
        self.assertEqual(r.returncode, rc, r.stdout + r.stderr)
        return r

    def log(self):
        p = self.home / ".claude" / "notify-delivery.log"
        return p.read_text() if p.exists() else ""

    def delivered(self, key):
        with m.patch.object(notify, "_claude_dir", lambda: str(self.home / ".claude")):
            return notify.marker_delivered(key)


class TheCardOfATicket(_Home):
    def card(self, *more, achieved="Obchod posiela potvrdenie s cenou", rc=0):
        return self.run_it("--run-card", "--repo", "owner/shop", "--issue", "7", "--goal", "Cena v potvrdení", "--achieved", achieved,
                           "--version", "1.2.3", "--url", "Obchod=https://x", *more, rc=rc)

    def test_it_is_recorded_and_says_what_landed(self):
        self.assertEqual(self.card().stdout.strip(), "suppressed")
        self.assertTrue(self.delivered("shop#7"))
        self.assertIn("recorded kind=run-card key=shop#7 reason=1.2.3: Obchod posiela potvrdenie s cenou", self.log())

    def test_a_hand_off_says_so(self):
        self.card("--handoff", "--pr", "https://github.com/owner/shop/pull/9", "--merge-sha", "abc", "--review", "ok")
        self.assertIn("reason=handoff: Obchod", self.log())

    def test_a_dry_run_records_nothing(self):
        self.card("--dry-run")
        self.assertEqual((self.delivered("shop#7"), self.log()), (False, ""))

    def test_text_that_says_nothing_is_refused(self):
        for text in ("", "  ", "hotovo", "HOTOVO!", "PR zmergnutý, deploy beží", "ok.", "✅", "n/a", "#7", "-"):
            r = self.card(achieved=text, rc=1)
            self.assertIn("REFUSED (shop#7)", r.stderr, text)
        self.assertFalse(self.delivered("shop#7"))
        self.assertIn("refused kind=run-card key=shop#7 reason=achieved-says-nothing", self.log())

    def test_a_card_without_its_ticket_is_refused(self):
        for argv, key, lacks in ((["--issue", "7"], "?#7", "--repo"), (["--repo", "o/shop"], "shop#?", "--issue"), ([], "?#?", "--repo and --issue")):
            r = self.run_it("--run-card", "--achieved", "Niečo pristálo", *argv, rc=1)
            self.assertIn("REFUSED (%s): needs %s" % (key, lacks), r.stderr)
            self.assertIn("key=%s reason=missing %s" % (key, lacks), self.log())


class ANotice(_Home):
    def test_it_stands_in_the_footer_until_it_is_taken_back(self):
        self.run_it("--body", "Disk je plný", "--owner-notice", "disk", "--cwd", str(self.repo))
        q = self.home / ".claude" / "discord-questions.json"
        (e,) = json.loads(q.read_text()).values()
        self.assertEqual((e["block"], e["cwd"], e["session"].split(":")[0]), ("Disk je plný", str(self.repo), "notice"))
        self.run_it("--clear-owner-notice", "disk", "--cwd", str(self.repo))
        self.assertEqual(json.loads(q.read_text()), {})


class APage(_Home):
    """`send()` as an account of PAGE_OF; the network is the only thing that is faked."""

    def setUp(self):
        super().setUp()
        self.posts, self.ok = [], True
        for p in (m.patch.object(notify, "_claude_dir", lambda: str(self.home / ".claude")),
                  m.patch.object(notify, "_current_user", lambda: "gatekeeper"),
                  m.patch.object(notify, "_post_discord", lambda t, ch, text: self.posts.append((ch, text)) or self.ok)):
            p.start()
            self.addCleanup(p.stop)

    def page(self, key="page:prod-shop", **kw):
        return notify.send("Obchod neodpovedá", env=dict(ENV), dedup_key=key, **kw)

    def test_it_goes_to_the_owner_with_the_mention(self):
        self.assertEqual(self.page(), "sent")
        self.assertEqual(self.posts, [("770011", "<@4445556667> Obchod neodpovedá")])
        self.assertIn("sent kind=page key=page:prod-shop:", self.log())

    def test_once_in_ten_minutes(self):
        self.assertEqual([self.page(), self.page("page:prod-shop:other"), self.page("page:prod-second")], ["sent", "dedup", "sent"])

    def test_one_that_failed_is_tried_again(self):
        self.ok = False
        self.assertEqual(self.page(), "error")
        self.ok = True
        self.assertEqual(self.page(), "sent")

    def test_without_a_channel_it_says_so_and_can_be_sent_later(self):
        env = {k: v for k, v in ENV.items() if "CHANNEL" not in k}
        self.assertEqual(notify.send("x", env=env, dedup_key="page:prod-shop"), "no-config")
        self.assertIn("no-config kind=page", self.log())
        self.assertEqual(self.page(), "sent")

    def test_what_is_no_page_reaches_nobody_and_counts_as_told(self):
        for key in ("page:dante-clock", "page:lost-snv", "usage:80", "shop#7", None):
            self.assertEqual(self.page(key, owner="david"), "suppressed", key)
        self.assertEqual(self.posts, [])
        self.assertTrue(notify.marker_delivered("shop#7"))
        self.assertIn("suppressed kind=no-page key=usage:80 reason=owner=david", self.log())

    def test_a_dry_run_sends_and_writes_nothing(self):
        with m.patch("builtins.print") as said:
            self.assertEqual(self.page(dry_run=True), "dry-run")
        said.assert_called_once_with("<@4445556667> Obchod neodpovedá")
        self.assertEqual((self.posts, self.log()), ([], ""))

    def test_the_log_stays_one_line_per_event_and_within_its_size(self):
        notify.log_delivery("sent", kind="page", key="a\nb", reason="c\r\nd")
        self.assertEqual(self.log().count("\n"), 1)
        with m.patch.object(notify, "_DELIVERY_LOG_CAP", 10):
            notify.log_delivery("sent", key="next")
        self.assertIn("key=next", self.log())
        self.assertIn("key=a b", (self.home / ".claude" / "notify-delivery.log.1").read_text())


if __name__ == "__main__":
    unittest.main()
