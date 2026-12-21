"""Issue 1494 — the vault-read hook accounts the exact `secret relay` argv.

`python3 ~/devel/airuleset/airuleset.py secret relay --from <name>:<root>/a
--to <name>:<root>/b` names the key-file root twice, and both values are what
the relay copies between two accounts without printing. The #1153 guard
counted neither, so the documented command was refused. ONLY this exact shape
accounts its two values; each ALLOW below has a DENY twin that differs in one
thing, and the read shapes the guard exists for stay denied.

No test here touches a real key file: paths are built from pieces and the
hook only ever sees command TEXT.
"""
import json
import os
import subprocess
import unittest
from pathlib import Path

HOOK = Path(__file__).resolve().parent.parent / "hooks" / "block-vault-store-read.sh"

DOT = "." + "sec" + "rets"            # never a literal in this file's source
R = "~/" + DOT
AR = "python3 ~/devel/airuleset/airuleset.py"
SRC = "david7@subdev:" + R + "/odoo_api_key"
DST = "gatekeeper:" + R + "/david7_odoo_api_key"
TAIL = "secret relay --from %s --to %s" % (SRC, DST)
RELAY = "%s %s" % (AR, TAIL)
REPO = "/home/airuleset/devel/airuleset"


def run(cmd):
    env = {"PATH": "/usr/bin:/bin", "HOME": os.environ.get("HOME", "/home/airuleset")}
    payload = {"tool_name": "Bash", "tool_input": {"command": cmd}, "cwd": REPO}
    return subprocess.run(["/bin/bash", str(HOOK)], input=json.dumps(payload),
                          capture_output=True, text=True, env=env)


class Case(unittest.TestCase):
    def assertAllowed(self, cmd):
        r = run(cmd)
        self.assertEqual(r.returncode, 0, "expected ALLOW for: %s\nstderr=%s"
                         % (cmd, r.stderr))

    def assertDenied(self, cmd):
        r = run(cmd)
        self.assertEqual(r.returncode, 2, "expected DENY for: %s\nstderr=%s"
                         % (cmd, r.stderr))


class Allowed(Case):
    def test_plain(self):
        self.assertAllowed(RELAY)

    def test_inline_values(self):
        self.assertAllowed("%s secret relay --from=%s --to=%s" % (AR, SRC, DST))

    def test_reversed_order(self):
        self.assertAllowed("%s secret relay --to %s --from %s" % (AR, DST, SRC))

    def test_stderr_merged(self):
        self.assertAllowed(RELAY + " 2>&1")

    def test_piped_into_tail(self):
        self.assertAllowed(RELAY + " 2>&1 | tail -5")

    def test_from_the_checkout(self):
        self.assertAllowed("cd ~/devel/airuleset && python3 airuleset.py " + TAIL)

    def test_dot_slash_script(self):
        self.assertAllowed("python3 ./airuleset.py " + TAIL)


class Denied(Case):
    def test_name_positional(self):
        self.assertDenied("%s secret relay NAME --from %s --to %s" % (AR, SRC, DST))

    def test_extra_root_token(self):
        self.assertDenied(RELAY + " " + R + "/k")

    def test_extra_plain_token(self):
        self.assertDenied(RELAY + " extra")

    def test_duplicate_from(self):
        self.assertDenied(RELAY + " --from " + SRC)

    def test_other_cli_flag(self):
        self.assertDenied(RELAY + " --file " + R + "/k")

    def test_ttl_flag(self):
        self.assertDenied(RELAY + " --ttl 60")

    def test_path_named_interpreter(self):
        self.assertDenied("/tmp/x/python3 ~/devel/airuleset/airuleset.py " + TAIL)

    def test_other_script(self):
        self.assertDenied("python3 /tmp/x/airuleset.py " + TAIL)

    def test_interpreter_option(self):
        self.assertDenied("python3 -i ~/devel/airuleset/airuleset.py " + TAIL)

    def test_assignment_prefix(self):
        self.assertDenied("PYTHONPATH=/tmp/x " + RELAY)

    def test_env_prefix(self):
        self.assertDenied("env " + RELAY)

    def test_sudo_prefix(self):
        self.assertDenied("sudo " + RELAY)

    def test_timeout_prefix(self):
        self.assertDenied("timeout 60 " + RELAY)

    def test_bare_script(self):
        self.assertDenied("~/devel/airuleset/airuleset.py " + TAIL)

    def test_piped_into_a_reader(self):
        self.assertDenied(RELAY + " | xargs cat")

    def test_piped_into_tee(self):
        self.assertDenied(RELAY + " | tee /tmp/o")

    def test_something_piped_into_it(self):
        self.assertDenied("echo x | " + RELAY)

    def test_stdin_redirect(self):
        self.assertDenied(RELAY + " < /tmp/in")

    def test_output_file(self):
        self.assertDenied(RELAY + " > /tmp/out")

    def test_substitution(self):
        self.assertDenied("echo $(%s)" % RELAY)

    def test_followed_by_a_read(self):
        self.assertDenied(RELAY + "; cat " + R + "/k")

    def test_as_an_exec_child(self):
        self.assertDenied("%s secret exec --file %s/a --env K -- %s"
                          % (AR, R, RELAY))

    def test_cat(self):
        self.assertDenied("cat " + R + "/odoo_api_key")

    def test_head(self):
        self.assertDenied("head -c 20 " + R + "/odoo_api_key")

    def test_dollar_lt(self):
        self.assertDenied('echo "$(<' + R + '/odoo_api_key)"')

    def test_remote_cat(self):
        self.assertDenied("ssh -i %s/gatekeeper_access_ed25519 gatekeeper cat %s/x"
                          % (R, R))


if __name__ == "__main__":
    unittest.main()
