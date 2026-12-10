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


class TestSshDeclaration(unittest.TestCase):
    def test_validator_accepts_ssh_shape(self):
        self.assertEqual(cli_fleet.validate_health_probes([DEV1]), [])

    def test_validator_rejects_bad_ssh(self):
        for bad in ({"name": "x", "ssh": "dev1"},
                    {"name": "x", "ssh": "100.104.8.125:99999"},
                    {"name": "x", "ssh": "100.104.8.125:22", "url": "http://a/", "path": ".ai"}):
            self.assertTrue(cli_fleet.validate_health_probes([bad]), bad)

    def test_dev2_declares_the_dev1_probe(self):
        probes = cli_fleet.box_health_probes("newlevel", hostname="dev2")
        dev1 = [p for p in probes if p.get("name") == "dev1"]
        self.assertEqual(len(dev1), 1)
        self.assertEqual(dev1[0]["ssh"], "100.104.8.125:22")
        self.assertEqual(cli_fleet.validate_health_probes(probes), [])


if __name__ == "__main__":
    unittest.main()
