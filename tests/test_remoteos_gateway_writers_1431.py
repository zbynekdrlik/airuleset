"""#1431 step 1: remoteos-mcp@dev1's own gateway key is a forced remote
writer (#1348 mechanism) on every project-account consumer of the gateway,
before the gateway moves out of newlevel@dev1.

The target list is written out here independently of the declaration (from
remoteos-mcp's projects.toml, ticket comment 5.12.2026), so a dropped or
added account in the policy table fails the test.
"""
import os
import subprocess
import sys
import tempfile
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)

import cli_account_bootstrap as bootstrap  # noqa: E402
import cli_account_policy as policy  # noqa: E402
import cli_account_remote_writer as rw  # noqa: E402

NEW_KEY = ("ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIGqmyWPMI9Ie0qX54VTPz73KoZZ7cNTPwQr7ulIHZHCD "
           "remoteos-gateway-remoteos-mcp@dev1")
EXPECTED = {a: "~/.claude/mcp-configs/%s.mcp.json" % a for a in (
    "companion-updater", "dasio", "dcontroller", "devbridge", "dstack", "dsync", "fohmixer",
    "iemmixer", "intercom", "mikrotik-nlm", "mikrotik-pz", "obs", "restreamer", "shading",
    "songplayer", "wall-bridge", "wall-songs", "tuke", "pz-server", "blinderkitten", "vstack", "tally",
    "autofocus", "dfb", "vswitcher", "mediabox", "resolume", "smixer", "nstack", "nlvpn", "content-creator", "streamer", "master-mixer")}   # #1622, #1600, #1458, #1464, #1482, #1495, #1496, #1508, #1548, #1549
EXPECTED["fleet-backup"] = "~/.claude/mcp-configs/backup.mcp.json"
PZ = EXPECTED["pz-server"]


def _line(account, key):
    return 'restrict,command="/usr/local/lib/airuleset/remote-config-writer %s" %s' % (account, key)


class TestGatewayKey(unittest.TestCase):

    def test_one_constant_holds_the_key_with_its_fingerprint(self):
        self.assertEqual(policy.REMOTEOS_GATEWAY_KEY, NEW_KEY)
        fp = subprocess.run(["ssh-keygen", "-lf", "-"], input=NEW_KEY.encode(),
                            capture_output=True, timeout=30)
        self.assertIn(b"SHA256:T3fzE/we8HwDNROos1JyW2mmJFlSHaIW4oS0uy7zlyk", fp.stdout, fp.stderr)


class TestDeclarations(unittest.TestCase):

    def test_exactly_the_consumers_declare_a_writer(self):
        self.assertEqual(sorted(a for a, s in bootstrap.SERVICE_ACCOUNTS.items()
                                if s.get("remote_writers")), sorted(EXPECTED))

    def test_each_consumer_declares_the_new_key_for_its_one_path(self):
        for account, path in EXPECTED.items():
            writers = bootstrap.account_spec(account)["remote_writers"]
            self.assertIn({"key": NEW_KEY, "path": path}, writers, account)
            self.assertEqual({w["path"] for w in writers}, {path}, account)
            if account != "pz-server":
                self.assertEqual(writers, [{"key": NEW_KEY, "path": path}], account)

    def test_pz_server_keeps_the_old_key_and_gains_the_new_one(self):
        self.assertEqual(bootstrap.account_spec("pz-server")["remote_writers"],
                         [{"key": policy.REMOTEOS_GATEWAY_DEV1_KEY, "path": PZ},
                          {"key": NEW_KEY, "path": PZ}])

    def test_every_consumer_validates_and_renders_the_restricted_line(self):
        for account in EXPECTED:
            self.assertEqual(bootstrap.validate_account(account, bootstrap.SERVICE_ACCOUNTS[account]),
                             [], account)
            lines = [k for k in bootstrap.desired_keys_for_service_account(account)
                     if "remote-config-writer" in k]
            want = [_line(account, NEW_KEY)]
            if account == "pz-server":
                want.insert(0, _line(account, policy.REMOTEOS_GATEWAY_DEV1_KEY))
            self.assertEqual(lines, want, account)

    def test_non_consumers_get_no_writer_line(self):
        for account in bootstrap.SERVICE_ACCOUNTS:
            if account in EXPECTED or bootstrap.account_spec(account)["host"] == "controller":
                continue
            self.assertFalse([k for k in bootstrap.desired_keys_for_service_account(account)
                              if "remote-config-writer" in k], account)


class TestTwoKeysOnePath(unittest.TestCase):

    def test_validator_accepts_two_keys_for_one_path(self):
        self.assertEqual(policy.validate_remote_writers({"remote_writers": [
            {"key": policy.REMOTEOS_GATEWAY_DEV1_KEY, "path": PZ}, {"key": NEW_KEY, "path": PZ}]}), [])

    def test_root_step_writes_the_path_once_and_counts_both_keys(self):
        root = tempfile.mkdtemp()
        self.addCleanup(subprocess.run, ["rm", "-rf", root])
        step = rw.render_step("pz-server", bootstrap.account_spec("pz-server"), ["pz-server"], root=root)
        shim = ("chown() { :; }\n"
                'stat() { local p="${@: -1}" m; m=$(command stat -L -c %%A "$p") || return 1;'
                ' case "$p" in %s*) echo "root $m" ;; *) echo "root drwxr-xr-x" ;; esac; }\n' % root)
        r = subprocess.run(["bash", "-c", "set -euo pipefail\nACCOUNT=pz-server\n" + shim + step],
                           capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        with open(root + rw.CONF_DIR + "/pz-server", encoding="utf-8") as f:
            self.assertEqual(f.read(), PZ + "\n")
        self.assertIn("remote writer: 2 key(s) for " + PZ, r.stdout)


if __name__ == "__main__":
    unittest.main()
