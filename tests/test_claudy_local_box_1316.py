"""#1316: `accounts verify claudy` must read claudy's OWN account as served on
claudy's LOCAL box.

claudy.service sets `CLAUDY_LOCAL_BOX=controller`; claudy reads and writes that
box without ssh (`refresh.fetch_box`: `if box == local_box`). So the box needs
an `auto_switch.json` row (the 10.9.2026 lesson) and NO `hosts.json` row. The
check wanted `claudy@controller` in both files: a false FAIL on a working
account. Every other account keeps the hosts.json + auto_switch.json rule.
"""
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import cli_account_bootstrap as bootstrap  # noqa: E402
import cli_account_verify as verify  # noqa: E402

LOGGED_IN = {"login": {"creds": ["yes"], "email": ["someone@example.com"]}}


def reader(files):
    def read(name):
        if name not in files:
            raise OSError("sudo -n -u claudy cat %s: permission denied" % name)
        return json.dumps(files[name])
    return read


class ClaudyLocalBox(unittest.TestCase):

    def spec(self, account):
        return bootstrap.account_spec(account)

    def test_claudy_is_served_on_its_local_box(self):
        files = {"hosts.json": [{"name": "airuleset", "host": "100.101.214.103",
                                 "user": "airuleset", "identity": "/x/id"}],
                 "auto_switch.json": {"boxes": [{"box": "controller", "priority": 50}]}}
        ok, why = verify._check_login("claudy", self.spec("claudy"), LOGGED_IN,
                                      reader(files))
        self.assertTrue(ok, why)
        self.assertIn("controller", why)

    def test_claudy_without_its_local_box_in_auto_switch_fails(self):
        files = {"hosts.json": [],
                 "auto_switch.json": {"boxes": [{"box": "fohmixer@dev1", "priority": 10}]}}
        ok, why = verify._check_login("claudy", self.spec("claudy"), LOGGED_IN,
                                      reader(files))
        self.assertFalse(ok, why)
        self.assertIn("controller", why)
        self.assertIn("auto_switch.json", why)

    def test_claudy_with_an_unreadable_config_fails(self):
        ok, why = verify._check_login("claudy", self.spec("claudy"), LOGGED_IN,
                                      reader({}))
        self.assertFalse(ok, why)

    def test_another_account_still_needs_its_hosts_row(self):
        files = {"hosts.json": [],
                 "auto_switch.json": {"boxes": [{"box": "fohmixer@dev1", "priority": 10}]}}
        ok, why = verify._check_login("fohmixer", self.spec("fohmixer"), LOGGED_IN,
                                      reader(files))
        self.assertFalse(ok, why)
        self.assertIn("fohmixer@dev1 is not in claudy's hosts.json", why)

    def test_the_local_box_follows_the_claudy_unit(self):
        self.assertEqual(verify.CLAUDY_LOCAL_BOX, "controller")
        self.assertEqual(self.spec("claudy")["host"], "controller")


if __name__ == "__main__":
    unittest.main()
