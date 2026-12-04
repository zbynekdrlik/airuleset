"""#1348 / #1432: `block-subdev-ssh-misuse.sh` takes each subdev account's OWN key.

Until now every subdev account was a stream reached with the gatekeeper key, so
the hook demanded that key for everyone. A project account on subdev is reached
with the fleet push key its root bootstrap installs (`cli_fleet.REMOTE_HOSTS`
identity), so the hook must check the key the account table names, and its
hardcoded table must equal `cli_webterm_only.SUBDEV_ACCOUNTS_FALLBACK`.
"""
import ast
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)

import cli_webterm_only  # noqa: E402

HOOK = os.path.join(REPO, "hooks", "block-subdev-ssh-misuse.sh")
PUSH = "~/.secrets/" + "airuleset_push_ed25519"
GK = "~/.secrets/" + "gatekeeper_access_ed25519"


def run_hook(cmd, home, conf=None):
    if conf is not None:
        os.makedirs(os.path.join(home, ".claude"), exist_ok=True)
        with open(os.path.join(home, ".claude", "airuleset-subdev-accounts.conf"), "w") as f:
            f.write(conf)
    return subprocess.run(["bash", HOOK], input=json.dumps({"tool_input": {"command": cmd}}),
                          capture_output=True, text=True, timeout=30,
                          env={**os.environ, "HOME": home})


class TestPerAccountKey(unittest.TestCase):

    def setUp(self):
        self.home = tempfile.mkdtemp()
        self.addCleanup(__import__("shutil").rmtree, self.home, True)

    def _rc(self, cmd, conf=None):
        return run_hook(cmd, self.home, conf).returncode

    def test_project_account_with_push_key_is_allowed(self):
        for acct in ("sn-patrik", "sn-david", "pz-server", "pz-forecast"):
            self.assertEqual(self._rc("ssh -i %s %s@100.118.174.27 true" % (PUSH, acct)), 0, acct)

    def test_project_account_allowed_with_rendered_conf_too(self):
        conf = cli_webterm_only.render_subdev_accounts_conf()
        self.assertEqual(self._rc("ssh -i %s sn-patrik@subdev true" % PUSH, conf), 0)

    def test_project_account_with_gatekeeper_key_is_blocked(self):
        self.assertEqual(self._rc("ssh -i %s sn-patrik@100.118.174.27 true" % GK), 2)

    def test_project_account_without_key_is_blocked(self):
        self.assertEqual(self._rc("ssh sn-patrik@100.118.174.27 true"), 2)

    def test_stream_still_needs_the_gatekeeper_key(self):
        self.assertEqual(self._rc("ssh -i %s david1@100.118.174.27 true" % GK), 0)
        self.assertEqual(self._rc("ssh -i %s david1@100.118.174.27 true" % PUSH), 2)

    def test_a_conf_cannot_swap_a_stream_onto_the_push_key(self):
        # the conf only narrows: a poisoned conf naming the push key for a
        # stream must not let a push-key login through
        conf = "david1\tairuleset_push_ed25519\n"
        self.assertEqual(self._rc("ssh -i %s david1@100.118.174.27 true" % PUSH, conf), 2)


class TestHookTableMatchesFallback(unittest.TestCase):

    def test_hardcoded_table_equals_the_python_fallback(self):
        src = open(HOOK).read()
        m = re.search(r"^_SUBDEV_ACCOUNTS_HARDCODED = (\{.*?^\})", src, re.M | re.S)
        self.assertIsNotNone(m)
        self.assertEqual(ast.literal_eval(m.group(1)), cli_webterm_only.SUBDEV_ACCOUNTS_FALLBACK)


if __name__ == "__main__":
    unittest.main()
