"""#1633: `publish-app` opens the way to a new page only when the login of Cloudflare answers at its name."""
import io
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import cli_publish_app as pa  # noqa: E402
import cli_published_apps as table  # noqa: E402
from test_publish_app_1370 import APPS, TUN, FakeCF, _app, _clients  # noqa: E402


def publish(host, fake, **kw):
    access, tunnel, dns = _clients(fake)
    out, fake.slept = io.StringIO(), []
    rc = pa.publish(host, TUN, "https://127.0.0.1:443", access_client=access, tunnel_client=tunnel, dns_client=dns, out=out,
                    **{"login": lambda h: fake.order.append("login") or True, "sleep": fake.slept.append, **kw})
    return rc, out.getvalue()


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
        self.assertFalse(any("cfd_tunnel" in p for _m, p, _b in fake.writes))
        self.assertIn("the way to the app stays shut", log)
        self.assertGreaterEqual(sum(fake.slept), 120)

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

    def test_the_plan_and_an_app_that_is_there_do_not_ask_for_the_login(self):
        host = "newapp.newlevel.media"
        there = FakeCF(APPS + [_app(host)],
                       ingress=[{"hostname": host, "service": "https://127.0.0.1:443"}, {"service": "http_status:404"}],
                       records={"CNAME": {"id": "c", "content": TUN + ".cfargotunnel.com"}})
        for fake, dry in ((FakeCF(APPS), True), (there, False)):
            rc, log = publish(host, fake, dry_run=dry)
            self.assertEqual(rc, 0, log)
            self.assertNotIn("login", fake.order)

    def test_a_public_app_has_no_login_to_wait_for(self):
        fake = FakeCF(APPS)
        rc, log = publish(sorted(table.PUBLIC_APPS)[0], fake, dry_run=False, public=True)
        self.assertEqual(rc, 0, log)
        self.assertNotIn("login", fake.order)
        self.assertTrue(any("cfd_tunnel" in p for _m, p, _b in fake.writes))

    def test_what_counts_as_the_login(self):
        """At every address of the name; anything else is no login yet."""
        gate = (302, "https://church.cloudflareaccess.com/cdn-cgi/access/login/newapp.newlevel.media?x=1")
        for answers, want in (({"a": gate, "b": gate}, True), ({"a": gate, "b": (502, "")}, False),
                              ({"a": (200, "")}, False), ({"a": (302, "https://elsewhere.example/login")}, False),
                              ({"a": (302, "https://evil.example/?x=.cloudflareaccess.com/")}, False),
                              ({"a": OSError("no way")}, False), ({}, False)):
            def ask(address, host):
                if isinstance(answers[address], Exception):
                    raise answers[address]
                return answers[address]
            self.assertIs(pa.login_answers("newapp.newlevel.media", addresses=lambda h: sorted(answers), ask=ask), want, answers)

    def test_a_name_that_nobody_resolves_yet_has_no_login(self):
        def nobody(host):
            raise OSError("no answer")
        self.assertIs(pa.login_answers("newapp.newlevel.media", addresses=nobody, ask=None), False)


if __name__ == "__main__":
    unittest.main()
