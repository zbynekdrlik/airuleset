"""#1391: dev1 freezes; when the hw-watchdog reboot does not bring it back, nobody
is told. Job 47 gains an ``ssh`` probe kind (TCP connect + SSH banner), declared on
dev2 for dev1. The socket seam is injected; no test touches the network."""
import errno
import socket
import unittest

import cli_fleet
import notify
import watchdog.healthz_probe as hp

NOW = 1796900000.0
DEV1 = {"name": "dev1", "ssh": "100.104.8.125:22", "owner": "zbynek"}
DEV1_LIVE = {"name": "dev1", "ssh": "100.104.8.125:22,10.77.9.195:22", "owner": "zbynek",
             "down_samples": 4}


class Recorder:
    def __init__(self):
        self.calls = []

    def __call__(self, body, owner=None, dedup_key=None, dry_run=False, **kw):
        self.calls.append({"body": body, "owner": owner, "dedup_key": dedup_key})
        return "sent"


def banner(text=b"SSH-2.0-OpenSSH_9.6p1 Ubuntu-3ubuntu13\r\n"):
    return lambda host, port, timeout: text


def raising(exc):
    def f(host, port, timeout):
        raise exc
    return f


def no_fetch(url, timeout=None):
    raise AssertionError("an ssh probe must not do an HTTP fetch")


class TestSshVerdicts(unittest.TestCase):
    def run_once(self, probe_fn, state=None, now=NOW):
        state = {} if state is None else state
        send = Recorder()
        logs = hp.healthz_probe_job(now, state, [DEV1], fetch=no_fetch, send_fn=send,
                                    ssh_probe=probe_fn)
        return logs, send, state

    def test_banner_is_up(self):
        logs, send, _ = self.run_once(banner())
        self.assertIn("dev1 -> ok", logs[0])
        self.assertEqual(send.calls, [])

    def test_refused_twice_alarms_once_with_host_text(self):
        st = {}
        self.run_once(raising(ConnectionRefusedError()), st)
        _, send, _ = self.run_once(raising(ConnectionRefusedError()), st, NOW + 300)
        self.assertEqual(len(send.calls), 1)
        self.assertIn("dev1", send.calls[0]["body"])
        self.assertIn("nedostupný", send.calls[0]["body"])
        self.assertNotIn("AI", send.calls[0]["body"])
        self.assertTrue(send.calls[0]["dedup_key"].startswith("healthz:dev1:down:"))
        self.assertEqual(send.calls[0]["owner"], "zbynek")
        _, send3, _ = self.run_once(raising(ConnectionRefusedError()), st, NOW + 600)
        self.assertEqual(send3.calls, [])

    def test_timeout_and_silent_box_are_down(self):
        for fn in (raising(socket.timeout()), banner(b"")):
            st = {}
            self.run_once(fn, st)
            _, send, _ = self.run_once(fn, st, NOW + 300)
            self.assertEqual(len(send.calls), 1, fn)

    def test_prober_without_network_is_unmeasurable(self):
        st = {}
        for k in range(3):
            logs, send, _ = self.run_once(
                raising(OSError(errno.ENETUNREACH, "Network is unreachable")), st,
                NOW + 300 * k)
            self.assertIn("unmeasurable", logs[0])
            self.assertEqual(send.calls, [])

    def test_recovery_line(self):
        st = {}
        self.run_once(raising(ConnectionRefusedError()), st)
        self.run_once(raising(ConnectionRefusedError()), st, NOW + 300)
        _, send, _ = self.run_once(banner(), st, NOW + 600)
        self.assertEqual(len(send.calls), 1)
        self.assertIn("opäť dostupný", send.calls[0]["body"])
        self.assertTrue(send.calls[0]["dedup_key"].startswith("healthz:dev1:recovery:"))

    def test_alarm_key_reaches_the_owner(self):
        self.assertTrue(notify.OWNER_PING_ALLOW["zbynek"].search("healthz:dev1:down:1"))


class TestReviewRound1(unittest.TestCase):
    """Review round 1: one alarm per outage, recovery inside the reboot window is
    silent, a second path guards against the prober's own tailnet, bounded time."""

    def run_once(self, probe_fn, state, now, probe=DEV1_LIVE):
        send = Recorder()
        logs = hp.healthz_probe_job(now, state, [probe], fetch=no_fetch, send_fn=send,
                                    ssh_probe=probe_fn)
        return logs, send

    def test_changing_error_class_alarms_once(self):
        st, sent = {}, 0
        errs = [socket.timeout(), ConnectionResetError(), socket.timeout(),
                ConnectionResetError(), OSError(errno.EHOSTUNREACH, "x"), socket.timeout()]
        for k, e in enumerate(errs):
            _, send = self.run_once(raising(e), st, NOW + 300 * k, DEV1)
            sent += len(send.calls)
        self.assertEqual(sent, 1)

    def test_down_samples_threshold(self):
        st = {}
        for k in range(3):
            _, send = self.run_once(raising(socket.timeout()), st, NOW + 300 * k)
            self.assertEqual(send.calls, [], k)
        _, send = self.run_once(raising(socket.timeout()), st, NOW + 900)
        self.assertEqual(len(send.calls), 1)

    def test_any_path_up_is_up(self):
        def only_lan(host, port, timeout):
            if host.startswith("100."):
                raise socket.timeout()
            return b"SSH-2.0-x"
        logs, send = self.run_once(only_lan, {}, NOW)
        self.assertIn("dev1 -> ok", logs[0])

    def test_non_ssh_reply_is_down(self):
        st = {}
        for k in range(2):
            _, send = self.run_once(banner(b"HTTP/1.1 400 Bad Request\r\n"), st,
                                    NOW + 300 * k, DEV1)
        self.assertEqual(len(send.calls), 1)

    def test_real_banner_read_on_loopback(self):
        import threading
        srv = socket.socket()
        srv.bind(("127.0.0.1", 0))
        srv.listen(2)
        self.addCleanup(srv.close)
        port = srv.getsockname()[1]

        def serve():
            c, _ = srv.accept()
            c.sendall(b"SS")          # split banner: the client reads twice
            threading.Event().wait(0.2)
            c.sendall(b"H-2.0-test\r\n")
            c.close()
            c2, _ = srv.accept()      # a silent peer
            threading.Event().wait(2)
            c2.close()
        threading.Thread(target=serve, daemon=True).start()
        self.assertTrue(hp._ssh_banner("127.0.0.1", port, 1.0).startswith(b"SSH-"))
        with self.assertRaises(OSError):
            hp._ssh_banner("127.0.0.1", port, 0.5)

    # review round 2
    def test_bad_down_samples_falls_back_to_two(self):
        for bad in (-1, 0, "abc", True, None):
            st = {}
            probe = dict(DEV1, down_samples=bad)
            self.run_once(raising(socket.timeout()), st, NOW, probe)
            _, send = self.run_once(raising(socket.timeout()), st, NOW + 300, probe)
            self.assertEqual(len(send.calls), 1, bad)

    def test_local_error_on_one_path_is_unmeasurable(self):
        def mixed(host, port, timeout):
            if host.startswith("100."):
                raise OSError(errno.ENETUNREACH, "Network is unreachable")
            raise socket.timeout()
        for k in range(5):
            logs, send = self.run_once(mixed, {}, NOW + 300 * k)
            self.assertIn("unmeasurable", logs[0])
            self.assertEqual(send.calls, [])

    def test_job_budget_covers_the_probes(self):
        import watchdog
        worst = max(hp._FETCH_TIMEOUT_S, 2 * hp.SSH_DEADLINE_S, hp.FILE_TIMEOUT_S)     # side by side
        self.assertGreaterEqual(watchdog._BUDGET_MIN_HEALTHZ_S, worst)


class TestSshDeclaration(unittest.TestCase):
    def test_validator_accepts_ssh_shape(self):
        self.assertEqual(cli_fleet.validate_health_probes([DEV1]), [])

    def test_validator_rejects_bad_ssh(self):
        for bad in ({"name": "x", "ssh": "dev1"},
                    {"name": "x", "ssh": "100.104.8.125:99999"},
                    {"name": "x", "ssh": "100.104.8.125:22", "url": "http://a/", "path": ".ai"},
                    {"name": "x", "ssh": None}, {"name": "x", "ssh": "100.104.8.125:0"},
                    {"name": "x", "ssh": "999.1.1.1:22"}, {"name": "x", "ssh": "1.2.3.4:22\n"},
                    {"name": "x", "ssh": "1.2.3.4:22", "down_samples": 0},
                    {"name": "x", "ssh": "1.2.3.4:22,"},
                    {"name": "x", "url": "http://a/", "path": ".ai", "down_samples": True}):
            self.assertTrue(cli_fleet.validate_health_probes([bad]), bad)

    def test_dev2_declares_the_dev1_probe(self):
        probes = cli_fleet.box_health_probes("newlevel", hostname="dev2")
        dev1 = [p for p in probes if p.get("name") == "dev1"]
        self.assertEqual(len(dev1), 1)
        self.assertEqual(dev1[0]["ssh"], "100.104.8.125:22,10.77.9.195:22")
        self.assertGreaterEqual(dev1[0]["down_samples"], 4)
        self.assertEqual(cli_fleet.validate_health_probes(probes), [])


if __name__ == "__main__":
    unittest.main()
