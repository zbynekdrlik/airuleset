"""#1316 — claudy's slice cap is sized from its measured peak, not the #1416 default.
The controller has 3.8 GB RAM; claudy's slice peaked at 2 582 032 384 B (66 %)
between 18.11. and 5.12.2026, so the default Max 40 % would throttle the fleet's
login manager."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import cli_account_bootstrap as bootstrap   # noqa: E402

MEASURED_PEAK_PCT = 66


class TestClaudyMemory(unittest.TestCase):

    def test_cap_is_declared_above_the_measured_peak(self):
        pct = bootstrap.SERVICE_ACCOUNTS["claudy"].get("memory_max_pct")
        self.assertIsInstance(pct, int)
        self.assertGreaterEqual(pct - 5, MEASURED_PEAK_PCT)   # MemoryHigh keeps the 5-point gap

    def test_the_declaration_still_validates(self):
        self.assertEqual(bootstrap.validate_account("claudy", bootstrap.SERVICE_ACCOUNTS["claudy"]), [])


if __name__ == "__main__":
    unittest.main()
