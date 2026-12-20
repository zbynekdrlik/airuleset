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

    def run_send(self, *argv, text=REPORT):
        real, out, err = pc.Peer, io.StringIO(), io.StringIO()

        def peer(_host, user, uid, cwd, _home, **kw):
            return real(HOST, user, uid, cwd, self.home, sock_dir=self.sock,
                        config_dir=self.cfg, **kw)

        with mock.patch.object(pc, "Peer", peer), \
                mock.patch.object(sys, "stdin", io.StringIO(text)), \
                mock.patch.object(sys, "stdout", out), mock.patch.object(sys, "stderr", err):
            rc = pc.main(["send", *argv])
        return rc, out.getvalue(), err.getvalue()


class TestSendMode(_Cli):
    def test_a_linked_session_gets_the_report_marked_automatic(self):
        b = self.peer("beta")
        b.start_listener()
        rc, out, _ = self.run_send("--project", "alpha", "--to", "beta")
        self.assertEqual(rc, 0)
        self.assertIn("delivered to 1 beta", out)
        (text, meta), = b.delivered
        self.assertEqual(meta, {"from": "alpha"})
        self.assertTrue(text.startswith("Automatic report from a program of alpha"), text)
        self.assertIn("not from its Claude session", text)
        self.assertTrue(text.endswith(REPORT), text)

    def test_no_live_session_is_rc_1_on_stderr(self):
        rc, out, err = self.run_send("--project", "alpha", "--to", "beta")
        self.assertEqual((rc, out), (1, ""))
        self.assertIn("no live session", err)

    def test_an_unlinked_project_is_rc_1(self):
        g = self.peer("gamma")
        rc, _, err = self.run_send("--project", "alpha", "--to", "gamma")
        self.assertEqual(rc, 1)
        self.assertIn("not linked", err)
        self.assertEqual(g.delivered, [])

    def test_a_foreign_project_name_is_refused(self):
        b = self.peer("beta")
        b.start_listener()
        rc, _, err = self.run_send("--project", "foreign", "--to", "beta")
        self.assertEqual(rc, 1)
        self.assertIn("not a testhost project of account %s" % ME, err)
        self.assertEqual(b.delivered, [])

    def test_empty_text_is_not_sent_as_a_bare_prefix(self):
        b = self.peer("beta")
        b.start_listener()
        rc, _, err = self.run_send("--project", "alpha", "--to", "beta", text=" \n")
        self.assertEqual(rc, 1)
        self.assertIn("empty text", err)
        self.assertEqual(b.delivered, [])

    def test_the_fyi_policy_holds_for_a_program_too(self):
        b = self.peer("beta")
        b.start_listener()
        rc, _, err = self.run_send("--project", "alpha", "--to", "beta", text="FYI the rig is free")
        self.assertEqual(rc, 1)
        self.assertIn("not sent", err)
        self.assertEqual(b.delivered, [])

    def test_send_needs_a_target(self):
        err = io.StringIO()
        with mock.patch.object(sys, "stderr", err), self.assertRaises(SystemExit) as cm:
            pc.main(["send", "--project", "alpha"])
        self.assertEqual(cm.exception.code, 2)
        self.assertIn("send needs --to", err.getvalue())

    def test_send_never_listens(self):
        self.run_send("--project", "alpha", "--to", "beta")
        self.assertEqual(os.listdir(os.path.join(self.sock, ME)), [])


class TestOwnProject(_Cli):
    LINKS = [["alpha", "foreign"]]      # no link between two projects of ME

    def test_a_program_reaches_its_own_projects_session(self):
        a = self.peer("alpha")
        self.assertTrue(a.start_listener())
        rc, _, err = self.run_send("--project", "alpha", "--to", "alpha")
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

    def test_a_sibling_project_of_the_account_stays_refused(self):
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
