"""#1348: `accounts verify` old-checkout reads the box the project LEFT.

pz-forecast moves from newlevel@dev1 to its own account on subdev. The
old-checkout check looked for a `newlevel` row named after the DECLARED host;
subdev has none, so the check passed without looking at dev1, where the old
checkout really is. A declaration names the source box with `migrated_from`.
"""
import os
import sys
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)

import cli_account_bootstrap as bootstrap  # noqa: E402
import cli_account_verify as verify  # noqa: E402

DEV1 = "100.104.8.125"


class _Run:
    def __init__(self, stdout=""):
        self.calls, self.stdout = [], stdout

    def __call__(self, argv, **kw):
        self.calls.append(argv)
        return mock.Mock(returncode=0, stdout=self.stdout, stderr="")


class TestOldCheckoutSource(unittest.TestCase):

    def _spec(self, **extra):
        spec = bootstrap.account_spec("pz-forecast")
        spec.update(extra)
        return spec

    def test_pz_forecast_names_dev1_as_its_source(self):
        self.assertEqual(bootstrap.account_spec("pz-forecast").get("migrated_from"), "dev1")

    def test_the_check_reads_newlevel_on_the_source_box(self):
        run = _Run(stdout="pz_forecast\n")
        ok, detail = verify.check_old_checkout("pz-forecast", self._spec(), run)
        self.assertFalse(ok, detail)
        self.assertIn("pz_forecast", detail)
        self.assertEqual(len(run.calls), 1)
        self.assertIn("newlevel@%s" % DEV1, run.calls[0])

    def test_a_clean_source_box_passes(self):
        run = _Run(stdout="")
        ok, detail = verify.check_old_checkout("pz-forecast", self._spec(), run)
        self.assertTrue(ok, detail)
        self.assertIn("newlevel@%s" % DEV1, run.calls[0])

    def test_without_migrated_from_the_declared_host_is_read(self):
        spec = self._spec(host="dev1")
        spec.pop("migrated_from", None)
        run = _Run(stdout="")
        verify.check_old_checkout("pz-forecast", spec, run)
        self.assertIn("newlevel@%s" % DEV1, run.calls[0])


class TestMigratedFromValidation(unittest.TestCase):

    def _errs(self, value):
        raw = dict(bootstrap.SERVICE_ACCOUNTS["pz-forecast"], migrated_from=value)
        return [e for e in bootstrap.validate_account("pz-forecast", raw) if "migrated_from" in e]

    def test_a_box_with_a_newlevel_account_is_accepted(self):
        self.assertEqual(self._errs("dev1"), [])
        self.assertEqual(self._errs("dev2"), [])

    def test_a_box_without_newlevel_is_refused(self):
        self.assertTrue(self._errs("subdev"))
        self.assertTrue(self._errs("nowhere"))
        self.assertTrue(self._errs(""))


if __name__ == "__main__":
    unittest.main()
