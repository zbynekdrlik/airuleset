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

    def serve(self, port, uid, host=HOST):
        """A real file-drop on `port`, of the account `uid`."""
        code = ("import os, sys; os.getuid = lambda: %d; sys.path.insert(0, %r); "
                "from filedrop.server import make_server; make_server(%r, %d, %r).serve_forever()"
                % (uid, str(REPO), host, port, str(self.home)))
        p = subprocess.Popen([sys.executable, "-c", code], stderr=subprocess.DEVNULL)
        self.addCleanup(p.wait)
        self.addCleanup(p.kill)
        for _ in range(100):
            with socket.socket() as s:
                if s.connect_ex((host, port)) == 0:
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

    def test_a_port_taken_on_one_of_the_other_addresses_is_not_chosen(self):
        port = free_ports(1)[0]
        self.serve(port, uid=4242, host="127.0.0.3")
        with mock.patch.object(fw, "_run_systemctl", lambda a: (3, "", "")), \
                mock.patch.object(fw, "filedrop_bind_ips", lambda: [HOST, "127.0.0.3", "192.0.2.1"]), \
                mock.patch.object(fw, "filedrop_default_port_for_uid", lambda: port):
            got = fw._choose_filedrop_port(HOST)     # 192.0.2.1 is not ours at all: no reason to refuse a port
        self.assertNotEqual(got, port)
        self.assertLessEqual(got, port + 10)

    def test_with_all_the_near_ports_taken_it_looks_above_every_range_of_ours(self):
        import cli_drop_gateway
        near = range(20000, 20011)
        with mock.patch.object(fw, "_run_systemctl", lambda a: (3, "", "")), \
                mock.patch.object(fw, "filedrop_default_port_for_uid", lambda: near[0]), \
                mock.patch.object(fw, "_filedrop_port_bindable", lambda ip, p: p not in near):
            got = fw._choose_filedrop_port(HOST)
        self.assertGreater(got, cli_drop_gateway.DROP_PORT_MAX)
        self.assertEqual(self.port_file.read_text(), "%d\n" % got)

    def test_an_own_service_that_does_not_answer_keeps_its_port(self):
        """It hangs or starts just now: no answer is no proof that another one is there."""
        with socket.socket() as s:
            s.bind((HOST, 0))
            port = s.getsockname()[1]
            with self.unit_says(port), mock.patch.object(fw, "filedrop_default_port_for_uid", lambda: port):
                self.assertEqual(fw._choose_filedrop_port(HOST), port)


class TheInstall(Case):
    def install(self, on_restart, ports, addresses=(HOST,)):
        units, chosen, self.calls = [], iter(ports), []
        dest = self.home / "filedrop.service"

        def systemctl(a):
            self.calls.append(a[0])
            if a[0] == "restart":
                units.append(dest.read_text())
                on_restart(len(units))
            return 0, "", ""
        with mock.patch.multiple(
                fw, FILEDROP_DIR=self.home / "drop", FILEDROP_SERVICE_DEST=dest, _run_systemctl=systemctl,
                _choose_filedrop_port=lambda ip: next(chosen), filedrop_host_ip=lambda: HOST,
                filedrop_bind_ips=lambda: list(addresses),
                _wait_filedrop_live=lambda url, _wait=fw._wait_filedrop_live: _wait(url, 100, 0.2)), \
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

    def test_no_start_is_refused_for_the_ones_before_it(self):
        """systemd allows 5 starts in 60 s and then leaves the service failed on a free port."""
        taken = free_ports(1)[0]
        self.serve(taken, uid=4242)
        self.install(lambda n: None, [taken] * 9)
        starts = [c for c in self.calls if c in ("reset-failed", "enable", "restart")]
        self.assertEqual(starts, ["reset-failed", "enable", "restart"] * (len(starts) // 3))

    def test_an_answer_without_our_id_is_not_our_service(self):
        port = free_ports(1)[0]
        p = subprocess.Popen([sys.executable, "-m", "http.server", str(port), "--bind", HOST],
                             cwd=self.home, stderr=subprocess.DEVNULL, stdout=subprocess.DEVNULL)
        self.addCleanup(p.wait)
        self.addCleanup(p.kill)
        self.assertFalse(self.install(lambda n: None, [port])[0])

    def test_who_won_gets_the_other_addresses_when_they_are_free_again(self):
        port, second = free_ports(1)[0], "127.0.0.3"
        loser = self.serve(port, uid=4242, host=second)
        threading.Timer(1, loser.kill).start()     # it moves off, as its own install makes it do
        self.serve(port, uid=os.getuid())
        ok, units = self.install(lambda n: n == 2 and self.serve(port, uid=os.getuid(), host=second), [port],
                                 addresses=(HOST, second))
        self.assertEqual((ok, len(units)), (True, 2))


class TheLiveCheck(Case):
    def test_a_proxy_in_the_environment_is_not_asked_about_this_box(self):
        port, dead = free_ports(2)
        self.serve(port, uid=os.getuid())
        os.environ.update(http_proxy="http://%s:%d" % (HOST, dead), no_proxy="")
        with mock.patch("urllib.request._opener", None):     # it keeps the proxies of its first use
            self.assertTrue(fw._filedrop_is_live("http://%s:%d/" % (HOST, port)))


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
        self.assertIn("run push", why)     # an install there alone does not lead the public address to the new port
        self.assertNotIn("newlevel", why)

    def test_the_same_port_on_another_box_is_none(self):
        self.assertTrue(self.check({"dev1/astack": 8829, "dev1/wstack": 8950, "dev2/newlevel": 8829})[0])


if __name__ == "__main__":
    unittest.main()
