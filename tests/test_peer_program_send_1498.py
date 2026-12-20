"""#1498 — a program (a timer, not a Claude session) reports over the peer channel.

dcontroller's rig lease check (dcontroller v0.1.201) had only `airuleset.py notify`,
the owner's device path, which is `suppressed` by policy: a project that kept the rig
past its declared time was reported to nobody. `peer_channel.py send` uses the same
`Peer.send` as a session, marks the text as automatic, and may reach the account's
OWN project (the lease's manager), which a session itself still may not message.
"""
import io
import json
import os
import pwd
import socket
import sys
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "tests"))

import peer_channel as pc  # noqa: E402
from test_peer_channel_1266 import HOST, ME, OTHER, _Env  # noqa: E402

REPORT = "restreamer holds the rig 12 min past its declared end: release it or ask for more."


class _Cli(_Env):
    """The real `main(["send", ...])` against real sockets of the harness dirs."""

    def run_send(self, *argv, text=REPORT, stdin=None, err=None):
        """(rc, what it printed); ``stdin``: raw bytes, the way a timer feeds them."""
        real, err = pc.Peer, err or io.StringIO()
        stdin = io.TextIOWrapper(io.BytesIO(text.encode() if stdin is None else stdin),
                                 encoding="utf-8")

        def peer(_host, user, uid, cwd, _home, **kw):
            return real(HOST, user, uid, cwd, self.home, sock_dir=self.sock,
                        config_dir=self.cfg, **kw)

        with mock.patch.object(pc, "Peer", peer), \
                mock.patch.object(sys, "stdin", stdin), \
                mock.patch.object(sys, "stderr", err):
            rc = pc.main(["send", *argv])
        return rc, err.getvalue() if isinstance(err, io.StringIO) else ""


class TestSendMode(_Cli):
    def test_a_linked_session_gets_the_report_marked_automatic(self):
        b = self.peer("beta")
        b.start_listener()
        rc, out = self.run_send("--project", "alpha", "--to", "beta")
        self.assertEqual(rc, 0)
        self.assertIn("delivered to 1 beta", out)
        (text, meta), = b.delivered
        self.assertEqual(meta, {"from": "alpha"})
        self.assertTrue(text.startswith("Automatic report from a program of alpha"), text)
        self.assertIn("not from its Claude session", text)
        self.assertTrue(text.endswith(REPORT), text)

    def test_no_live_session_is_rc_1(self):
        rc, err = self.run_send("--project", "alpha", "--to", "beta")
        self.assertEqual(rc, 1)
        self.assertIn("no live session", err)

    def test_an_unlinked_project_is_rc_1(self):
        g = self.peer("gamma")
        rc, err = self.run_send("--project", "alpha", "--to", "gamma")
        self.assertEqual(rc, 1)
        self.assertIn("not linked", err)
        self.assertEqual(g.delivered, [])

    def test_a_foreign_project_name_is_refused(self):
        b = self.peer("beta")
        b.start_listener()
        rc, err = self.run_send("--project", "foreign", "--to", "beta")
        self.assertEqual(rc, 1)
        self.assertIn("not a testhost project of account %s" % ME, err)
        self.assertEqual(b.delivered, [])

    def test_empty_text_is_not_sent_as_a_bare_prefix(self):
        b = self.peer("beta")
        b.start_listener()
        rc, err = self.run_send("--project", "alpha", "--to", "beta", text=" \n")
        self.assertEqual(rc, 1)
        self.assertIn("empty text", err)
        self.assertEqual(b.delivered, [])

    def test_the_chat_filter_does_not_drop_a_report(self):
        # a session's "confirmed, ..." asks nothing; a program's report is the whole point
        for text in ("rig-lease-overdue: confirmed, restreamer 12 min over",
                     "received no heartbeat from restreamer for 12 min"):
            b = self.peer("beta")
            b.start_listener()
            rc, err = self.run_send("--project", "alpha", "--to", "beta", text=text)
            self.assertEqual(rc, 0, err)
            self.assertTrue(b.delivered[-1][0].endswith(text))
            b.close()

    def test_a_truncated_character_does_not_lose_the_report(self):
        b = self.peer("beta")
        b.start_listener()
        rc, err = self.run_send("--project", "alpha", "--to", "beta",
                                stdin="drží rig".encode()[:5] + b": uvolni")
        self.assertEqual(rc, 0, err)
        self.assertTrue(b.delivered[0][0].endswith("drž\ufffd: uvolni"), b.delivered)

    def test_a_closed_stdin_is_an_empty_text(self):
        with mock.patch.object(sys, "stdin", None):
            self.assertEqual(pc.stdin_text(), "")

    def test_an_unwritable_output_does_not_turn_a_delivery_into_a_failure(self):
        b = self.peer("beta")
        b.start_listener()

        class Full(io.TextIOBase):
            def write(self, _text):
                raise OSError(28, "No space left on device")

        rc, _ = self.run_send("--project", "alpha", "--to", "beta", err=Full())
        self.assertEqual(len(b.delivered), 1)
        self.assertEqual(rc, 0)         # else the caller reports to the next receiver too

    def test_send_needs_a_project_and_a_target(self):
        for argv in (["--project", "alpha"], ["--to", "beta"]):
            err = io.StringIO()
            with mock.patch.object(sys, "stderr", err), self.assertRaises(SystemExit) as cm:
                pc.main(["send", *argv])
            self.assertEqual(cm.exception.code, 2)
            self.assertIn("send needs --project and --to", err.getvalue())

    def test_send_never_listens(self):
        with mock.patch.object(pc, "channel_armed", return_value=True):
            self.run_send("--project", "alpha", "--to", "beta")
        self.assertEqual(os.listdir(os.path.join(self.sock, ME)), [])
        log = Path(self.home, ".claude", "logs", "peer-channel.log").read_text()
        self.assertNotIn('"register"', log)

    def test_a_session_still_listens_exactly_when_it_is_armed(self):
        for armed in (True, False):
            seen = []

            def peer(*_a, armed=None, _seen=seen, **_kw):
                _seen.append(armed)
                raise SystemExit(0)

            with mock.patch.object(pc, "channel_armed", return_value=armed), \
                    mock.patch.object(pc, "Peer", peer), self.assertRaises(SystemExit):
                pc.main(["serve", "--project", "alpha"])
            self.assertEqual(seen, [armed])


class TestBridgeHome(_Cli):
    def _bridge(self, home):
        doc = json.loads(Path(self.cfg, pc.LINKS_FILE).read_text())
        doc["bridges"] = {"alpha": {"home": home, "account": ME, "path": "~/devel/alpha",
                                    "hosts": {"far": {"account": "alpha-peer"}}}}
        Path(self.cfg, pc.LINKS_FILE).write_text(json.dumps(doc))

    def test_a_bridged_project_is_not_told_that_a_live_session_is_gone(self):
        self._bridge(HOST)
        rc, err = self.run_send("--project", "alpha", "--to", "alpha")
        self.assertEqual(rc, 1)
        self.assertIn("over a bridge", err)
        self.assertNotIn("only the owner starts sessions", err)

    def test_a_bridge_homed_elsewhere_changes_nothing(self):
        self._bridge("otherbox")
        rc, err = self.run_send("--project", "alpha", "--to", "beta")
        self.assertEqual(rc, 1)
        self.assertIn("no live session", err)


class TestOwnProject(_Cli):
    LINKS = [["alpha", "foreign"]]      # no link between two projects of ME

    def test_a_program_reaches_its_own_projects_session(self):
        a = self.peer("alpha")
        self.assertTrue(a.start_listener())
        rc, err = self.run_send("--project", "alpha", "--to", "alpha")
        self.assertEqual(rc, 0, err)
        self.assertEqual(len(a.delivered), 1)
        self.assertEqual(a.delivered[0][1], {"from": "alpha"})

    def test_a_session_still_cannot_message_itself(self):
        a = self.peer("alpha")
        a.start_listener()
        ok, out = a.send("alpha", REPORT)
        self.assertFalse(ok)
        self.assertIn("not linked", out)
        self.assertEqual(a.delivered, [])

    def test_another_account_cannot_claim_the_own_project(self):
        a = self.peer("alpha")
        reply = a.handle_request({"v": 1, "op": "msg", "from": "alpha", "to": "alpha",
                                  "text": "x"}, pwd.getpwnam(OTHER).pw_uid)
        self.assertFalse(reply["ok"])
        self.assertEqual(a.delivered, [])

    def test_a_sibling_project_under_its_own_name_stays_refused(self):
        a = self.peer("alpha")
        a.start_listener()
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.addCleanup(s.close)
        s.settimeout(3)
        s.connect(a.sock_path)
        s.sendall((json.dumps({"v": 1, "op": "msg", "from": "gamma", "to": "alpha",
                               "text": "x"}) + "\n").encode())
        self.assertIn(b"no link", s.recv(4096))
        self.assertEqual(a.delivered, [])


if __name__ == "__main__":
    unittest.main()
