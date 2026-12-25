"""#1573: a file-drop port is the account's own only while its own file-drop answers there.

dev1, 25.12.2026: astack and wstack were installed at the same moment, both found 8829 free and wrote it down.
wstack got five of the six addresses, astack one, and astack's public links led into wstack. Every later
install kept the port ("my unit says so") and called the service live, because somebody answered.
"""
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

import cli_account_verify  # noqa: E402
import cli_filedrop_watchdog as fw  # noqa: E402

HOST = "127.0.0.1"


def free_ports(n):
    socks = [socket.socket() for _ in range(n)]
    for s in socks:
        s.bind((HOST, 0))
    ports = [s.getsockname()[1] for s in socks]
    for s in socks:
        s.close()
    return ports


class Case(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.port_file = self.home / "filedrop.port"
        for name, value in (("FILEDROP_PORT_FILE", self.port_file),
                            ("filedrop_persisted_port", lambda: int(self.port_file.read_text())
                             if self.port_file.exists() else None)):
            p = mock.patch.object(fw, name, value)
            p.start()
            self.addCleanup(p.stop)
        env = mock.patch.dict(os.environ)
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("FILEDROP_PORT", None)

    def serve(self, port, uid):
        """A real file-drop on `port`, of the account `uid`."""
        code = ("import os, sys; os.getuid = lambda: %d; sys.path.insert(0, %r); "
                "from filedrop.server import make_server; make_server(%r, %d, %r).serve_forever()"
                % (uid, str(REPO), HOST, port, str(self.home)))
        p = subprocess.Popen([sys.executable, "-c", code], stderr=subprocess.DEVNULL)
        self.addCleanup(p.wait)
        self.addCleanup(p.kill)
        for _ in range(100):
            with socket.socket() as s:
                if s.connect_ex((HOST, port)) == 0:
                    return p
            time.sleep(0.05)
        self.fail("the file-drop did not start")

    def unit_says(self, port):
        return mock.patch.object(fw, "_run_systemctl", lambda a: {
            "is-active": (0, "active\n", ""),
            "show": (0, "Environment=FILEDROP_HOST=x FILEDROP_PORT=%d\n" % port, "")}.get(a[0], (0, "", "")))


class TheChoice(Case):
    def test_a_port_another_account_answers_on_is_given_up(self):
        port = free_ports(1)[0]
        self.serve(port, uid=4242)
        self.port_file.write_text("%d\n" % port)
        with self.unit_says(port), mock.patch.object(fw, "filedrop_default_port_for_uid", lambda: port):
            got = fw._choose_filedrop_port(HOST)
        self.assertNotEqual(got, port)
        self.assertEqual(self.port_file.read_text(), "%d\n" % got)

    def test_the_port_of_the_own_file_drop_stays(self):
        port = free_ports(1)[0]
        self.serve(port, uid=os.getuid())
        self.port_file.write_text("%d\n" % port)
        with self.unit_says(port), mock.patch.object(fw, "filedrop_default_port_for_uid", lambda: 1):
            self.assertEqual(fw._choose_filedrop_port(HOST), port)

    def test_an_own_service_that_does_not_answer_keeps_its_port(self):
        """It hangs or starts just now: no answer is no proof that another one is there."""
        with socket.socket() as s:
            s.bind((HOST, 0))
            port = s.getsockname()[1]
            with self.unit_says(port), mock.patch.object(fw, "filedrop_default_port_for_uid", lambda: port):
                self.assertEqual(fw._choose_filedrop_port(HOST), port)


class TheInstall(Case):
    def install(self, on_restart, ports):
        units, chosen = [], iter(ports)
        dest = self.home / "filedrop.service"

        def systemctl(a):
            if a[0] == "restart":
                units.append(dest.read_text())
                on_restart(len(units))
            return 0, "", ""
        with mock.patch.multiple(
                fw, FILEDROP_DIR=self.home / "drop", FILEDROP_SERVICE_DEST=dest, _run_systemctl=systemctl,
                _choose_filedrop_port=lambda ip: next(chosen), filedrop_host_ip=lambda: HOST,
                filedrop_bind_ips=lambda: [HOST]), \
                mock.patch("subprocess.run"):
            return fw.setup_filedrop_service(), units

    def test_the_one_that_lost_the_race_picks_again(self):
        taken, free = free_ports(2)
        self.serve(taken, uid=4242)
        ok, units = self.install(lambda n: n == 2 and self.serve(free, uid=os.getuid()), [taken, free])
        self.assertTrue(ok)
        self.assertEqual([("FILEDROP_PORT=%d" % p) in u for p, u in zip((taken, free), units)], [True, True])

    def test_the_winner_that_starts_a_moment_later_is_seen_too(self):
        taken, free = free_ports(2)
        late = threading.Timer(0.4, self.serve, (taken, 4242))
        self.addCleanup(late.join)
        ok, units = self.install(lambda n: late.start() if n == 1 else self.serve(free, uid=os.getuid()), [taken, free])
        self.assertTrue(ok)
        self.assertIn("FILEDROP_PORT=%d" % free, units[-1])

    def test_it_is_not_called_live_when_only_others_answer(self):
        taken = free_ports(1)[0]
        self.serve(taken, uid=4242)
        ok, units = self.install(lambda n: None, [taken] * 9)
        self.assertFalse(ok)
        self.assertLessEqual(len(units), 4)


class TheAccountCheck(unittest.TestCase):
    def check(self, ports):
        import cli_drop_golive as golive
        import cli_drop_lanes as lanes
        import cli_drop_gateway as gateway
        lane = gateway.DROP_LANES[("dev1", "astack")]
        state = {"drop": {"marker_host": [lane.host], "marker_port": [str(lane.port)], "filedrop": ["active"]}}
        with mock.patch.object(golive, "read_golive_live_hosts", lambda: {lane.host}), \
                mock.patch.object(lanes, "read_drop_lanes_cache", lambda: ports), \
                mock.patch.object(cli_account_verify, "_one", lambda s, a, b: s[a][b][0]):
            return cli_account_verify._check_drop("astack", state)

    def test_two_accounts_with_one_port_are_a_fault(self):
        ok, why = self.check({"dev1/astack": 8829, "dev1/wstack": 8829, "dev2/newlevel": 8829})
        self.assertFalse(ok)
        self.assertIn("wstack", why)
        self.assertNotIn("newlevel", why)

    def test_the_same_port_on_another_box_is_none(self):
        self.assertTrue(self.check({"dev1/astack": 8829, "dev1/wstack": 8950, "dev2/newlevel": 8829})[0])


if __name__ == "__main__":
    unittest.main()
