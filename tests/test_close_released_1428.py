"""#1428: owed C rows (fix on main AND live) are closed mechanically, with
evidence, by the stream box itself — never left for a gatekeeper that does not
close them (david3 C 25, owner 3.12.2026).
"""
import subprocess
import sys
import time as _time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

# The shape cli_ticket_facts.refresh() really writes (review 🔴1): deploy.decl.instances.
FACTS = {"ts": _time.time(), "deploy": {"ts": _time.time(), "decl": {"instances": [
    {"name": "slovnormal", "configured": True, "prod_version": "19.0.2.231",
     "main_version": "19.0.2.231"}], "version_file": "x"}}}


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

    issues = {}

    def issue(self, number):
        return self.issues.get(number, ("Fix", "done\n- [x] step"))


class CloseOwed(unittest.TestCase):
    def _run(self, rec, apply=True, facts=FACTS, owed=((10884, "eKasa"), (10843, "kasa"))):
        import cli_close_released as cr
        return cr.close_owed(list(owed), facts, "zbynekdrlik/odoo-erp", apply=apply,
                             gh_fn=rec.gh, guard_fn=rec.guard, issue_fn=rec.issue,
                             state=self.state)

    def setUp(self):
        self.state = {}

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
        now = _time.time()
        for facts in ({}, {"deploy": None}, {"deploy": {"ts": now, "decl": {"instances": []}}},
                      {"deploy": {"ts": now, "decl": {"instances": [{"name": "x", "prod_version": None}]}}},
                      {"ts": now - 7200, "deploy": FACTS["deploy"]},   # stale facts
                      {"deploy": {"instances": FACTS["deploy"]["decl"]["instances"]}}):   # old flat shape
            with self.subTest(facts=facts):
                out = self._run(rec, facts=facts)
                self.assertEqual(out["closed"], [])
        self.assertFalse([c for c in rec.calls if c[:2] == ["issue", "close"]])

    def test_dry_run_closes_nothing(self):
        rec = Recorder()
        out = self._run(rec, apply=False)
        self.assertFalse([c for c in rec.calls if c[:2] == ["issue", "close"]])
        self.assertEqual(sorted(out["would"]), [10843, 10884])


class ReviewRound1(unittest.TestCase):
    def setUp(self):
        self.state = {}

    def _run(self, rec, owed=((10884, "eKasa"),)):
        import cli_close_released as cr
        return cr.close_owed(list(owed), FACTS, "zbynekdrlik/odoo-erp", apply=True,
                             gh_fn=rec.gh, guard_fn=rec.guard, issue_fn=rec.issue,
                             state=self.state)

    def test_any_guard_exit_but_zero_refuses(self):
        for rc in (1, 2, 126, 127):
            with self.subTest(rc=rc):
                rec = Recorder(guard_rc=rc)
                self.state = {}
                self.assertEqual(self._run(rec)["refused"], [10884])
                self.assertFalse([c for c in rec.calls if c[:2] == ["issue", "close"]])

    def test_a_missing_jq_is_a_refusal(self):
        import cli_close_released as cr
        with mock.patch.object(cr.shutil, "which", return_value=None):
            self.assertNotEqual(cr._default_guard("gh issue close 1 -R a/b -c x"), 0)

    def test_an_epic_or_an_open_checklist_is_kept(self):
        for title, body in (("Epic: Granč ERP — Pokladňa", "x"),
                            ("Fix", "plan\n- [x] a\n- [ ] b")):
            with self.subTest(title=title):
                rec = Recorder()
                rec.issues = {10884: (title, body)}
                self.state = {}
                out = self._run(rec)
                self.assertEqual(out["kept"] + out.get("closeout", []), [10884])
                self.assertFalse([c for c in rec.calls if c[:2] == ["issue", "close"]])

    def test_a_refusal_is_remembered_for_a_day(self):
        rec = Recorder(guard_rc=2)
        self._run(rec)
        rec2 = Recorder(guard_rc=0)
        out = self._run(rec2)
        self.assertFalse([c for c in rec2.calls if c[0] == "GUARD"])
        self.assertEqual(out["skipped"], [10884])

    def test_one_run_closes_at_most_the_cap(self):
        import cli_close_released as cr
        rec = Recorder()
        owed = [(n, "t") for n in range(1, cr.MAX_PER_RUN + 6)]
        out = self._run(rec, owed=owed)
        self.assertEqual(len(out["closed"]), cr.MAX_PER_RUN)


class CloseOutOwed(unittest.TestCase):
    """Live 3.12.: 24 of david3's 25 C rows carry open checklist lines (the fix is
    live, the close-out steps were never ticked). Those are the stream's work:
    stream-wait must refuse to idle and list them; epics never block it."""

    def test_open_checklist_rows_are_reported_apart_from_epics(self):
        import cli_close_released as cr
        rec = Recorder()
        rec.issues = {1: ("Epic: big", "x"), 2: ("Fix", "- [ ] read back")}
        out = cr.close_owed([(1, "e"), (2, "f")], FACTS, "a/b", apply=True, gh_fn=rec.gh,
                            guard_fn=rec.guard, issue_fn=rec.issue, state={})
        self.assertEqual(out["kept"], [1])
        self.assertEqual(out["closeout"], [2])

    def test_stream_wait_refuses_while_close_out_is_owed(self):
        import cli_stream_wait as sw
        args = mock.Mock(interval=60, max=120)
        with mock.patch.object(sw, "_repo_root", return_value="/r"), \
                mock.patch.object(sw, "is_core", return_value=False), \
                mock.patch.object(sw, "close_owed_rows",
                                  return_value=([(2, "Fix")], ["#2 close-out owed"])), \
                mock.patch.object(sw, "idle_gate", return_value=(0, [])), \
                mock.patch.object(sw, "wait_for_change") as waited:
            rc = sw.run(args)
        self.assertEqual(rc, 3)
        waited.assert_not_called()


class InstanceName(unittest.TestCase):
    def test_the_deploy_row_key_instance_names_the_instance(self):
        import cli_close_released as cr
        facts = {"ts": _time.time(), "deploy": {"ts": _time.time(), "decl": {"instances": [
            {"instance": "slovnormal", "prod_version": "2.696.0", "main_version": "2.699.0"}]}}}
        self.assertIn("slovnormal: PROD 2.696.0", cr.evidence(facts))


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
        with mock.patch.object(sw, "_repo_root", return_value="/r"), \
                mock.patch.object(sw, "is_core", return_value=False), \
                mock.patch.object(sw, "close_owed_rows", side_effect=lambda root: order.append("close") or ([], [])), \
                mock.patch.object(sw, "idle_gate", side_effect=lambda root, core: order.append("gate") or (1, [])), \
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
