"""#1601: the controller reads a Discord thread the owner named and writes it into the project's account, once a day."""
import subprocess
import unittest
from unittest import mock

import cli_account_bootstrap as bootstrap
from watchdog import discord_feed as feed

DAY = 86400
FEEDS = {"dfb": {"channel": "42", "name": "de-feedback"}}


def _msg(n, text="text %d", who="Anna", **more):
    return {"id": str(n), "timestamp": "2026-12-%02dT10:00:00+00:00" % (1 + n % 28), "content": text % n if "%d" in text else text,
            "author": {"username": "anna_x", "global_name": who}, **more}


class Discord:
    """The channel's messages as Discord pages them: newest first, at most 100, `before` an id."""

    def __init__(self, msgs):
        self.msgs, self.asked = sorted(msgs, key=lambda m: -int(m["id"])), []

    def __call__(self, token, method, path):
        self.asked.append((token, method, path))
        before = int(path.split("before=")[1]) if "before=" in path else 10 ** 9
        return [m for m in self.msgs if int(m["id"]) < before][:100]


class TestReading(unittest.TestCase):
    def test_all_pages_oldest_first(self):
        api = Discord([_msg(n) for n in range(1, 251)])
        got = feed.messages("42", api, "KEY")
        self.assertEqual([int(m["id"]) for m in got], list(range(1, 251)))
        self.assertEqual({(t, m) for t, m, _p in api.asked}, {("KEY", "GET")})
        self.assertTrue(all(p.startswith("channels/42/messages?limit=100") for _t, _m, p in api.asked))

    def test_a_long_channel_gives_its_newest_part(self):
        got = feed.messages("42", Discord([_msg(n) for n in range(1, 3001)]), "KEY")
        self.assertEqual((len(got), got[-1]["id"]), (100 * feed.PAGES, "3000"))

    def test_no_answer_is_an_error_and_no_empty_file(self):
        with self.assertRaises(RuntimeError):
            feed.messages("42", lambda *_a: None, "KEY")
        with self.assertRaises(RuntimeError):
            feed.messages("42", Discord([_msg(1)]), "")


class TestTheFile(unittest.TestCase):
    def text(self, *msgs):
        return feed.render("de-feedback", "42", list(msgs), 1798405200)

    def test_when_it_was_read_and_whose_words_these_are(self):
        head = self.text(_msg(1)).split("\n###")[0]
        self.assertIn("2026-12-27 21:00 UTC", head)
        self.assertIn("written by other people", head)

    def test_each_message_with_its_author_time_answer_and_files(self):
        answered = _msg(1, "first", who="Boris")
        got = self.text(answered, _msg(2, "second", referenced_message=answered, attachments=[{"filename": "a.wav", "url": "https://cdn/a.wav"}]))
        self.assertIn("### 2026-12-02 10:00 Boris\n\nfirst\n", got)
        self.assertIn("### 2026-12-03 10:00 Anna, answers Boris\n\nsecond\n\n- a.wav: https://cdn/a.wav\n", got)

    def test_an_author_without_a_display_name(self):
        self.assertIn("anna_x", self.text(_msg(1, who=None)))


class TestWriting(unittest.TestCase):
    def write(self, rc=0):
        run = mock.Mock(return_value=subprocess.CompletedProcess([], rc, "", "no space"))
        feed.write("dfb", "de-feedback", "hello č", run=run)
        return run.call_args

    def test_over_the_declared_entry_whole_or_not_at_all(self):
        args, kw = self.write()
        self.assertEqual((args[0][0], args[0][-2]), ("ssh", "dfb@100.104.8.125"))
        self.assertNotIn("hello", " ".join(args[0]))
        self.assertEqual(kw["input"], "hello č")
        self.assertIn("umask 077", args[0][-1])
        self.assertIn("mv ~/.claude/discord/de-feedback.md.new ~/.claude/discord/de-feedback.md", args[0][-1])

    def test_a_failure_is_said(self):
        with self.assertRaisesRegex(RuntimeError, "no space"):
            self.write(rc=1)


class TestTheJob(unittest.TestCase):
    def job(self, now, state, here=True, api=None, feeds=FEEDS, **kw):
        self.wrote, self.saved = [], []
        return feed.run_job(now, state, lambda: self.saved.append(dict(state)), feeds=feeds, here=here, token="KEY",
                            api=api or Discord([_msg(1)]), write=lambda *a: self.wrote.append(a), **kw)

    def test_once_a_day(self):
        state = {}
        self.assertEqual(self.job(1000, state), ["discord-feed: de-feedback, 1 messages for dfb"])
        self.assertEqual([w[:2] for w in self.wrote], [("dfb", "de-feedback")])
        self.assertEqual((self.job(1000 + DAY - 1, state), self.wrote), ([], []))
        self.assertEqual(len(self.job(1000 + DAY, state)), 1)

    def test_a_failed_reading_is_tried_again_in_an_hour_not_every_minute(self):
        state = {}
        with self.assertRaises(RuntimeError):
            self.job(1000, state, api=lambda *_a: None)
        self.assertTrue(self.saved)
        self.assertEqual(self.job(1060, state), [])
        self.assertEqual(len(self.job(1000 + 3600, state)), 1)

    def test_one_feed_a_sweep_and_one_that_fails_does_not_stop_the_other(self):
        two, state = {**FEEDS, "nstack": {"channel": "7", "name": "video"}}, {}
        with self.assertRaises(RuntimeError):
            self.job(1000, state, feeds=two, api=lambda *_a: None)
        self.assertEqual(self.job(1060, state, feeds=two), ["discord-feed: video, 1 messages for nstack"])

    def test_nothing_away_from_the_controller_and_nothing_written_in_a_dry_run(self):
        state = {}
        self.assertEqual((self.job(1000, state, here=False), self.wrote), ([], []))
        self.assertEqual(self.job(1000, state, dry_run=True), ["discord-feed: would read de-feedback for dfb"])
        self.assertEqual((self.wrote, state), ([], {}))


class TestTheDeclaration(unittest.TestCase):
    def test_each_feed_has_a_live_account_a_channel_and_a_plain_name(self):
        self.assertEqual(feed.FEEDS["dfb"], {"channel": "1582740784027799632", "name": "de-feedback"})   # the owner, 27.12.2026
        for account, spec in feed.FEEDS.items():
            self.assertFalse(bootstrap.is_pending(account))
            self.assertRegex(spec["channel"], r"^\d{17,20}$")
            self.assertRegex(spec["name"], r"^[a-z0-9-]+$")

    def test_the_watchdog_runs_it(self):
        import inspect
        import airuleset
        self.assertIn("discord_feed_enabled=True", inspect.getsource(airuleset.cmd_watchdog))
