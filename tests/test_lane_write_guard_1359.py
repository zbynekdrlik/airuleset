"""Found during #1359: under pytest the lane "safe no-op" setup tests of
test_webterm_david/dominika/marek wrote the controller's REAL webterm lane
artifacts (inventory, launcher, systemd units), because the prerequisite gate
passes on the controller. The lane engine now refuses a real-home write under
pytest (the #1195 `cli_reclaim_guard` rule), before any byte is written.
"""
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import cli_reclaim_guard  # noqa: E402
import cli_webterm_david as d  # noqa: E402
import cli_webterm_lane as lane  # noqa: E402


class RealHomeWrite(unittest.TestCase):
    def test_a_real_home_lane_write_is_refused_before_any_write(self):
        written = []
        with mock.patch.object(Path, "write_text", lambda self, *a, **k: written.append(self)), \
                mock.patch.object(Path, "mkdir", lambda self, *a, **k: None):
            with self.assertRaises(cli_reclaim_guard.RealPathUnderPytest):
                lane.write_artifacts(d._spec())
        self.assertEqual(written, [])


if __name__ == "__main__":
    unittest.main()
