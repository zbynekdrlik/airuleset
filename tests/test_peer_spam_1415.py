"""#1415 — peer messages that ask nothing are not sent.

Owner 30.11.2026: sessions woke each other ~300-440 times a day (2099 in
23.-29.11. on dev1) with thanks, acks, FYI and step-by-step status; every
message is a full turn of the receiving session. The policy: send only when
the receiver must act or answer; acks and self-declared FYI are refused at
`peer_send`, the per-sender rate limit is tight, and a linked session is told
the rule at start.
"""
import io
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "tests"))

import cli_peer_channel as cpc  # noqa: E402
import peer_channel as pc  # noqa: E402
import peer_policy as pp  # noqa: E402
from test_peer_channel_1266 import HOST, ME, _Recorder, _scratch, _write_config  # noqa: E402

# Real previews from the 23.-29.11. dev1 log (shortened).
ACKS = [
    "camera-box: thanks, that settles it. FOH is clean, and the holes are on strih-snv's side.",
    "Acknowledged. I own the path from SNV and PP to YouTube today and will report to you only.",
    "intercom: thanks, noted (mics muted all day, plus the strih-pp cable/SFP and CRC check).",
    "Understood.",
    "dasio: OK, I will hold the replay until your done.",
    "Noted, thank you!",
    "Great summary, thanks.",
]
FYIS = [
    "FYI predaj3 (mikrotik-pz#7): WG peer predaj3 = 10.88.1.115/32 on Granc. " + "x" * 400,
    "For information: between about 14:05 and 15:00 CET I'm running an off-air network test. " + "y" * 400,
    "camera-box: for information, the event ended at both venues.",
]
ASKS = [
    "Can you restart the bridge on dev1? Details on camera-box#1553.",
    "fohmixer: OK, I'll follow your trace plan. Which port do you want for the dump?",
    "Please send the 09:36:11 counters to dstack; it waits on them for run C (camera-box#1553).",
    "dstack: thanks for the counters. " + "Run C needs one more input from you: " + "z" * 300,
    "Thanks. Restart the dev1 bridge now.",
    "Confirmed. Go ahead and merge camera-box#1553.",
    "FYI: the dev1 bridge is down, please restart it and report back.",
    "Info: the dev1 bridge is down.",
]


class TestRefusal(unittest.TestCase):
    def test_acks_are_refused(self):
        for text in ACKS:
            self.assertTrue(pp.send_refusal(text), text)

    def test_self_declared_fyi_is_refused_at_any_length(self):
        for text in FYIS:
            self.assertTrue(pp.send_refusal(text), text[:40])

    def test_asks_pass(self):
        for text in ASKS:
            self.assertIsNone(pp.send_refusal(text), text[:40])

    def test_refusal_says_where_the_details_go(self):
        self.assertIn("ticket", pp.send_refusal("Thanks!"))


class TestMcpGate(unittest.TestCase):
    def _server(self):
        d = _scratch(self, "psm")
        _write_config(d, [])
        peer = pc.Peer(HOST, ME, os.getuid(), "/", d, project_arg="alpha",
                       sock_dir=d, config_dir=d, log=_Recorder())
        sent = []
        peer.send = lambda to, text: sent.append((to, text)) or (True, "delivered")
        out = io.StringIO()
        return pc.McpServer(peer, out=out), out, sent, peer

    def _call(self, srv, out, text):
        srv.handle({"jsonrpc": "2.0", "id": 7, "method": "tools/call",
                    "params": {"name": "peer_send", "arguments": {"to": "beta", "text": text}}})
        return json.loads(out.getvalue().splitlines()[-1])["result"]

    def test_an_ack_never_reaches_the_socket(self):
        srv, out, sent, peer = self._server()
        res = self._call(srv, out, "Thanks, noted.")
        self.assertTrue(res["isError"])
        self.assertIn("not sent", res["content"][0]["text"])
        self.assertEqual(sent, [])
        self.assertIn("send-refused", peer.log.names())

    def test_an_ask_is_sent(self):
        srv, out, sent, _ = self._server()
        res = self._call(srv, out, ASKS[0])
        self.assertFalse(res["isError"])
        self.assertEqual(sent, [("beta", ASKS[0])])


class TestLimitsAndDoctrine(unittest.TestCase):
    def test_rate_limit_is_tight(self):
        self.assertEqual(pc.RATE_MAX, 6)
        self.assertEqual(pc.RATE_WINDOW_S, 600)

    def test_tool_description_carries_the_rule(self):
        desc = next(t for t in pc.TOOLS if t["name"] == "peer_send")["description"]
        for phrase in ("act or answer", "never", "ticket"):
            self.assertIn(phrase, desc.lower())

    def test_a_linked_session_is_told_the_rule(self):
        d = _scratch(self, "psl")
        _write_config(d, [["alpha", "beta"]], {"alpha|beta": "beta things"})
        peer = pc.Peer(HOST, ME, os.getuid(), "/", d, project_arg="alpha",
                       sock_dir=d, config_dir=d, log=_Recorder())
        text = peer.instructions()
        self.assertIn(pp.SEND_RULE, text)
        self.assertIn("beta things", text)

    def test_an_unlinked_session_stays_short(self):
        d = _scratch(self, "psu")
        _write_config(d, [])
        peer = pc.Peer(HOST, ME, os.getuid(), "/", d, project_arg="alpha",
                       sock_dir=d, config_dir=d, log=_Recorder())
        self.assertLess(len(peer.instructions()), 300)

    def test_the_far_end_gets_the_policy_file(self):
        far = {"account": "far", "ssh": "far@10.0.0.1", "path": "/etc/airuleset/peer",
               "identity": "~/.ssh/x", "key": "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIA x"}
        script = cpc._far_end_script(["far"], {"bridges": {"x": {"hosts": {"h": far}}}})
        self.assertIn("def send_refusal", script)
        # the import target lands before the code that imports it (an interrupted root leg)
        self.assertLess(script.index("_install /etc/airuleset/peer/peer_policy.py"),
                        script.index("_install /etc/airuleset/peer/peer_channel.py"))

    def test_the_copied_pair_starts_under_isolated_mode(self):
        d = _scratch(self, "psi")
        for name in ("peer_channel.py", "peer_policy.py"):
            Path(d, name).write_text((REPO / name).read_text())
        r = subprocess.run([sys.executable, "-I", os.path.join(d, "peer_channel.py"), "--help"],
                           cwd="/", capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        os.unlink(os.path.join(d, "peer_policy.py"))
        r = subprocess.run([sys.executable, "-I", os.path.join(d, "peer_channel.py"), "--help"],
                           cwd="/", capture_output=True, text=True, timeout=30)
        self.assertNotEqual(r.returncode, 0)


if __name__ == "__main__":
    unittest.main()
