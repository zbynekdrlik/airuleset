"""#1507: dev2 watches the rig's alarm path: both venue boxes, the state file of dev1's alarm
watch, and a probe nobody can read for an hour says so (presenter-snv asked a dead address for days)."""
import unittest

import cli_fleet
import watchdog.healthz_probe as hp

NOW = 1798000000.0
STEP = hp.HEALTHZ_PROBE_INTERVAL_S
WATCH = {"name": "rig-alarm-watch-dev1", "file": "newlevel@100.104.8.125:/home/dcontroller/x/state.json",
         "max_age_s": 600, "down_samples": 1, "owner": "zbynek"}
HTTP = {"name": "presenter-snv", "url": "http://presenter.lan/healthz", "path": ".ai", "owner": "zbynek"}


class Base(unittest.TestCase):
    def setUp(self):
        self.state, self.sent, self.now = {}, [], NOW

    def send(self, body, owner=None, dedup_key=None, dry_run=False, **kw):
        self.sent.append(body)
        return "sent"

    def look(self, probe, fetch=None, run=None, dry_run=False):
        self.now += STEP
        return hp.healthz_probe_job(self.now, self.state, [probe], fetch=fetch, send_fn=self.send,
                                    file_run=run, dry_run=dry_run)


class FileProbe(Base):
    def reply(self, text, rc=0):
        def run(argv, timeout):
            self.argv = argv
            return rc, text
        return run

    def test_a_fresh_file_is_up_by_the_other_boxs_clock(self):
        logs = self.look(WATCH, run=self.reply("5000\n4990\n"))
        self.assertIn("-> ok", logs[0])
        self.assertEqual(self.argv[0], "ssh")
        self.assertIn("newlevel@100.104.8.125", self.argv)
        self.assertIn("/home/dcontroller/x/state.json", self.argv[-1])

    def test_an_old_or_missing_file_alarms_once_and_says_when_it_runs_again(self):
        for text in ("5000\n4399\n", "5000\nmissing\n"):
            with self.subTest(text=text):
                self.setUp()
                self.look(WATCH, run=self.reply(text))
                self.look(WATCH, run=self.reply(text))
                self.assertEqual(len(self.sent), 1)
                self.assertIn("rig-alarm-watch-dev1", self.sent[0])
                self.assertIn("nebeží", self.sent[0])
                self.look(WATCH, run=self.reply("9000\n8999\n"))
                self.assertIn("opäť beží", self.sent[1])

    def test_a_growing_age_is_not_a_new_alarm(self):
        for age in (700, 1000, 1300):
            self.look(WATCH, run=self.reply("5000\n%d\n" % (5000 - age)))
        self.assertEqual(len(self.sent), 1)

    def test_no_answer_from_the_box_is_not_a_dead_job(self):
        def broken(argv, timeout):
            raise TimeoutError
        for run in (self.reply("", rc=255), self.reply("", rc=1), self.reply("junk"), broken):
            self.assertIn("unmeasurable", self.look(WATCH, run=run)[0])
        self.assertEqual(self.sent, [])


class Unreadable(Base):
    def dead(self, url, timeout=None):
        raise OSError("no route")

    def up(self, url, timeout=None):
        return 200, '{"ai": {"connected": true}}'

    def test_an_hour_without_an_answer_alarms_once(self):
        for _ in range(11):
            self.look(HTTP, fetch=self.dead)
        self.assertEqual(self.sent, [])
        for _ in range(5):
            self.look(HTTP, fetch=self.dead)
        self.assertEqual(len(self.sent), 1)
        self.assertIn("nedá prečítať", self.sent[0])
        self.look(HTTP, fetch=self.up)
        self.assertEqual(len(self.sent), 2)

    def test_one_answer_starts_the_hour_again(self):
        for fetch in [self.dead] * 11 + [self.up] + [self.dead] * 11:
            self.look(HTTP, fetch=fetch)
        self.assertEqual(self.sent, [])

    def test_a_dry_run_counts_nothing(self):
        for _ in range(20):
            self.look(HTTP, fetch=self.dead, dry_run=True)
        self.assertEqual((self.sent, self.state), ([], {}))


class OneOutageOneMessage(Base):
    """Review of #1507: a box without power must not alarm again through what runs on it."""
    BOX = {"name": "companion-pp", "ssh": "100.101.72.101:22", "down_samples": 4, "owner": "zbynek"}
    ON_IT = dict(HTTP, name="presenter-pp", box="companion-pp")

    def both(self, up):
        self.now += STEP

        def banner(host, port, timeout):
            if not up:
                raise TimeoutError()
            return b"SSH-2.0"

        def fetch(url, timeout):
            raise OSError("no route")
        hp.healthz_probe_job(self.now, self.state, [self.ON_IT, self.BOX], fetch=fetch,
                             send_fn=self.send, ssh_probe=banner)

    def test_a_dead_box_alarms_once(self):
        for _ in range(3 * hp.UNREAD_SAMPLES):
            self.both(up=False)
        self.assertEqual(len(self.sent), 1)
        self.assertIn("companion-pp", self.sent[0])
        self.both(up=True)                                  # the box is back, its service still silent
        self.assertEqual(len(self.sent), 2)
        for _ in range(hp.UNREAD_SAMPLES):
            self.both(up=True)
        self.assertIn("presenter-pp", self.sent[-1])
        self.assertEqual(len(self.sent), 3)

    def test_a_missed_banner_now_and_then_does_not_hide_a_dead_service(self):
        for k in range(3 * hp.UNREAD_SAMPLES):
            self.both(up=k % 5 != 0)
        self.assertEqual(len(self.sent), 1, self.sent)
        self.assertIn("presenter-pp", self.sent[0])

    def test_the_looks_run_side_by_side(self):
        """The job may start late in a poll, so its time is the slowest look, not their sum."""
        import threading
        meet = threading.Barrier(3, timeout=5)

        def banner(host, port, timeout):
            meet.wait()
            return b"SSH-2.0"
        probes = [dict(self.BOX, name="b%d" % i) for i in range(3)]
        logs = hp.healthz_probe_job(NOW, self.state, probes, fetch=None, send_fn=self.send, ssh_probe=banner)
        self.assertEqual([line.split()[1] for line in logs], ["b0", "b1", "b2"])
        self.assertTrue(all("-> ok" in line for line in logs), logs)


class Declaration(unittest.TestCase):
    def test_what_runs_on_a_watched_box_names_it(self):
        probes = next(h for h in cli_fleet.REMOTE_HOSTS if h["name"] == "dev2")["health_probes"]
        self.assertEqual({p["name"]: p["box"] for p in probes if "box" in p},
                         {"presenter-snv": "companion-snv", "presenter-pp": "companion-pp",
                          "rig-alarm-watch-dev1": "dev1"})
        self.assertTrue(cli_fleet.validate_health_probes([dict(HTTP, box="nowhere")]))
        self.assertTrue(all(p.get("down_samples", 2) > 1 for p in probes))

    def test_dev2_watches_the_venue_boxes_and_the_alarm_watch(self):
        probes = {p["name"]: p for p in cli_fleet.box_health_probes("newlevel", hostname="dev2")}
        self.assertIn("10.77.9.25:22", probes["companion-snv"]["ssh"])
        self.assertIn("100.101.72.101:22", probes["companion-pp"]["ssh"])
        self.assertTrue(probes["rig-alarm-watch-dev1"]["file"].endswith("rig-alarm-watch/state.json"))
        self.assertEqual(probes["rig-alarm-watch-dev1"]["max_age_s"], 600)
        self.assertNotIn("10.77.9.205", probes["presenter-snv"]["url"])

    def test_the_file_shape_is_checked(self):
        self.assertEqual(cli_fleet.validate_health_probes([WATCH]), [])
        for bad in (dict(WATCH, file="100.104.8.125:/x"), dict(WATCH, file="a@1.2.3.4:x"),
                    dict(WATCH, max_age_s=0), dict(WATCH, max_age_s=None), dict(WATCH, url="http://a/"),
                    dict(WATCH, ssh="1.2.3.4:22"), dict(WATCH, file="a@1.2.3.4:/x y")):
            with self.subTest(bad=bad):
                self.assertTrue(cli_fleet.validate_health_probes([bad]))


if __name__ == "__main__":
    unittest.main()
