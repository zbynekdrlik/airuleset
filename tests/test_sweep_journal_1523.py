"""#1523 (dev1, 22.12.2026): 35 watchdogs wrote 11,235 journal lines in 10 minutes, 5,110 of them
`job start:`, 3,000 about projects of other accounts. The running job now stands in a file in
memory; the journal gets it only after a sweep was killed, or when a job was slow."""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import model_fallback  # noqa: E402
from watchdog import checkout_freshness, compact  # noqa: E402
from watchdog.sweep_journal import SweepJournal  # noqa: E402


class Journal(unittest.TestCase):
    def setUp(self):
        self.dir = self.enterContext(tempfile.TemporaryDirectory())
        self.lines = []

    def sweep(self, *lines, end=True):
        j = SweepJournal(self.lines.append, runtime_dir=self.dir)
        for ln in lines:
            j(ln)
        if end:
            j.close()
        return self.lines

    def test_a_fast_sweep_writes_no_job_lines(self):
        self.assertEqual(self.sweep("job start: a at 0s", "a -> did it", "job start: b at 1s"), ["a -> did it"])
        self.assertEqual(list(Path(self.dir).iterdir()), [])

    def test_a_slow_job_is_named_with_its_time(self):
        self.sweep("job start: a at 0s", "job start: disk_guard at 1s", "job start: c at 9s")
        self.assertEqual(self.lines, ["slow job: disk_guard 8s"])

    def test_the_job_a_kill_hit_is_named_by_the_next_sweep(self):
        """systemd ends a sweep after two minutes; "Failed with result 'timeout'" names nobody (#1041)."""
        self.sweep("job start: a at 0s", "job start: net_drift_alarm at 3s", end=False)
        self.assertEqual(self.lines, [])
        self.sweep("sweep: calm")
        self.assertEqual(self.lines, ["previous sweep ended inside job net_drift_alarm (started at 3s)", "sweep: calm"])
        self.lines.clear()
        self.assertEqual(self.sweep("sweep: calm"), ["sweep: calm"])

    def test_without_a_runtime_directory_the_lines_stay_in_the_journal(self):
        j = SweepJournal(self.lines.append, runtime_dir=str(Path(self.dir) / "missing"))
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
            t.write_text('{"type": "assistant", "message": {"model": "claude-opus-5-6", "content": []}}\n')
            Path(str(t) + model_fallback.CHOICE_SUFFIX).write_text("claude-opus-5-5\n")
            self.assertEqual(model_fallback.tail_state(t), model_fallback.tail_state(str(t)))
            self.assertEqual(model_fallback.tail_state(t)["chosen"], "claude-opus-5-5")


if __name__ == "__main__":
    unittest.main()
