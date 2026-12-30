"""#1633: `publish-app` opens the way to a new page only when the login of Cloudflare answers at its name."""
import argparse
import contextlib
import io
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import cli_publish_app as pa  # noqa: E402
import cli_published_apps as table  # noqa: E402
from test_publish_app_1370 import APPS, TUN, FakeCF, _app, _clients  # noqa: E402


HOST = "newapp.newlevel.media"
GATE = (302, "https://church.cloudflareaccess.com/cdn-cgi/access/login/newapp.newlevel.media?x=1")
PUBLIC = sorted(table.PUBLIC_APPS)[0]
RULE, LAST = {"hostname": HOST, "service": "https://127.0.0.1:443"}, {"service": "http_status:404"}
NAME = {"CNAME": {"id": "c", "content": TUN + ".cfargotunnel.com"}}


class Clock:
    """`time`, but nobody waits."""

    def __init__(self):
        self.now = 1000.0

    def sleep(self, seconds):
        self.now += seconds

    def monotonic(self):
        return self.now


def publish(host, fake, **kw):
    access, tunnel, dns = _clients(fake)
    out, fake.clock = io.StringIO(), kw.pop("clock", None) or Clock()
    rc = pa.publish(host, TUN, "https://127.0.0.1:443", access_client=access, tunnel_client=tunnel, dns_client=dns, out=out,
                    **{"login": lambda h: fake.order.append("login") or True, "clock": fake.clock, **kw})
    return rc, out.getvalue()


def ways(fake):
    """How often the tunnel was written."""
    return sum("cfd_tunnel" in p for _m, p, _b in fake.writes)


class TestLoginFirst(unittest.TestCase):

    def test_the_login_is_asked_after_the_name_is_there_and_before_the_way_opens(self):
        fake = FakeCF(APPS)
        rc, log = publish("newapp.newlevel.media", fake, dry_run=False)
        self.assertEqual(rc, 0, log)
        written = [fake.order.index("login"), max(i for i, k in enumerate(fake.order) if k == "dns")]
        self.assertGreater(written[0], written[1])
        self.assertEqual(fake.order[-1], "ingress")
        self.assertIn("cfd_tunnel", fake.writes[-1][1])

    def test_the_way_stays_shut_while_the_login_does_not_answer(self):
        """#1633: some 20 s after the publish the new name answered without a login."""
        fake = FakeCF(APPS)
        rc, log = publish("newapp.newlevel.media", fake, dry_run=False, login=lambda h: False)
        self.assertEqual(rc, 1, log)
        self.assertEqual(ways(fake), 0)
        self.assertIn("the way to the app stays shut", log)
        self.assertGreaterEqual(fake.clock.now - 1000, 80)

    def test_the_wait_is_measured_and_fits_into_one_command_of_claude(self):
        """An answer may take long too, and a command of Claude Code is cut off after 120 s."""
        fake, clock = FakeCF(APPS), Clock()
        rc, log = publish(HOST, fake, dry_run=False, clock=clock, login=lambda h: clock.sleep(12))
        self.assertEqual(rc, 1, log)
        self.assertLess(clock.now - 1000, 115)

    def test_the_log_says_that_it_waits_before_it_does(self):
        out, seen = io.StringIO(), []
        out.flush = lambda: seen.append(out.getvalue())
        access, tunnel, dns = _clients(FakeCF(APPS))
        pa.publish(HOST, TUN, "https://127.0.0.1:443", access_client=access, tunnel_client=tunnel, dns_client=dns, out=out,
                   dry_run=False, clock=Clock(), login=lambda h: seen.append("asked") or True)
        self.assertIn("[wait] login", seen[0])
        self.assertIn("dns: CNAME", seen[0])

    def test_the_login_has_to_answer_several_times_in_a_row(self):
        fake, said = FakeCF(APPS), [True, True, False, False] + [True] * 40
        asked = []
        rc, log = publish("newapp.newlevel.media", fake, dry_run=False,
                          login=lambda h: asked.append(h) or said[len(asked) - 1])
        self.assertEqual(rc, 0, log)
        self.assertEqual(asked, ["newapp.newlevel.media"] * (4 + pa.LOGIN_IN_A_ROW))
        self.assertGreaterEqual(pa.LOGIN_IN_A_ROW, 3)

    def test_a_change_of_the_tunnel_during_the_wait_is_kept(self):
        """The write replaces the whole config."""
        fake = FakeCF(APPS)

        def login(host):
            fake.config = {"ingress": [{"hostname": "meanwhile.newlevel.media", "service": "http://m"},
                                       {"service": "http_status:404"}]}
            return True
        rc, log = publish("newapp.newlevel.media", fake, dry_run=False, login=login)
        self.assertEqual(rc, 0, log)
        self.assertEqual([r.get("hostname") for r in fake.writes[-1][2]["config"]["ingress"]],
                         ["meanwhile.newlevel.media", "newapp.newlevel.media", None])

    def test_the_plan_does_not_ask_but_names_the_wait(self):
        fake = FakeCF(APPS)
        rc, log = publish(HOST, fake, dry_run=True)
        self.assertEqual(rc, 0, log)
        self.assertNotIn("login", fake.order)
        self.assertIn("[would] login: wait", log)

    def test_an_app_that_is_there_has_to_show_its_login_too(self):
        """Its Access app may be gone and made anew by this very run, or let everybody in."""
        for apps in (APPS, APPS + [_app(HOST)]):
            for answers, want in ((True, 0), (False, 1)):
                fake = FakeCF(apps, ingress=[RULE, LAST], records=NAME)
                rc, log = publish(HOST, fake, dry_run=False, login=lambda h: answers)
                self.assertEqual(rc, want, log)
                self.assertEqual("OPEN" in log, not answers, log)

    def test_no_name_for_a_way_that_is_open_already(self):
        """The name would open it before its login."""
        for dry in (True, False):
            fake = FakeCF(APPS, ingress=[RULE, LAST])
            rc, log = publish(HOST, fake, dry_run=dry)
            self.assertEqual(rc, 1, log)
            self.assertFalse(any(p.startswith("/zones") for _m, p, _b in fake.writes))
            self.assertIn("take the rule out", log)
        fake = FakeCF(APPS, ingress=[dict(RULE, hostname=PUBLIC), LAST])
        rc, log = publish(PUBLIC, fake, dry_run=False, public=True)
        self.assertEqual(rc, 0, log)

    def test_a_tunnel_that_answers_every_name_is_refused(self):
        for ingress in ([{"service": "http://localhost:8080"}], [{"hostname": "*.newlevel.media", "service": "http://a"}, LAST]):
            fake = FakeCF(APPS, ingress=ingress)
            rc, log = publish(HOST, fake, dry_run=False)
            self.assertEqual(rc, 1, log)
            self.assertFalse(any(p.startswith("/zones") for _m, p, _b in fake.writes))
            self.assertIn("every name", log)

    def test_a_broken_connection_is_a_message(self):
        fake = FakeCF(APPS)

        def broken(method, path, body):
            if method == "PUT":
                raise OSError("timed out")
            return fake(method, path, body)
        access, tunnel, dns = _clients(fake)
        tunnel._transport = broken
        out = io.StringIO()
        rc = pa.publish(HOST, TUN, "https://127.0.0.1:443", access_client=access, tunnel_client=tunnel, dns_client=dns, out=out,
                        dry_run=False, clock=Clock(), login=lambda h: True)
        self.assertEqual(rc, 1)
        self.assertIn("run it again", out.getvalue())

    def test_a_public_app_has_no_login_to_wait_for(self):
        fake = FakeCF(APPS)
        rc, log = publish(PUBLIC, fake, dry_run=False, public=True)
        self.assertEqual(rc, 0, log)
        self.assertNotIn("login", fake.order)
        self.assertTrue(any("cfd_tunnel" in p for _m, p, _b in fake.writes))

    def test_what_counts_as_the_login(self):
        """At every address of the name; anything else is no login yet."""
        for answers, want in (({"a": GATE, "b": GATE}, True), ({"a": GATE, "b": (502, "")}, False),
                              ({"a": (200, "")}, False), ({"a": (200, GATE[1])}, False), ({"a": (302, "https://elsewhere.example/login")}, False),
                              ({"a": (302, "https://evil.example/?x=.cloudflareaccess.com/")}, False),
                              ({"a": OSError("no way")}, False), ({}, False)):
            def ask(address, host):
                if isinstance(answers[address], Exception):
                    raise answers[address]
                return answers[address]
            with mock.patch.object(pa, "_edges", lambda: sorted(answers)), mock.patch.object(pa, "_ask", ask):
                self.assertIs(pa.login_answers(HOST), want, answers)

    def test_it_is_asked_at_cloudflare_itself(self):
        """Not by the new name: a resolver that is asked too early remembers for long that there is none."""
        asked = []

        def connect(address, timeout):
            asked.append(address)
            raise OSError("no")
        found = [(2, 1, 6, "", ("192.0.2.1", 443)), (2, 1, 6, "", ("192.0.2.2", 443)), (2, 1, 6, "", ("192.0.2.1", 443))]
        with mock.patch.object(pa.socket, "getaddrinfo", return_value=found) as names, \
                mock.patch.object(pa.socket, "create_connection", connect):
            self.assertEqual(pa._edges(), ["192.0.2.1", "192.0.2.2"])
            self.assertIs(pa.login_answers(HOST), False)
        self.assertEqual(asked, [("192.0.2.1", 443)])
        self.assertNotIn(HOST, str(names.call_args_list))

    def test_the_command_itself_asks_the_login(self):
        for answer, want in ((GATE, 1), ((502, ""), 0)):
            fake = FakeCF(APPS)
            args = argparse.Namespace(host=HOST, tunnel=TUN, origin="https://127.0.0.1:443", apply=True, _clients=_clients(fake),
                                      _is_worktree_fn=lambda: False, _people_file="/nonexistent/people.json")
            with mock.patch.object(pa, "_edges", lambda: ["192.0.2.1"]), mock.patch.object(pa, "_ask", lambda a, h: answer), \
                    mock.patch.object(pa, "time", Clock()), contextlib.redirect_stdout(io.StringIO()) as out:
                pa.cmd_publish_app(args)
            self.assertEqual(ways(fake), want, out.getvalue())


if __name__ == "__main__":
    unittest.main()
