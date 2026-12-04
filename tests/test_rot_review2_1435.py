"""#1435 reopened, review round 2 (delta review): the clock survives a failed
refresh, one bad `#N` no longer blinds every link row, the worksheet falls back
only when no footer entry exists, ref hygiene, corrupt clock entries."""

import json
import sys
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import cli_ticket_facts as f  # noqa: E402
import cli_ticket_rot as rot  # noqa: E402
from rot_testlib import DAY, NOW, Fake, _refresh  # noqa: E402


class ClockSurvivesUnknown(unittest.TestCase):
    def test_a_failed_refresh_keeps_the_clock(self):
        with TemporaryDirectory() as home:
            _refresh(home, Fake({6: "- [ ] PROD check"}, {6: NOW - 5 * DAY}))
            _refresh(home, Fake({}, {}), now=NOW + 300)          # no live rows read
            f.forget("/repo", home=home)                          # a failed refresh
            later = _refresh(home, Fake({6: "- [ ] PROD check\nbot edit"}, {6: NOW}),
                             now=NOW + 600)
            self.assertEqual(set(later.rot), {6})
            self.assertEqual(later.rot[6]["days"], 5)

    def test_a_reordered_set_keeps_the_clock(self):
        with TemporaryDirectory() as home:
            _refresh(home, Fake({6: "- [ ] a\n- [ ] b"}, {6: NOW - 5 * DAY}))
            later = _refresh(home, Fake({6: "- [ ] b\n- [ ]  a"}, {6: NOW}), now=NOW + 600)
            self.assertEqual(set(later.rot), {6})


class OneBadRef(unittest.TestCase):
    def test_a_missing_ref_is_isolated(self):
        calls = []

        def gh(args):
            q = " ".join(args)
            calls.append(q)
            if "r777:" in q:
                return ""          # NOT_FOUND fails the call; the footer gh_fn says ""
            return json.dumps({"data": {"repository": {
                "r%d" % n: {"__typename": "Issue", "state": "OPEN"}
                for n in (901, 902, 903) if "r%d:" % n in q}}})
        states = rot.read_ref_states("o/r", gh, {901, 902, 903, 777})
        self.assertEqual(states[901], "OPEN")
        self.assertEqual(states[777], rot.MISSING)
        self.assertLessEqual(len(calls), rot.REF_CALLS_MAX)
        self.assertEqual(rot.line_kind("- [ ] #901 slice", states), "linked")
        self.assertEqual(rot.line_kind("- [ ] #777 typo", states), "open")

    def test_every_ref_failing_is_unknown(self):
        self.assertIsNone(rot.read_ref_states("o/r", lambda a: "", {901, 902}))


class WorksheetFallback(unittest.TestCase):
    def _entry(self, home, rot_numbers):
        d = Path(home) / ".claude" / "tickets-status"
        d.mkdir(parents=True, exist_ok=True)
        (d / "s.json").write_text(json.dumps(
            {"ts": int(time.time()), "root": "/repo", "rot": len(rot_numbers),
             "rot_numbers": rot_numbers}))

    def test_none_without_an_entry_empty_with_one(self):
        with TemporaryDirectory() as home:
            self.assertIsNone(rot.rot_numbers_for("/repo", home=home))
            self._entry(home, [])
            self.assertEqual(rot.rot_numbers_for("/repo", home=home), [])


class Hygiene(unittest.TestCase):
    def test_refs(self):
        self.assertEqual(rot.line_refs("- [ ] v tasku #2029, Odoo #31, úloha č. #4, steps #5"), [])
        self.assertEqual(rot.line_refs("- [ ] pokrok #12 a body #13"), [12, 13])

    def test_a_bool_since_is_not_carried(self):
        out = rot.carry({"6": {"hash": "h", "since": True}},
                        {6: {"hash": "h", "edited": 100.0}})
        self.assertEqual(out[6]["since"], 100.0)

    def test_describe_says_check(self):
        text = rot.describe({"days": 3, "open": 1, "ref_closed": 1})
        self.assertIn("a check", text)
        self.assertNotIn("tick it", text)


if __name__ == "__main__":
    unittest.main()
