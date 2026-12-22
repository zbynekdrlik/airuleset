"""The process helpers of `session-shrink` (#1434): a pid counts only with its start time."""
import json
import os
import signal
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import cli_session_live as rs  # noqa: E402

SID = "4d877a2a-0000-4000-8000-000000001434"


def _start(pid):
    with open("/proc/%d/stat" % pid) as fh:
        return fh.read().rsplit(")", 1)[1].split()[19]


class ProcIdentity(unittest.TestCase):
    def test_reads_state_and_start_time_of_a_live_process(self):
        st, start = rs.proc_identity(os.getpid())
        self.assertIn(st, ("R", "S", "D"))
        self.assertEqual(start, _start(os.getpid()))

    def test_a_missing_pid_is_none(self):
        self.assertIsNone(rs.proc_identity(2 ** 22 + 7))
        self.assertIsNone(rs.proc_identity("x"))

    def test_a_comm_with_parens_and_spaces_parses(self):
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, "42"))
            with open(os.path.join(d, "42", "stat"), "w") as fh:
                fh.write("42 (a ) b) S 1 " + " ".join(str(i) for i in range(2, 30)) + "\n")
            self.assertEqual(rs.proc_identity(42, proc_dir=d), ("S", "19"))


class Holders(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.home = d.name
        os.makedirs(os.path.join(d.name, ".claude", "sessions"))
        self.child = subprocess.Popen(["sleep", "60"])
        self.addCleanup(self.child.wait)
        self.addCleanup(self.child.kill)

    def record(self, name, text):
        Path(self.home, ".claude", "sessions", name).write_text(text)

    def test_a_record_counts_only_for_its_own_process(self):
        pid, start = self.child.pid, rs.proc_identity(self.child.pid)[1]
        self.record("1.json", json.dumps({"sessionId": SID, "pid": pid, "procStart": start}))
        self.record("2.json", json.dumps({"sessionId": SID, "pid": os.getpid(), "procStart": "1"}))
        self.record("3.json", json.dumps({"sessionId": "another", "pid": os.getpid()}))
        self.assertEqual(rs.session_pids(self.home, SID), [pid])
        self.assertEqual(rs.session_pids(self.home, SID, but=pid), [])

    def test_an_unreadable_record_of_a_live_process_counts(self):
        self.record("%d.json" % self.child.pid, "{")
        self.assertEqual(rs.session_pids(self.home, SID), [str(self.child.pid)])

    def test_a_recycled_pid_gets_no_signal(self):
        rs._signal(self.child.pid, "1", signal.SIGKILL, "/proc")
        self.assertIsNone(self.child.poll())
        rs._signal(self.child.pid, rs.proc_identity(self.child.pid)[1], signal.SIGKILL, "/proc")
        self.assertEqual(self.child.wait(10), -signal.SIGKILL)


if __name__ == "__main__":
    unittest.main()
