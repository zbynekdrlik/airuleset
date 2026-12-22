"""#1523 (dev1, 22.12.2026): 35 watchdogs wrote 11,235 journal lines in 10 minutes, 5,110 of them
`job start:`, 3,000 about projects of other accounts. The running job now stands in a file in
memory; the journal gets it only after a sweep was killed, or when a job was slow."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import model_fallback  # noqa: E402
from watchdog import checkout_freshness, compact, sweep_journal  # noqa: E402


class Journal(unittest.TestCase):
    def setUp(self):
        self.dir = self.enterContext(tempfile.TemporaryDirectory())
        self.mark = Path(self.dir) / (sweep_journal.MARK_NAME + ".999999999")      # a killed sweep's
        self.lines, self.now = [], 0

    def sweep(self, *steps, end=True, **kw):
        """`steps` are lines, or seconds that pass between them."""
        j = sweep_journal.SweepJournal(self.lines.append, runtime_dir=self.dir, clock=lambda: self.now, **kw)
        for s in steps:
            if isinstance(s, int):
                self.now += s
            else:
                j(s)
        if end:
            j.close()
        return self.lines

    def test_a_fast_sweep_writes_no_job_lines(self):
        self.assertEqual(self.sweep("job start: a at 0s", "a -> did it", 4, "job start: b at 4s"), ["a -> did it"])
        self.assertEqual(list(Path(self.dir).iterdir()), [])

    def test_a_slow_job_is_named_with_its_time_the_first_and_the_last_too(self):
        self.sweep(60, "job start: a at 60s", 1, "job start: disk_guard at 61s", 8, "job start: c at 69s", 5)
        self.assertEqual(self.lines, ["slow job: before-the-jobs 60s", "slow job: disk_guard 8s", "slow job: c 5s"])

    def test_the_job_a_kill_hit_is_named_by_the_next_sweep(self):
        """systemd ends a sweep after two minutes; "Failed with result 'timeout'" names nobody (#1041)."""
        self.killed("job start: a at 0s", "job start: net_drift_alarm at 3s")
        self.assertEqual(self.lines, [])
        self.sweep("sweep: calm")
        self.assertEqual(self.lines, ["previous sweep ended inside job net_drift_alarm (started at 3s)", "sweep: calm"])
        self.lines.clear()
        self.assertEqual(self.sweep("sweep: calm"), ["sweep: calm"])

    def killed(self, *steps):
        """A sweep in a process that is gone afterwards."""
        self.sweep(*steps, end=False)
        (Path(self.dir) / ("%s.%d" % (sweep_journal.MARK_NAME, os.getpid()))).rename(self.mark)

    def test_a_sweep_killed_before_its_first_job_is_named_too(self):
        self.killed()
        self.assertIn("inside job before-the-jobs", self.sweep()[0])

    def test_two_sweeps_at_once_keep_apart(self):
        """A manual `watchdog --once` next to a hung timer sweep took its mark, and the kill named nobody."""
        other = Path(self.dir) / ("%s.%d" % (sweep_journal.MARK_NAME, os.getppid()))
        other.write_text("%s hung_job 3" % sweep_journal._started(os.getppid()))
        self.assertEqual(self.sweep("job start: a at 0s"), [])
        self.assertTrue(other.exists())

    def test_a_reused_process_id_is_not_the_old_sweep(self):
        other = Path(self.dir) / ("%s.%d" % (sweep_journal.MARK_NAME, os.getppid()))
        other.write_text("1 hung_job 3")
        self.assertEqual(self.sweep(), ["previous sweep ended inside job hung_job (started at 3s)"])
        self.assertFalse(other.exists())

    def test_a_dry_run_leaves_every_mark(self):
        self.mark.write_text("1 hung_job 3")
        self.assertEqual(self.sweep("job start: a at 0s", dry_run=True), ["job start: a at 0s"])
        self.assertTrue(self.mark.exists())

    def test_a_broken_mark_never_stops_the_watchdog(self):
        for text in (b"", b"x", b"1 2", b"\xff \xff \xff", b"1 2 3 4"):
            self.mark.write_bytes(text)
            self.lines.clear()
            self.assertEqual(self.sweep("sweep: calm")[-1], "sweep: calm", text)
            self.assertFalse(self.mark.exists(), text)
        self.mark.mkdir()
        self.assertEqual(self.sweep("sweep: calm")[-1], "sweep: calm")
        (Path(self.dir) / ("%s.%d" % (sweep_journal.MARK_NAME, os.getpid()))).mkdir()       # cannot be written
        self.assertIn("job start: a at 0s", self.sweep("job start: a at 0s"))

    def test_without_a_runtime_directory_the_lines_stay_in_the_journal(self):
        j = sweep_journal.SweepJournal(self.lines.append, runtime_dir=str(Path(self.dir) / "missing"))
        j("job start: a at 0s")
        j.close()
        self.assertEqual(self.lines, ["job start: a at 0s"])


class Sources(unittest.TestCase):
    def test_projects_of_other_accounts_are_one_number(self):
        def discover(home, skipped=None, **kw):
            skipped += ["registry:p%d /home/x/devel/p%d absent under this account" % (i, i) for i in range(38)]
            return []
        with mock.patch.object(checkout_freshness, "discover_checkouts", discover):
            lines = checkout_freshness.skip_lines([]) + checkout_freshness.skip_lines(["a", "b"])
        self.assertEqual(lines, ["checkout-freshness: 2 registry project(s) are not under this account"])

    def test_nothing_says_every_minute_that_compacts_are_gone(self):
        self.assertEqual(compact.compact_sweep(1.0, run=None), [])


class ModelChoice(unittest.TestCase):
    def test_a_path_object_works_like_its_string(self):
        """`model-restore error: TypeError(PosixPath + str)` on 20 accounts since #1454."""
        with tempfile.TemporaryDirectory() as d:
            t = Path(d) / "s.jsonl"
            t.write_text('{"type": "assistant", "message": {"model": "claude-opus-4-8", "content": []}}\n')
            Path(str(t) + model_fallback.FALLBACK_SUFFIX).write_text('{"to": "claude-opus-4-8"}')
            self.assertEqual(model_fallback.tail_state(t), model_fallback.tail_state(str(t)))
            self.assertEqual(model_fallback.tail_state(t)["marker"], {"to": "claude-opus-4-8"})


if __name__ == "__main__":
    unittest.main()
