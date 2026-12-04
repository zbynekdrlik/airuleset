"""#1432 (decided by main, 4.12.2026): `"toolchain": False` skips the shared toolchain.

Root bootstrap step 12 installs rust, Playwright chromium (apt --with-deps),
pipx ruff and a weekly rust-update timer under /opt. None of the four subdev
accounts needs them, and subdev's disk hit 95 % on 13.11. A declared
`toolchain: False` skips step 12 (every other account renders unchanged), and
`accounts verify` reports ruff / rust / playwright as skipped-by-declaration.
"""
import os
import sys
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)

import cli_account_bootstrap as bootstrap  # noqa: E402
import cli_account_verify as verify  # noqa: E402

SUBDEV = ("pz-server", "pz-forecast", "sn-patrik", "sn-david")
STEP12 = ("rustup toolchain install", "pipx install ruff", "npx -y playwright@",
          "airuleset-rust-stable-update.timer")


class TestDeclaration(unittest.TestCase):

    def test_the_four_subdev_accounts_skip_the_toolchain(self):
        for acct in SUBDEV:
            self.assertIs(bootstrap.SERVICE_ACCOUNTS[acct].get("toolchain"), False, acct)

    def test_no_other_account_declares_it(self):
        self.assertEqual({a for a, raw in bootstrap.SERVICE_ACCOUNTS.items()
                          if "toolchain" in raw}, set(SUBDEV))

    def _errs(self, acct, **extra):
        raw = dict(bootstrap.SERVICE_ACCOUNTS[acct], **extra)
        return [e for e in bootstrap.validate_account(acct, raw) if "toolchain" in e]

    def test_only_a_bool_is_valid(self):
        self.assertEqual(self._errs("sn-patrik", toolchain=False), [])
        self.assertEqual(self._errs("sn-patrik", toolchain=True), [])
        self.assertTrue(self._errs("sn-patrik", toolchain="no"))
        self.assertTrue(self._errs("sn-patrik", toolchain=0))

    def test_declared_tools_need_the_toolchain(self):
        self.assertTrue(self._errs("sn-patrik", toolchain=False, tools=["pipx:ruff"]))


class TestRender(unittest.TestCase):

    def test_step12_is_skipped_for_an_opted_out_account(self):
        script = bootstrap.render_root_bootstrap("sn-patrik")
        for token in STEP12:
            self.assertNotIn(token, script)
        self.assertIn("# 12. Shared project toolchain: skipped", script)
        # the env step stays: it puts ~/.local/bin (claude) on the login PATH
        self.assertIn("/etc/airuleset/project-toolchain.sh", script)

    def test_every_other_account_still_installs_it(self):
        script = bootstrap.render_root_bootstrap("fohmixer")
        for token in STEP12:
            self.assertIn(token, script)


class TestVerify(unittest.TestCase):

    def _results(self, spec):
        rows = verify.evaluate("sn-patrik", spec, {}, gh_rc=0)
        return {name: (ok, detail) for name, ok, detail in rows}

    def test_opted_out_toolchain_checks_are_skipped_not_failed(self):
        res = self._results(bootstrap.account_spec("sn-patrik"))
        for check in ("ruff", "rust", "playwright"):
            ok, detail = res[check]
            self.assertTrue(ok, (check, detail))
            self.assertIn("skipped", detail)
            self.assertIn("toolchain: False", detail)

    def test_without_the_declaration_the_same_probe_fails(self):
        spec = bootstrap.account_spec("sn-patrik")
        spec.pop("toolchain")
        res = self._results(spec)
        for check in ("ruff", "rust", "playwright"):
            self.assertFalse(res[check][0], check)


if __name__ == "__main__":
    unittest.main()
