"""#1055 P2 wave 2 — TTLs (c), the queue-fetch collapse (d), and the registry
subprocess budget (e).

(c) TTLs justified by how fast the data changes: `cli_gh_rate.CACHE_TTL_S`
60->180 (an hourly bucket), `QUEUE_ARRIVAL_FETCH_TTL_S` 300->600 (label events
minutes apart).

(d) `_watchdog_queue_fetch`: 3 `gh issue list --label` queries -> ONE
`gh issue list --json number,labels` filtered locally, same sorted union.

(e) `_add(..., max_subprocess=None)`: the registry loop HOLDS a job with
`hold:budget (subprocess...)` when the sweep's subprocess count already met its
cap. No job deleted; default None = unbounded (behaviour-neutral).

RED on base: the TTL constants are still 60/300, `_watchdog_queue_fetch` makes 3
calls, there is no reopen TTL, and `_add` has no `max_subprocess`.
"""

import sys
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

import cli_gh_rate                                # noqa: E402
import watchdog.queue_arrival_recheck as qa       # noqa: E402


class TestTTLConstants(unittest.TestCase):
    def test_gh_rate_cache_ttl_is_180(self):
        self.assertEqual(cli_gh_rate.CACHE_TTL_S, 180)

    def test_queue_arrival_fetch_ttl_is_600(self):
        self.assertEqual(qa.QUEUE_ARRIVAL_FETCH_TTL_S, 600)

    def test_queue_arrival_ttl_env_override_still_works(self):
        import os
        with mock.patch.dict(os.environ,
                             {"AIRULESET_QUEUE_ARRIVAL_FETCH_TTL_S": "900"}):
            self.assertEqual(qa._fetch_ttl(), 900)


# (d) `TestQueueFetchCollapse` was REMOVED by #1178: `_watchdog_queue_fetch` no
# longer shells gh at all (it reads the per-repo quals snapshot), so ZERO calls
# is locked in test_queue_arrival_own_1178 (`..._never_shells_gh`).


if __name__ == "__main__":
    unittest.main()
