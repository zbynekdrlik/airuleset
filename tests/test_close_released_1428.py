"""#1428: owed C rows (fix on main AND live) are closed mechanically, with
evidence, by the stream box itself — never left for a gatekeeper that does not
close them (david3 C 25, owner 3.12.2026).
"""
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

FACTS = {"ts": 1796300000, "deploy": {"instances": [
    {"name": "slovnormal", "configured": True, "prod_version": "19.0.2.231",
     "main_version": "19.0.2.231"}]}}


class Recorder:
    def __init__(self, guard_rc=0):
        self.calls = []
        self.guard_rc = guard_rc

    def gh(self, argv):
        self.calls.append(list(argv))
        return subprocess.CompletedProcess(argv, 0, "", "")

    def guard(self, command):
        self.calls.append(["GUARD", command])
        return self.guard_rc


class CloseOwed(unittest.TestCase):
    def _run(self, rec, apply=True, facts=FACTS, owed=((10884, "eKasa"), (10843, "kasa"))):
        import cli_close_released as cr
        return cr.close_owed(list(owed), facts, "zbynekdrlik/odoo-erp", apply=apply,
                             gh_fn=rec.gh, guard_fn=rec.guard)

    def test_each_owed_row_is_closed_with_evidence(self):
        rec = Recorder()
        out = self._run(rec)
        closes = [c for c in rec.calls if c[:3] == ["issue", "close", "10884"] or c[:3] == ["issue", "close", "10843"]]
        self.assertEqual(len(closes), 2, rec.calls)
        body = closes[0][closes[0].index("-c") + 1]
        self.assertIn("19.0.2.231", body)
        self.assertIn("slovnormal", body)
        self.assertIn("-R", closes[0])
        self.assertEqual(sorted(out["closed"]), [10843, 10884])

    def test_the_close_guard_is_asked_first_and_a_refusal_is_reported(self):
        rec = Recorder(guard_rc=2)
        out = self._run(rec)
        self.assertFalse([c for c in rec.calls if c[:2] == ["issue", "close"]])
        self.assertTrue(any(c[0] == "GUARD" and "gh issue close 10884" in c[1] for c in rec.calls))
        self.assertEqual(sorted(out["refused"]), [10843, 10884])

    def test_no_readable_evidence_closes_nothing(self):
        rec = Recorder()
        for facts in ({}, {"deploy": None}, {"deploy": {"instances": []}},
                      {"deploy": {"instances": [{"name": "x", "prod_version": None}]}}):
            with self.subTest(facts=facts):
                out = self._run(rec, facts=facts)
                self.assertEqual(out["closed"], [])
        self.assertFalse([c for c in rec.calls if c[:2] == ["issue", "close"]])

    def test_dry_run_closes_nothing(self):
        rec = Recorder()
        out = self._run(rec, apply=False)
        self.assertFalse([c for c in rec.calls if c[:2] == ["issue", "close"]])
        self.assertEqual(sorted(out["would"]), [10843, 10884])


class ParseOwed(unittest.TestCase):
    def test_list_owed_lines_parse(self):
        import cli_close_released as cr
        self.assertEqual(cr.parse_owed("10884\teKasa bloček\n# legend\n\n10843\tkasa\n"),
                         [(10884, "eKasa bloček"), (10843, "kasa")])


class StreamWaitPaysOffFirst(unittest.TestCase):
    def test_stream_wait_runs_the_closer_before_its_idle_gate(self):
        import cli_stream_wait as sw
        order = []
        args = mock.Mock(interval=60, max=120)
        with mock.patch.object(sw, "check_stream_box", return_value="/r"), \
                mock.patch.object(sw, "close_owed_rows", side_effect=lambda root: order.append("close") or []), \
                mock.patch.object(sw, "idle_gate", side_effect=lambda root: order.append("gate") or (1, [])), \
                mock.patch.object(sw, "_refuse", return_value=3):
            sw.run(args)
        self.assertEqual(order, ["close", "gate"])


class SliceQualsListsOwed(unittest.TestCase):
    def test_the_flag_exists_and_prints_the_c_bucket(self):
        src = (ROOT / "cli_quals_cmd.py").read_text(encoding="utf-8")
        self.assertIn('getattr(args, "list_owed", False) is True', src)
        i = src.index("if want_list_owed:")
        self.assertIn('_b["C"]', src[i:i + 400])
        par = (ROOT / "airuleset.py").read_text(encoding="utf-8")
        self.assertIn('"--list-owed"', par)


if __name__ == "__main__":
    unittest.main()
