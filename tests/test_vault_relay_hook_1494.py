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
import tempfile
import unittest
import uuid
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


class Shapes(Case):
    """Review round 1: a value has the `<name>:<root>/<file>` shape the CLI
    takes, discards only trail, nothing pipes in, no name is rebound."""

    def test_quiet_tail_is_allowed(self):
        self.assertAllowed(RELAY + " >/dev/null 2>&1")

    def test_bare_root_values(self):
        self.assertDenied("%s secret relay --from %s/k --to %s/j" % (AR, R, R))

    def test_glob_value(self):
        self.assertDenied("%s secret relay --from david7@subdev:%s/* --to %s"
                          % (AR, R, DST))

    def test_nameless_value(self):
        self.assertDenied("%s secret relay --from :%s/k --to %s" % (AR, R, DST))

    def test_redirect_swallows_a_flag(self):
        self.assertDenied("%s secret relay --from %s > --to %s" % (AR, SRC, DST))

    def test_split_devnull_redirect(self):
        self.assertDenied(RELAY + " > /dev/null")

    def test_cat_piped_into_it(self):
        self.assertDenied("cat | " + RELAY)

    def test_sort_piped_into_it(self):
        self.assertDenied("sort | " + RELAY)

    def test_hash_rebinds_the_interpreter(self):
        self.assertDenied("hash -p /bin/cat python3; " + RELAY)

    def test_hash_rebind_before_inspect(self):
        self.assertDenied("hash -p /bin/cat python3; %s secret inspect %s/k" % (AR, R))

    def test_builtin_hash_rebind(self):
        self.assertDenied("builtin hash -p /bin/cat python3; " + RELAY)

    def test_hash_rebind_behind_an_assignment(self):
        self.assertDenied("X=1 hash -p /bin/cat python3; " + RELAY)

    def test_forgetting_the_hashed_paths_binds_nothing(self):
        self.assertAllowed("hash -r; ls " + R)

    def test_a_quoted_hash_flag_still_rebinds(self):
        for flag in ('"-p"', "'-p'", "\\-p", "$o", "-t"):
            with self.subTest(flag=flag):
                self.assertDenied("hash %s /bin/cat ls; ls %s/k" % (flag, R))

    def test_the_last_word_of_another_command_passes(self):
        self.assertAllowed("mkdir -p /tmp/x && cd $_ && ls " + R)
        self.assertAllowed("ssh -i %s/k host 'ps | where { $_.CPU }'" % R)
        self.assertDenied('ls %s/k; echo "it\'s $_ it\'s"' % R)
        self.assertDenied("for i in 1 2; do cat $_; ls %s/k; done" % R)

    def test_the_last_word_of_an_allowed_command_is_not_read_back(self):
        """`$_` is the relay's own last argument, and with it the file's path."""
        for tail in ('cat "${_#*:}"', "cat $_", 'eval "$BASH_COMMAND"'):
            with self.subTest(tail=tail):
                self.assertDenied("cd ~ && %s; %s" % (RELAY, tail))
                self.assertDenied("ls %s/k; %s" % (R, tail))
        self.assertAllowed("ls %s/k; echo $_x" % R)

    def test_enable_loads_a_builtin(self):
        self.assertDenied("enable -f /tmp/x.so python3; " + RELAY)


INJECT = HOOK.parent / "inject-situational-rule.sh"
NOTE = "From a stream to gatekeeper"


def injected(cmd):
    """The additionalContext the real injector adds for a Bash `cmd`."""
    with tempfile.TemporaryDirectory() as tmp:
        payload = {"session_id": "relay-" + uuid.uuid4().hex[:12],
                   "tool_name": "Bash", "tool_input": {"command": cmd}}
        env = dict(os.environ, HOME=tmp, TMPDIR=tmp)
        r = subprocess.run(["bash", str(INJECT)], input=json.dumps(payload),
                           capture_output=True, text=True, timeout=30,
                           cwd=str(HOOK.parent.parent), env=env)
    out = r.stdout.strip()
    return json.loads(out).get("hookSpecificOutput", {}).get(
        "additionalContext", "") if out else ""


class Inject(unittest.TestCase):
    """The handover note reaches both sides: the controller running the relay
    and a stream asking for one."""

    def test_relay_brings_the_note(self):
        self.assertIn(NOTE, injected(RELAY))

    def test_credential_gk_request_brings_the_note(self):
        self.assertIn(NOTE, injected(
            'python3 ~/devel/airuleset/airuleset.py gk-request --repo '
            'zbynekdrlik/airuleset --title "relay the odoo credential to gatekeeper"'))

    def test_other_gk_request_stays_quiet(self):
        self.assertNotIn(NOTE, injected(
            'python3 ~/devel/airuleset/airuleset.py gk-request --repo '
            'zbynekdrlik/odoo-erp --title "merge the develop PR"'))


if __name__ == "__main__":
    unittest.main()
