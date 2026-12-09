"""#1451: a drain exhausted three times in a row reaches a session as a ticket.

david3@subdev (7.12.2026): ``drain_exhausted_streak`` 12, ``quota_drain`` 99 -> 99:
the guard knew for 12 runs that it freed nothing, and only the owner's footer
showed it. Now the box writes ``~/.claude/disk-guard/exhausted.json`` (streak, fs
and quota %, skipped rungs, the home's top directories) while the streak is >= 3;
the controller's hourly fleet fetch reads it, and ONE airuleset ticket per box is
filed, or commented on once a day, naming the accounts and their directories.
"""
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import airuleset
import watchdog as wd
from watchdog import disk_guard_exhausted as dge
from watchdog import disk_guard_post as dgp

NOW = 1796846757.0
TOP = [{"path": "/home/david3/tmp", "bytes": 14 << 30},
       {"path": "/home/david3/cycles-wt", "bytes": 8 << 30}]


def _record(streak=4, ts=NOW, worst=91, quota=99):
    return {"ts": ts, "streak": streak, "worst_pct": worst, "quota_pct": quota,
            "user": "david3", "skipped_rungs": [{"rung": "scratch", "path": "/x",
                                                 "reason": "live"}],
            "consumers": TOP, "consumers_ts": ts}


class TestBoxRecord(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        (self.home / ".claude" / "disk-guard").mkdir(parents=True)
        self.du = mock.Mock(return_value=TOP)

    def write(self, streak, now=NOW, quota=99):
        post = {"drain_exhausted_streak": streak, "worst_pct": 91}
        status = {"quota_pct": quota, "drain_skipped_rungs": []}
        dge.write_record(str(self.home), now, post, status, du_fn=self.du)

    def test_streak_three_writes_the_record_with_top_directories(self):
        self.write(2)
        self.assertIsNone(dge.read_record(str(self.home)))
        self.write(3)
        rec = dge.read_record(str(self.home))
        self.assertEqual((rec["streak"], rec["worst_pct"], rec["quota_pct"]), (3, 91, 99))
        self.assertEqual(rec["consumers"], TOP)
        self.du.assert_called_once_with(str(self.home))

    def test_the_directory_walk_is_reused_for_six_hours(self):
        self.write(3)
        self.write(4, now=NOW + 3600)
        self.assertEqual(self.du.call_count, 1)
        self.write(5, now=NOW + 7 * 3600)
        self.assertEqual(self.du.call_count, 2)
        self.assertEqual(dge.read_record(str(self.home))["streak"], 5)

    def test_a_drain_that_frees_space_removes_the_record(self):
        self.write(3)
        self.write(0)
        self.assertIsNone(dge.read_record(str(self.home)))

    def test_the_post_drain_bookkeeping_writes_it(self):
        dg_dir = self.home / ".claude" / "disk-guard"
        (dg_dir / "status.json").write_text(json.dumps({"drain_exhausted_streak": 2}))
        status = {"worst_pct": 91, "quota_pct": 95, "drain_skipped_rungs": []}
        post = {"worst_pct": 91, "level": "critical", "ts": NOW}
        with mock.patch.object(dge, "top_dirs", return_value=TOP), \
                mock.patch("watchdog.disk_guard_worktrees.effective_critical_pct",
                           return_value=90):
            dgp._record_exhausted(status, post, str(self.home), None, False)
        self.assertEqual(post["drain_exhausted_streak"], 3)
        self.assertEqual(dge.read_record(str(self.home))["consumers"], TOP)

    def test_top_dirs_ranks_the_homes_directories_by_size(self):
        out = ("4\t%s/a/b\n900\t%s/tmp/x\n1000\t%s/tmp\n2000\t%s\n"
               % ((self.home,) * 4))
        run = mock.Mock(return_value=mock.Mock(returncode=0, stdout=out, stderr=""))
        rows = dge.top_dirs(str(self.home), run=run)
        self.assertEqual(rows[0], {"path": "%s/tmp" % self.home, "bytes": 1000 * 1024})
        self.assertNotIn(str(self.home), [r["path"] for r in rows])
        argv = run.call_args[0][0]
        self.assertEqual(argv[:4], ["du", "-x", "-k", "-d"])


class _Gh:
    def __init__(self, open_issues=()):
        self.calls, self.open = [], list(open_issues)

    def __call__(self, argv):
        self.calls.append(argv)
        if argv[:2] == ["issue", "list"]:
            return 0, json.dumps(self.open)
        if argv[:2] == ["issue", "create"]:
            return 0, "https://github.com/zbynekdrlik/airuleset/issues/9999\n"
        return 0, ""

    def kinds(self):
        return [c[1] for c in self.calls if c[1] != "list"]


class TestControllerTicket(unittest.TestCase):
    def test_a_box_with_streak_three_gets_one_new_ticket(self):
        gh, state = _Gh(), {}
        logs = dge.escalate_fleet(NOW, state, {"david3@subdev": _record(),
                                               "david1@subdev": _record(streak=2)}, gh_fn=gh)
        self.assertEqual(gh.kinds(), ["create"])
        argv = gh.calls[-1]
        title = argv[argv.index("--title") + 1]
        body = argv[argv.index("--body") + 1]
        self.assertEqual(title, "disk-guard: drain exhausted on subdev")
        self.assertIn("david3", body)
        self.assertNotIn("david1", body)
        self.assertIn("/home/david3/tmp", body)
        self.assertIn("Impact:", body)
        self.assertIn("zbynekdrlik/airuleset", argv)
        self.assertTrue(any("subdev" in ln for ln in logs), logs)

    def test_the_same_day_files_nothing_more_and_the_next_day_comments(self):
        gh, state = _Gh(), {}
        dge.escalate_fleet(NOW, state, {"david3@subdev": _record()}, gh_fn=gh)
        dge.escalate_fleet(NOW + 3600, state, {"david3@subdev": _record()}, gh_fn=gh)
        self.assertEqual(gh.kinds(), ["create"])
        gh.open = [{"number": 9999, "title": "disk-guard: drain exhausted on subdev"}]
        dge.escalate_fleet(NOW + 86400, state, {"david3@subdev": _record(ts=NOW + 86400)},
                           gh_fn=gh)
        self.assertEqual(gh.kinds(), ["create", "comment"])
        self.assertIn("9999", gh.calls[-1])

    def test_a_stale_record_or_a_low_streak_files_nothing(self):
        gh = _Gh()
        dge.escalate_fleet(NOW, {}, {"david3@subdev": _record(ts=NOW - 7 * 3600),
                                     "dev2": _record(streak=2), "x": None}, gh_fn=gh)
        self.assertEqual(gh.calls, [])

    def test_a_gh_failure_is_retried_next_run(self):
        state = {}

        def broken(argv):
            return 1, ""
        dge.escalate_fleet(NOW, state, {"david3@subdev": _record()}, gh_fn=broken)
        gh = _Gh()
        dge.escalate_fleet(NOW + 3600, state, {"david3@subdev": _record()}, gh_fn=gh)
        self.assertEqual(gh.kinds(), ["create"])

    def test_a_dry_run_files_nothing(self):
        gh, state = _Gh(), {}
        logs = dge.escalate_fleet(NOW, state, {"david3@subdev": _record()}, gh_fn=gh,
                                  dry_run=True)
        self.assertEqual(gh.calls, [])
        self.assertEqual(state, {})
        self.assertTrue(logs)

    def test_the_default_gh_refuses_under_pytest(self):
        with self.assertRaises(RuntimeError):
            dge.default_gh(["issue", "list"])


class TestFleetTransport(unittest.TestCase):
    REMOTE = {"name": "david3@subdev", "host": "5.6.7.8", "user": "david3",
              "repo_path": "~/devel/airuleset"}

    def test_the_one_fleet_ssh_command_also_reads_the_record(self):
        cmd = airuleset._fleet_remote_cmd(self.REMOTE)[-1]
        self.assertIn("tail -n 1 ~/.claude/burn-history/snapshots.jsonl", cmd)
        self.assertIn(dge.SECTION_MARKER, cmd)
        self.assertIn("~/.claude/disk-guard/exhausted.json", cmd)

    def test_a_fresh_row_carries_the_record(self):
        ts = "2026-07-25T17:00:00+00:00"
        row = {"ts": ts, "host": "subdev", "usd": 1.5, "msgs": 3, "avg_ctx": 2,
               "by_model": {}}
        out = (json.dumps(row) + "\n===AIRULESET-FLEET-CACHE===\n{}\n"
               + dge.SECTION_MARKER + "\n" + json.dumps(_record()) + "\n")
        with mock.patch("subprocess.run",
                        return_value=mock.Mock(returncode=0, stdout=out, stderr="")):
            got = airuleset._fleet_remote_row(self.REMOTE, airuleset._hour_bucket_of_ts(ts))
        self.assertEqual(got["usd"], 1.5)
        self.assertEqual(got["disk"]["streak"], 4)

    def test_the_fleet_job_hands_the_records_to_the_escalation(self):
        seen = {}
        with tempfile.TemporaryDirectory() as td:
            snap = Path(td) / "snapshots.jsonl"
            snap.write_text("")
            now = time.mktime((2026, 7, 25, 18, 10, 0, 0, 0, -1))
            hb = int(now // 3600) - 1
            ts = time.strftime("%Y-%m-%dT%H:00:00+00:00", time.gmtime(hb * 3600))
            rows = {"david3@subdev": {"ts": ts, "host": "subdev", "usd": 1.0, "msgs": 1,
                                      "avg_ctx": 1, "by_model": {}, "disk": _record()}}
            wd.fleet_burn_job(now, {}, [], lambda *a, **k: None,
                              fetch=lambda hs, b: rows, local_snapshot_path=snap,
                              fleet_path=Path(td) / "fleet.jsonl",
                              disk_escalate_fn=lambda n, s, recs: seen.update(recs) or [])
            line = json.loads((Path(td) / "fleet.jsonl").read_text())
        self.assertEqual(seen["david3@subdev"]["streak"], 4)
        self.assertNotIn("disk", line["per_host"]["david3@subdev"])


if __name__ == "__main__":
    unittest.main()
