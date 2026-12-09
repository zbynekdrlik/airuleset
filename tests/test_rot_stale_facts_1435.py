"""#1435 (9.12.): a facts cache older than FACTS_MAX_AGE_S still carries rot.

On david3 the loop lists its backlog when a background worker returns; the
footer refreshes only when the statusline renders, so the facts cache is then
often 15-20 min old. `load` dropped rot with the P/C facts, and `slice-quals
--list` lost its `[ROT Nd]` rows and rot-first order. Rot is measured in days
and only tags/orders I rows, so it is read from a cache up to ROT_STALE_MAX_S
old; P/C still need the fresh cache (the stop-proof never counts stale facts).
"""

import json
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import cli_ticket_facts as f  # noqa: E402
import test_rot_1435 as base  # noqa: E402


def _age_cache(home, ts):
    path = f.cache_path("/repo", home=home)
    data = json.loads(Path(path).read_text())
    data["ts"] = ts
    Path(path).write_text(json.dumps(data))


class StaleFactsKeepRot(unittest.TestCase):
    def test_rot_survives_a_twenty_minute_old_cache(self):
        with TemporaryDirectory() as home:
            base._refresh(home, [])
            _age_cache(home, base.NOW)
            loaded = f.load("/repo", home=home, now=base.NOW + 1200)
            self.assertEqual(set(loaded.rot), {6})

    def test_stale_cache_still_proves_nothing_done(self):
        with TemporaryDirectory() as home:
            base._refresh(home, [])
            _age_cache(home, base.NOW)
            loaded = f.load("/repo", home=home, now=base.NOW + 1200)
            self.assertEqual(loaded.on_main, {})
            self.assertEqual(loaded.pipeline, frozenset())

    def test_unknown_pr_state_in_the_stale_cache_claims_no_rot(self):
        # review 1: the fresh path drops every live claim when the PR read failed
        with TemporaryDirectory() as home:
            base._refresh(home, [])
            path = f.cache_path("/repo", home=home)
            data = json.loads(Path(path).read_text())
            data["ts"], data["open_pr"] = base.NOW, None
            Path(path).write_text(json.dumps(data))
            self.assertEqual(f.load("/repo", home=home, now=base.NOW + 1200).rot, {})

    def test_a_reopened_row_in_the_stale_cache_never_rots(self):
        with TemporaryDirectory() as home:
            base._refresh(home, [])
            path = f.cache_path("/repo", home=home)
            data = json.loads(Path(path).read_text())
            data["ts"], data["reopened"] = base.NOW, [6]
            Path(path).write_text(json.dumps(data))
            self.assertEqual(f.load("/repo", home=home, now=base.NOW + 1200).rot, {})

    def test_rot_is_dropped_past_the_stale_bound(self):
        with TemporaryDirectory() as home:
            base._refresh(home, [])
            _age_cache(home, base.NOW)
            loaded = f.load("/repo", home=home, now=base.NOW + f.ROT_STALE_MAX_S + 60)
            self.assertEqual(loaded.rot, {})

    def test_rot_ages_against_now_on_a_stale_load(self):
        with TemporaryDirectory() as home:
            base._refresh(home, [])
            _age_cache(home, base.NOW + 2 * base.DAY)
            loaded = f.load("/repo", home=home, now=base.NOW + 2 * base.DAY + 1200)
            self.assertEqual(set(loaded.rot), {6, 8})


if __name__ == "__main__":
    unittest.main()
