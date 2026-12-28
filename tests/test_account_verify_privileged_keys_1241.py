"""#1241 (owner 14.10.2026: "nemuseli by mat zbytocne kluce k sluzbam ktore potrebuju raz za
rok no maju velmi vysoke opravnenia"): a key to a service that projects share is either named in
the account's declaration or found by ``accounts verify``. Names only, never a content."""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import cli_account_bootstrap as bootstrap  # noqa: E402
import cli_privileges  # noqa: E402
import cli_account_verify_reach as reach  # noqa: E402
from test_accounts_verify_1201 import _Base  # noqa: E402

CHECK = "privileged-keys"


class TestLive(_Base):
    """fohmixer declares ``cloudflare-fohmixer-analytics`` and others."""

    def store(self, *names):
        d = self.w.home / ".secrets"
        d.mkdir(mode=0o700, exist_ok=True)
        for n in names:
            (d / n).write_text("the-content-of-a-key\n")

    def test_a_declared_key_passes_and_is_named(self):
        self.store("cloudflare-fohmixer-analytics")
        self.assertEqual(self.verify(), 0, self.out)
        self.assertIn("OK — holds cloudflare-fohmixer-analytics (declared)", self.line(CHECK))

    def test_an_undeclared_one_fails_with_the_way_out(self):
        self.store("cloudflare-newlevel-full", "cloudflare-fohmixer-analytics")
        self.assertEqual(self.verify(), 1, self.out)
        self.assertIn("FAIL — not declared: cloudflare-newlevel-full;", self.line(CHECK))
        self.assertIn("airuleset", self.line(CHECK))
        self.assertNotIn("the-content", self.out + self.err)

    def test_the_projects_own_keys_are_its_own_business(self):
        self.store("fohmixer-mbc-pin", "cf-fleet-fetch", "cloudflared-other-token", "discord-bot")
        self.assertEqual(self.verify(), 0, self.out)
        self.assertIn("OK — none", self.line(CHECK))

    def test_a_linked_key_counts_too(self):
        self.store()
        (self.w.home / ".secrets" / "hetzner-api-token").symlink_to("/nowhere")
        self.assertEqual(self.verify(), 1, self.out)
        self.assertIn("not declared: hetzner-api-token;", self.line(CHECK))

    def test_an_account_without_a_store_passes(self):
        self.assertEqual(self.verify(), 0, self.out)
        self.assertIn("OK — none", self.line(CHECK))

    def test_a_store_that_cannot_be_read_fails(self):
        (self.w.home / ".secrets").write_text("")       # no folder; a mode would not stop root, as whom CI runs
        self.assertEqual(self.verify(), 1, self.out)
        self.assertIn("FAIL — the secret store was not read", self.line(CHECK))


class TestCheck(unittest.TestCase):

    def test_a_probe_without_the_section_is_no_pass(self):
        self.assertFalse(reach.check_privileged_keys({"secrets": []}, {})[0])

    def test_which_names_open_a_shared_service(self):
        for name, shared in (("cloudflare-x-dns", True), ("Cloudflare_x", True), ("hetzner-api-token", True),
                             ("tailscale-authkey", True), ("cf-dns-edit", True), ("cf-fleet-fetch", False),
                             ("github-pat", True), ("gitlab_token", True),
                             ("cloudflared-x-token", False), ("my-cloudflare-note", False), ("obs-ws-pass", False)):
            ok, _ = reach.check_privileged_keys({"secrets": []}, {"keys": {"read": ["yes"], "name": [name]}})
            self.assertEqual(ok, not shared, name)

    def test_a_key_two_projects_share_is_declared_in_both(self):
        for account in ("fohmixer", "smixer", "autofocus", "mediabox"):      # #1595, #1614, #1616: they read the hall's state from fohmixer's hub
            self.assertIn("fohmixer-happening-token", bootstrap.account_spec(account)["secrets"], account)

    def test_the_reviewed_ones_are_declared(self):
        self.assertEqual(bootstrap.account_spec("devbridge")["secrets"], ["cloudflare-devbridge-acme"])
        self.assertEqual(bootstrap.account_spec("fleet-backup")["secrets"], ["hetzner-api-token", "hetzner-storagebox-main-password"])
        self.assertNotIn("cloudflare-newlevel-full", bootstrap.account_spec("companion-updater")["secrets"])


class HetznerKeys(unittest.TestCase):
    def test_every_server_key_is_registered_once_and_lives_here_alone(self):
        """Moved out of the shared account on dev1 (owner 24.12.2026, #1241)."""
        rows = {e.local_path: e for e in cli_privileges.PRIVILEGES if "hetzner" in e.local_path}
        self.assertEqual(sorted(k.rsplit("/", 1)[1] for k in rows),
                         ["hetzner-airuleset", "hetzner-gatekeeper", "hetzner-slovnormal", "pz-hetzner-token"])
        for row in rows.values():
            self.assertIn("only copy", row.rotation)
            self.assertNotIn("dev1 copy kept", row.rotation)


if __name__ == "__main__":
    unittest.main()
