"""#1406: a bridged message reads "delivered" only after the HOME accepted it,
and a root-host bridge home gets the links snapshot from the root leg.

Incident 28.11.2026: dasio -> presenter said "delivered" twice while the
presenter home on dev2 refused both messages (its config lacked the new link).
"""
import json
import os
import shutil
import sys
import threading
import time
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "tests"))

import cli_peer_channel as cpc  # noqa: E402
import peer_channel as pc  # noqa: E402
import peer_home as ph  # noqa: E402
from test_host_grants_peer_bridge_1282 import _Child  # noqa: E402
from test_peer_channel_1266 import HOST, ME, _Env, _Recorder, _scratch  # noqa: E402

SPEC = {"account": ME, "home": "dev2", "path": "~/devel/home",
        "hosts": {HOST: {"account": ME, "ssh": "u@h", "identity": "~/k", "path": "~/x"}}}


def _wait(cond, n=300):
    for _ in range(n):
        if cond():
            return True
        time.sleep(0.01)
    return cond()


class _Bridge(_Env):
    LINKS = [["alpha", "beta"], ["alpha", "home"]]

    def setUp(self):
        super().setUp()
        doc = json.loads(Path(self.cfg, pc.LINKS_FILE).read_text())
        doc["bridges"] = {"home": SPEC}
        Path(self.cfg, pc.LINKS_FILE).write_text(json.dumps(doc))
        # The HOME reads its own config dir, as on dev2 (#1406 root cause).
        self.home_cfg = _scratch(self, "pch")
        for f in (pc.LINKS_FILE, pc.REGISTRY_FILE):
            shutil.copy(os.path.join(self.cfg, f), self.home_cfg)
        p = mock.patch.object(pc, "active_config_dir", return_value=self.home_cfg)
        p.start()
        self.addCleanup(p.stop)
        self.far = pc.Peer(HOST, ME, os.getuid(), "/", self.home, project_arg="home",
                           sock_dir=self.sock, config_dir=self.cfg, log=_Recorder(), armed=True)
        self.addCleanup(self.far.close)

    def drop_home_link(self):
        doc = json.loads(Path(self.home_cfg, pc.LINKS_FILE).read_text())
        doc["hosts"][HOST]["links"] = [["alpha", "beta"]]
        Path(self.home_cfg, pc.LINKS_FILE).write_text(json.dumps(doc))

    def start_home(self):
        seen = []
        home = ph.BridgeHome("home", SPEC, self.home, True, log=_Recorder(),
                             spawn=lambda *a, **k: _Child(self.far), retry_s=60)
        home.notify = lambda text, meta: seen.append((text, meta))
        home.start_listener()
        self.addCleanup(home.close)
        self.assertTrue(_wait(lambda: self.far.listener is not None and home.children))
        return home, seen


class TestTwoFarEnds(_Bridge):
    """#1501: airuleset has a far end on dev1 and on subdev. The answer about a
    project comes from the box where it is linked, never from the other one."""

    def test_the_reason_comes_from_the_box_of_the_link(self):
        asked = []
        spec = dict(SPEC, hosts=dict(SPEC["hosts"], zz=SPEC["hosts"][HOST]))
        home = ph.BridgeHome("home", spec, self.home, True, log=_Recorder())
        home._call = lambda host, req: asked.append(host) or (
            (False, "no live session") if host == HOST else (False, "not linked"))
        self.assertEqual(home.send("alpha", "x"), (False, "no live session"))
        self.assertEqual(asked, [HOST])
        self.assertEqual(home.send("stranger", "x")[0], False)     # no link: every box is asked
        self.assertEqual(asked[1:], sorted([HOST, "zz"]))


class TestDeliveryAck(_Bridge):
    def test_a_home_refusal_reaches_the_sender(self):
        self.drop_home_link()
        _, seen = self.start_home()
        ok, text = self.peer("alpha").send("home", "request")
        self.assertFalse(ok, text)
        self.assertIn("refused by home", text)
        self.assertEqual(seen, [])

    def test_an_accepted_message_reads_delivered(self):
        _, seen = self.start_home()
        ok, text = self.peer("alpha").send("home", "request")
        self.assertTrue(ok, text)
        self.assertEqual(seen, [("request", {"from": "alpha"})])


class TestHomeCrash(_Bridge):
    def test_a_crash_in_the_home_refuses_and_keeps_the_bridge(self):
        home, seen = self.start_home()
        good = Path(self.home_cfg, pc.LINKS_FILE).read_text()
        Path(self.home_cfg, pc.LINKS_FILE).write_text("{not json")
        ok, text = self.peer("alpha").send("home", "first")
        self.assertFalse(ok, text)
        self.assertIn("refused by home", text)
        Path(self.home_cfg, pc.LINKS_FILE).write_text(good)
        ok, text = self.peer("alpha").send("home", "second")
        self.assertTrue(ok, text)
        self.assertEqual([t for t, _ in seen], ["second"])


class TestFarEndAgainstARawHome(_Env):
    """The far end alone, its home simulated by raw pipes."""
    LINKS = [["alpha", "home"]]

    def setUp(self):
        super().setUp()
        doc = json.loads(Path(self.cfg, pc.LINKS_FILE).read_text())
        doc["bridges"] = {"home": SPEC}       # the far end resolves "home" from it
        Path(self.cfg, pc.LINKS_FILE).write_text(json.dumps(doc))

    def far_end(self, hello, ack_s=0.3, hello_s=0.2, hello_after=None):
        far = pc.Peer(HOST, ME, os.getuid(), "/", self.home, project_arg="home",
                      sock_dir=self.sock, config_dir=self.cfg, log=_Recorder(), armed=True)
        self.addCleanup(far.close)
        r_in, w_in = os.pipe()
        r_out, w_out = os.pipe()
        home_w, inp = os.fdopen(w_in, "w", buffering=1), os.fdopen(r_in)
        if hello:
            home_w.write(json.dumps({"op": "hello", "ack": 1}) + "\n")
        if hello_after is not None:      # a hello that lands after the listener is up
            threading.Timer(hello_after, lambda: home_w.write(
                json.dumps({"op": "hello", "ack": 1}) + "\n")).start()
        out = os.fdopen(w_out, "w", buffering=1)
        lines = []

        def drain():
            with os.fdopen(r_out) as f:
                for line in f:
                    lines.append(json.loads(line))
        threading.Thread(target=drain, daemon=True).start()
        bridge = threading.Thread(target=pc.run_bridge, args=(far,),
                                  kwargs={"inp": inp, "out": out, "abort": lambda: None,
                                          "ack_s": ack_s, "hello_s": hello_s}, daemon=True)
        bridge.start()

        def end():      # nothing of it is left to warn in a later test
            home_w.close()
            bridge.join(5)
            inp.close()
            out.close()
        self.addCleanup(end)
        self.assertTrue(_wait(lambda: far.listener is not None))
        return far, lines

    def test_an_old_home_without_hello_is_not_kept_waiting(self):
        _, lines = self.far_end(hello=False)
        time.sleep(0.25)       # past the far end's hello grace (review round 1)
        began = time.monotonic()
        ok, text = self.peer("alpha").send("home", "x")
        self.assertTrue(ok, text)
        self.assertLess(time.monotonic() - began, 0.25)
        self.assertTrue(_wait(lambda: any(m.get("t") == "msg" for m in lines)))

    def test_a_new_home_that_never_acks_is_not_delivered(self):
        _, lines = self.far_end(hello=True)
        time.sleep(0.05)       # the hello line is read before the send
        ok, text = self.peer("alpha").send("home", "x")
        self.assertFalse(ok, text)
        self.assertIn("home did not confirm", text)
        self.assertIn("outcome unknown", text)     # a timeout is no refusal (review)

    def test_a_hello_after_the_listener_still_gates_the_first_message(self):
        # review round 1: the listener is up before the stdin loop reads the hello
        self.far_end(hello=False, hello_s=1.0, hello_after=0.1)
        ok, text = self.peer("alpha").send("home", "x")
        self.assertFalse(ok, text)
        self.assertIn("home did not confirm", text)


class TestHomeScriptSnapshot(_Env):
    def test_the_controller_self_apply_sends_the_script_on_stdin(self):
        # review: one argv string is capped at 128 KiB; the root leg moved to stdin in #1334
        doc = {"bridges": {"x": {"account": ME, "home": cpc.CONTROLLER_HOME}}}
        run = mock.Mock(return_value=mock.Mock(returncode=0, stdout="peer-channel-home: ok", stderr=""))
        with mock.patch.object(cpc, "this_host", return_value=cpc.CONTROLLER_HOME):
            cpc.apply_home_policy(run, doc)
        self.assertEqual(run.call_args[0][0], ["sudo", "-n", "bash", "-s"])
        self.assertIn(cpc.SNAPSHOT_LINKS, run.call_args[1]["input"])

    def test_a_corrupt_snapshot_reads_as_differing(self):
        d = _scratch(self, "pcn")
        for f in (pc.LINKS_FILE, pc.REGISTRY_FILE):
            Path(d, f).write_text("{not json")
        with mock.patch.object(cpc, "SNAPSHOT_DIR", d):
            self.assertTrue(cpc._snapshot_differs(cpc.load_links(), cpc.load_registry()))

    def test_the_home_script_writes_the_links_snapshot(self):
        doc = cpc.load_links()
        reg = cpc.load_registry()
        script = cpc.render_home_script((), doc, registry=reg)
        self.assertIn(cpc.SNAPSHOT_LINKS, script)
        self.assertIn(cpc.SNAPSHOT_REGISTRY, script)
        self.assertIn(json.dumps(doc, ensure_ascii=False, indent=2), script)
