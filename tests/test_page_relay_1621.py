"""#1621: a page from an account without the bot token.

The token of the Discord bot is on `newlevel@dev1` alone (#1446). A `page:` of a project
account ended there with `no-config`, and the owner was told nothing. Now the account with
the token posts it. These tests run both ends over a real socket; only Discord itself and
systemctl are replaced.
"""
import io
import json
import os
import shutil
import socket
import sys
import tempfile
import threading
import time
import unittest
import unittest.mock as m
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import airuleset  # noqa: E402
import notify  # noqa: E402
from notify import relay  # noqa: E402

ME = notify._current_user()
TOKEN = {"DISCORD_BOT_TOKEN": "t", "DISCORD_NOTIFICATION_CHANNEL_ID": "42",
         "DISCORD_NOTIFICATION_CHANNEL_ZBYNEK": "77", "DISCORD_MENTION_ZBYNEK": "1234567"}


class Both(unittest.TestCase):
    """`send()` runs as an account without a token, `serve()` as the one that has it."""

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="airuleset-1621-"))
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.markers = self.dir / "markers"
        self.markers.mkdir()
        (self.markers / ME).write_text("")
        (self.dir / ".claude").mkdir()
        self.posted, self.env = [], dict(TOKEN)
        self.name = "\0airuleset-1621-%d-%s" % (os.getpid(), self.dir.name)
        for p in (m.patch.dict(os.environ, {"HOME": str(self.dir), "AIRULESET_NOTIFY_OWNER": ""}),
                  m.patch.object(notify, "PROJECT_ACCOUNT_MARKER_DIR", str(self.markers)),
                  m.patch.object(notify, "_dedup_path", lambda key: str(self.dir / key.replace(":", "_"))),
                  m.patch.object(notify, "_read_env", lambda: dict(self.env)),
                  m.patch.object(notify, "_post_discord",
                                 lambda token, channel, text: self.posted.append((token, channel, text)) or "991"),
                  # this account in the place of dcontroller, whose page it is (#1646)
                  m.patch.object(notify, "PAGE_OF", {ME: "lost-"}),
                  m.patch.object(notify, "RELAY_ACCOUNT", ME),
                  m.patch.object(relay, "NAME", self.name),
                  m.patch.object(relay, "ACCOUNT", ME)):
            p.start()
            self.addCleanup(p.stop)

    def listen(self, times=1):
        server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        server.bind(self.name)
        server.listen(4)
        self.addCleanup(server.close)

        def run():
            for _ in range(times):
                conn, _addr = server.accept()
                with redirect_stdout(io.StringIO()):
                    relay.serve(conn)
        t = threading.Thread(target=run, daemon=True)
        t.start()
        return t

    def page(self, key="page:lost-pp:1", body="Hodiny v Poprade vypadli", **kw):
        return notify.send(body, env={}, owner="zbynek", dedup_key=key, **kw)

    def log(self):
        path = Path(notify.delivery_log_path())
        return path.read_text() if path.exists() else ""


class TestAPageReachesTheOwner(Both):
    def test_the_account_with_the_token_posts_it(self):
        self.listen()
        self.assertEqual(self.page(), "sent")
        self.assertEqual(self.posted, [("t", "77", "<@1234567> Hodiny v Poprade vypadli")])

    def test_it_goes_to_the_owner_whoever_the_caller_named(self):
        """#1646: a page rings on one phone; the name a caller finds is that of its tmux session."""
        self.env.update(DISCORD_NOTIFICATION_CHANNEL_DAVID="88")
        self.listen()
        self.assertEqual(notify.send("x", env={}, owner="david", dedup_key="page:lost-a:1"), "sent")
        self.assertEqual(self.posted[0][1], "77")

    def test_a_long_page_is_cut_and_not_refused(self):
        self.listen(3)
        for n, body in enumerate(("x" * 400_000, "č" * 60_000, "🔴" * 5_000)):
            self.assertEqual(self.page(key="page:lost-long-%d:1" % n, body=body), "sent")
            self.assertLessEqual(len(self.posted[n][2]), 1900)

    def test_an_account_that_was_not_updated_yet_takes_the_page_too(self):
        """Until 1.26.0 the relay refused a request without `owner`; the accounts are updated one after another (#1648)."""
        seen = []
        with m.patch.object(relay, "ask", lambda request: (seen.append(request), ("sent", ""))[1]):
            self.assertEqual(self.page(), "sent")
        self.assertEqual(seen[0]["owner"], notify.PAGE_OWNER)

    def test_the_same_check_pages_once_in_ten_minutes(self):
        self.listen(3)
        self.assertEqual([self.page(key="page:lost-pp:1"), self.page(key="page:lost-pp:2")], ["sent", "dedup"])
        self.assertEqual(self.page(key="page:lost-snv:1"), "sent")

    def test_two_accounts_with_the_same_name_of_a_check_do_not_silence_each_other(self):
        long = "c" * 64
        keys = [relay.own_key(a, "page:%s:7" % c) for a in ("mediabox", "dcontroller") for c in ("disk", long, long[:-1] + "d")]
        self.assertEqual(len(set(keys)), 6)
        for k in keys:
            self.assertEqual(notify.page_dedup_key(k, now=4200), k)     # still a page for the owner's policy

    def test_an_account_with_a_token_posts_itself(self):
        self.assertEqual(notify.send("x", env=dict(TOKEN), owner="zbynek", dedup_key="page:lost-a:1"), "sent")

    def test_a_dry_run_hands_nothing_over(self):
        with redirect_stdout(io.StringIO()), m.patch.object(relay, "ask", side_effect=AssertionError):
            self.assertEqual(self.page(dry_run=True), "dry-run")


class TestAFailureIsTold(Both):
    def test_nobody_listens(self):
        self.assertEqual(self.page(), "no-config")
        self.assertIn("nobody answers", self.log())

    def test_the_other_account_lost_its_token_and_does_not_ask_itself(self):
        self.env.clear()
        self.listen()
        self.assertEqual(self.page(), "no-config")
        self.assertIn("no bot token", self.log())

    def test_discord_refuses_and_the_next_try_may_send(self):
        self.listen(2)
        with m.patch.object(notify, "_post_discord", lambda *a: False):
            self.assertEqual(self.page(), "error")
        self.assertEqual(self.page(), "sent")

    def test_a_listener_that_hangs_up(self):
        server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        server.bind(self.name)
        server.listen(1)
        self.addCleanup(server.close)
        threading.Thread(target=lambda: server.accept()[0].close(), daemon=True).start()
        self.assertEqual(self.page(), "error")

    def test_a_socket_of_another_account_gets_no_page(self):
        self.listen()
        with m.patch.object(relay, "ACCOUNT", "root" if ME != "root" else "daemon"):
            self.assertEqual(self.page(), "no-config")
        self.assertEqual(self.posted, [])
        self.assertIn("another account", self.log())


class TestWhatTheOtherSideTakes(Both):
    def ask(self, request):
        self.listen()
        return relay.ask(request)

    def test_only_a_page(self):
        for key in ("acctblock:x", "", None, "page:", "page:bad name:1", 7, "xpage:lost-a:1"):
            with self.subTest(key=key):
                self.name = "\0airuleset-1621-%d-%s-%r" % (os.getpid(), self.dir.name, key)
                with m.patch.object(relay, "NAME", self.name):
                    self.assertEqual(self.ask({"key": key, "body": "x"})[0], "refused")
        self.assertEqual(self.posted, [])

    def test_a_caller_that_dribbles_is_let_go(self):
        ours, theirs = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
        stop = threading.Event()

        def dribble():
            while not stop.wait(0.002):      # faster than any pause between two reads
                try:
                    ours.send(b" ")
                except OSError:
                    return
        t = threading.Thread(target=dribble, daemon=True)
        t.start()
        with ours, m.patch.object(relay, "READ", 0.4), redirect_stdout(io.StringIO()):
            begun = time.monotonic()
            relay.serve(theirs)
            self.assertLess(time.monotonic() - begun, 2)
            stop.set()
            t.join(5)

    def test_only_a_text(self):
        for body in ("", "  ", None, 5, ["x"]):
            with self.subTest(body=body):
                self.name = "\0airuleset-1621-%d-%s-%r" % (os.getpid(), self.dir.name, body)
                with m.patch.object(relay, "NAME", self.name):
                    self.assertEqual(self.ask({"key": "page:lost-a:1", "body": body})[0], "refused")
        self.assertEqual(self.posted, [])

    def test_only_from_a_project_account(self):
        (self.markers / ME).unlink()
        self.assertEqual(self.ask({"key": "page:lost-a:1", "body": "x"})[0], "refused")
        self.assertEqual(self.posted, [])

    def test_no_object_and_too_much_text(self):
        for raw in (b"[1]", b"nonsense", b"", b'{"key": "page:lost-a:1", "body": "' + b"x" * (relay.MAX + 10) + b'"}'):
            with self.subTest(raw=raw[:20]):
                ours, theirs = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
                with ours:
                    ours.sendall(raw)
                    ours.shutdown(socket.SHUT_WR)
                    with redirect_stdout(io.StringIO()):
                        relay.serve(theirs)
                    self.assertEqual(json.loads(ours.recv(4000))["status"], "refused")
        self.assertEqual(self.posted, [])


class TestTheCheck(Both):
    """`notify --dry-run` with a page says how it would go, without sending it."""

    def cli(self, key="page:lost-pp:1", status="dry-run", dry_run=True):
        args = SimpleNamespace(body="x", dedup_key=key, dry_run=dry_run)
        err = io.StringIO()
        with redirect_stderr(err):
            code = relay.page_exit(args, status)
        return code, err.getvalue()

    def test_through_the_other_account(self):
        here = threading.current_thread()
        with m.patch.object(relay, "_own_env",
                            lambda: {} if threading.current_thread() is here else dict(self.env)):
            self.listen()
            code, text = self.cli()
        self.assertEqual(code, 0)
        self.assertIn("through %s" % ME, text)
        self.assertEqual(self.posted, [])

    def test_nowhere(self):
        with m.patch.object(relay, "_own_env", lambda: {}):
            code, text = self.cli()
        self.assertEqual(code, 1)
        self.assertIn("NOWHERE", text)

    def test_by_itself(self):
        self.assertEqual(self.cli()[0], 0)

    def test_a_token_without_a_channel_is_nowhere(self):
        self.env = {"DISCORD_BOT_TOKEN": "t"}
        self.assertEqual(self.cli()[0], 1)

    def test_other_keys_and_real_sends_say_nothing(self):
        self.assertEqual(self.cli(key="acctblock:x"), (0, ""))
        self.assertEqual(self.cli(key="acctblock:x", status="no-config", dry_run=False), (0, ""))

    def test_a_real_page_that_nobody_got_is_an_error_of_the_command(self):
        for status, code in (("sent", 0), ("dedup", 0), ("no-config", 1), ("refused", 1), ("error", 1), ("suppressed", 1)):
            with self.subTest(status=status):
                self.assertEqual(self.cli(status=status, dry_run=False)[0], code)

    def command(self, *more, key="page:lost-pp:1"):
        out, err = io.StringIO(), io.StringIO()
        argv = ["airuleset.py", "notify", "--body", "x", "--dedup-key", key, *more]
        with m.patch.object(sys, "argv", argv), redirect_stdout(out), redirect_stderr(err):
            try:
                airuleset.main()
                code = 0
            except SystemExit as end:
                code = end.code or 0
        return code, out.getvalue(), err.getvalue()

    def test_the_command_ends_with_an_error_when_nobody_would_be_told(self):
        self.env.clear()
        code, out, err = self.command("--dry-run")
        self.assertEqual((code, "dry-run" in out, "NOWHERE" in err), (1, True, True))
        self.assertEqual(self.command()[0], 1)

    def test_a_name_the_policy_drops_is_an_error_too(self):
        with m.patch.dict(os.environ, {"AIRULESET_NOTIFY_OWNER": "zbynek"}):
            for more in (["--dry-run"], []):
                code, _out, err = self.command(*more, key="page:capture_loss:1")
                self.assertEqual((code, "NOWHERE" in err), (1, True))
        self.assertEqual(self.posted, [])


class TestInstall(Both):
    def setUp(self):
        super().setUp()
        self.calls, self.rc = [], 0

    def step(self, user=ME):
        def systemctl(args):
            self.calls.append(args)
            return self.rc, "", "no bus" if self.rc else ""
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            return relay.install_step(user=user, systemctl=systemctl)

    def units(self):
        return sorted(p.name for p in (self.dir / ".config/systemd/user").glob("*")) \
            if (self.dir / ".config").exists() else []

    def test_the_account_with_the_token_offers_the_socket(self):
        self.assertTrue(self.step())
        self.assertEqual(self.units(), ["airuleset-page.socket", "airuleset-page@.service"])
        sock = (self.dir / ".config/systemd/user/airuleset-page.socket").read_text()
        self.assertIn("ListenStream=@airuleset-page\n", sock)
        self.assertIn("Accept=yes", sock)
        service = (self.dir / ".config/systemd/user/airuleset-page@.service").read_text()
        self.assertIn("StandardInput=socket", service)
        self.assertIn("%s/notify/relay.py" % ROOT, service)
        self.assertIn(["enable", "--now", "airuleset-page.socket"], self.calls)

    def test_a_changed_socket_is_started_again_and_an_equal_one_is_not(self):
        self.step()
        self.assertIn(["restart", "airuleset-page.socket"], self.calls)
        self.calls.clear()
        self.step()
        self.assertNotIn(["restart", "airuleset-page.socket"], self.calls)

    def test_no_other_account_gets_it(self):
        self.assertTrue(self.step(user="somebody"))
        self.env.clear()
        self.assertTrue(self.step())
        self.assertEqual((self.units(), self.calls), ([], []))

    def test_a_socket_that_does_not_start_fails_the_install(self):
        self.rc = 1
        self.assertFalse(self.step())
        self.rc = 0
        self.calls.clear()
        self.assertTrue(self.step())
        self.assertIn(["restart", "airuleset-page.socket"], self.calls)     # the failed one is made up for

    def test_a_failed_update_leaves_the_relay_that_worked(self):
        self.assertTrue(self.step())
        unit = self.dir / ".config/systemd/user/airuleset-page@.service"
        before = unit.read_text()
        self.rc = 1
        with m.patch.object(relay, "SERVICE_UNIT", before + "# newer\n"):
            self.assertFalse(self.step())
            self.assertEqual(unit.read_text(), before)
            self.rc = 0
            self.calls.clear()
            self.assertTrue(self.step())
        self.assertIn("# newer", unit.read_text())
        self.assertIn(["restart", "airuleset-page.socket"], self.calls)

    def test_a_folder_that_cannot_be_written_fails_only_this_step(self):
        (self.dir / ".config").write_text("a file where the folder belongs")
        self.assertFalse(self.step())

    def test_the_real_program_answers_on_its_standard_input(self):
        import subprocess
        ours, theirs = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
        with ours, theirs:
            ours.sendall(b'{"check": true}')
            ours.shutdown(socket.SHUT_WR)
            subprocess.run([sys.executable, "-I", str(ROOT / "notify/relay.py")], stdin=theirs,
                           capture_output=True, timeout=60, env={"HOME": str(self.dir), "PATH": os.environ["PATH"]}, check=True)
            self.assertIn(json.loads(ours.recv(4000))["status"], ("refused", "no-config"))


if __name__ == "__main__":
    unittest.main()
