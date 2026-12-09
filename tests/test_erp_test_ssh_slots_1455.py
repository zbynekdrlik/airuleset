"""#1455: the managed erp-test ssh block also covers a stream's pool slot
boxes erp-test-<user>-b..z, as alias and FQDN, with the same deploy user and
key. Verified with the real `ssh -G` resolver against the rendered block."""
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import airuleset


def _resolve(config_text, host):
    """Return ssh -G's resolved {key: value} for `host` under `config_text`."""
    d = tempfile.mkdtemp()
    try:
        cfg = Path(d) / "config"
        cfg.write_text(config_text + "\n")
        out = subprocess.run(["ssh", "-G", "-F", str(cfg), host],
                             capture_output=True, text=True, check=True).stdout
    finally:
        shutil.rmtree(d)
    res = {}
    for line in out.splitlines():
        k, _, v = line.partition(" ")
        res.setdefault(k, []).append(v)
    return res


class TestErpTestSlotStanzas(unittest.TestCase):
    def setUp(self):
        self.block = airuleset.render_erp_test_ssh_config_block("david3")
        self.assertIsNotNone(self.block)

    def _assert_deploy(self, res, hostname):
        self.assertEqual(res["hostname"], [hostname])
        self.assertEqual(res["user"], ["ddeploy"])
        self.assertEqual(res["identityfile"], ["~/.ssh/erp-test-david3_deploy"])

    def test_slot_alias_resolves_to_slot_fqdn_with_deploy_key(self):
        res = _resolve(self.block, "erp-test-david3-b")
        self._assert_deploy(res, "erp-test-david3-b.newlevel.media")

    def test_slot_fqdn_uses_deploy_user_and_key(self):
        res = _resolve(self.block, "erp-test-david3-z.newlevel.media")
        self._assert_deploy(res, "erp-test-david3-z.newlevel.media")

    def test_main_alias_unchanged(self):
        res = _resolve(self.block, "erp-test-david3")
        self._assert_deploy(res, "erp-test-david3.newlevel.media")

    def test_other_stream_slot_not_matched(self):
        res = _resolve(self.block, "erp-test-david4-b")
        self.assertNotEqual(res.get("user"), ["ddeploy"])
        self.assertNotIn("~/.ssh/erp-test-david3_deploy", res.get("identityfile", []))

    def test_shorter_stream_name_does_not_capture_longer_one(self):
        block = airuleset.render_erp_test_ssh_config_block("david1")
        res = _resolve(block, "erp-test-david12")
        self.assertNotIn("~/.ssh/erp-test-david1_deploy", res.get("identityfile", []))

    def test_slot_stanzas_inside_marker_block(self):
        start = self.block.index("# >>> airuleset: erp-test-ssh >>>")
        end = self.block.index("# <<< airuleset: erp-test-ssh <<<")
        slot = self.block.index("Host erp-test-david3-?\n")
        self.assertTrue(start < slot < end)


if __name__ == "__main__":
    unittest.main()
