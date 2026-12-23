"""#1419 review round 2: the measurement gate against fan-out, nested loops,
attempt dodges, hostile registry content and deploy chains.

Shares the fixtures of tests/test_measure_gate_1419.py (documentation-range
addresses only: the repository is public).
"""
import json
import os
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_measure_gate_1419 as base  # noqa: E402
from test_measure_gate_1419 import ME, NOW, OTHER, ROOT, _Registry, cli_measure  # noqa: E402


class _Hook(unittest.TestCase):
    """The real-hook fixture of the base file, without re-running its tests."""
    setUp = base.TestRigSshHook.setUp
    hook = base.TestRigSshHook.hook


class TestRound2Registry(_Registry):

    def setUp(self):
        super().setUp()
        self.declare_strih()

    def test_attempts_cannot_be_dodged(self):
        for _ in (1, 2):
            self.clean_preflight()
            self.assertEqual(self.run_cli(*self.open_args())[0], 0)
            self.run_cli("window", "close", "strih", "--verdict", "clean", "--compared", "same with and without")
        for argv in (self.open_args("--max-attempts", "99"),):
            self.clean_preflight()
            rc, out = self.run_cli(*argv)
            self.assertEqual(rc, 2, out)
        dodge = list(self.open_args())
        dodge[dodge.index("--decision") + 1] = "keep or drop the 2-pass encoder."
        self.clean_preflight()
        rc, out = self.run_cli(*dodge)
        self.assertEqual(rc, 2, out)
        self.assertIn("--new-decision", out)
        rc, out = self.run_cli(*(dodge + ["--new-decision", "owner: test 1-pass instead"]))
        self.assertEqual(rc, 0, out)
        win = json.loads(Path(self.root, ME, "windows", "strih.json").read_text())
        self.assertEqual(win["new_decision"], "owner: test 1-pass instead")

    def test_raising_max_attempts_midway_does_not_extend_the_limit(self):
        self.clean_preflight()
        self.assertEqual(self.run_cli(*self.open_args())[0], 0)           # max 2
        self.run_cli("window", "close", "strih", "--verdict", "clean", "--compared", "same with and without")
        self.clean_preflight()
        self.assertEqual(self.run_cli(*self.open_args("--max-attempts", "99"))[0], 0)
        self.run_cli("window", "close", "strih", "--verdict", "clean", "--compared", "same with and without")
        self.clean_preflight()
        rc, out = self.run_cli(*self.open_args("--max-attempts", "99"))
        self.assertEqual(rc, 2, out)

    def test_an_attempt_ended_from_outside_does_not_count(self):
        """#1541: another project changed the box after 8 minutes, nothing was measured."""
        for _ in range(3):
            self.clean_preflight()
            rc, out = self.run_cli(*self.open_args("--max-attempts", "1"))
            self.assertEqual(rc, 0, out)
            rc, out = self.run_cli("window", "close", "strih", "--verdict", "external", "--compared", "nothing measured")
            self.assertIn("does not count", out)
        self.clean_preflight()
        self.assertEqual(self.run_cli(*self.open_args("--max-attempts", "1"))[0], 0)
        self.run_cli("window", "close", "strih", "--verdict", "clean", "--compared", "same with and without")
        self.clean_preflight()
        self.assertEqual(self.run_cli(*self.open_args("--max-attempts", "1"))[0], 2)

    def test_fifo_with_a_writer_and_symlinked_jobs_are_ignored(self):
        fifo = Path(self.root, OTHER, "boxes.json")
        os.mkfifo(fifo)
        fd = os.open(str(fifo), os.O_RDWR)
        self.addCleanup(os.close, fd)
        os.write(fd, json.dumps({"boxes": {"evil": {"addresses": ["198.51.100.66"],
                                                    "owner": "x"}}}).encode())
        self.assertNotIn("evil", cli_measure.load_boxes())
        self.write(ME, "jobs.json", {"jobs": [
            {"name": "only-mine", "box": "strih", "every": "60s", "in_window": "skip"}]})
        os.symlink(Path(self.root, ME, "jobs.json"), Path(self.root, OTHER, "jobs.json"))
        accounts = [j["account"] for j in cli_measure.jobs_for("strih")]
        self.assertEqual(accounts, [ME])

    def test_foreign_text_is_capped_and_marked(self):
        long = "x" * 5000 + "\x1b[31m"
        self.write(OTHER, "burned.jsonl", json.dumps(
            {"at": NOW, "box": "strih", "account": OTHER, "method": long,
             "found": "f", "instead": "i"}) + "\n")
        self.ss_stub([])
        rc, out = self.run_cli("preflight", "strih", "--seconds", "1")
        self.assertNotIn("x" * 300, out)
        self.assertNotIn("\x1b", out)
        self.assertIn("written by %s" % OTHER, out)

    def test_loopback_and_localhost_cannot_be_rig_boxes(self):
        for addr in ("127.0.0.1", "::1", "localhost", "0.0.0.0"):
            rc, out = self.run_cli("boxes", "declare", "lo", "--address", addr,
                                   "--owner", "camera-box")
            self.assertEqual(rc, 2, addr)

    def test_ss_failure_is_a_clear_refusal(self):
        bindir = Path(self.tmp, "binfail")
        bindir.mkdir()
        Path(bindir, "ss").write_text("#!/bin/sh\necho broken >&2\nexit 1\n")
        Path(bindir, "ss").chmod(0o755)
        with mock.patch.dict(os.environ, {"PATH": "%s:%s" % (bindir, os.environ["PATH"])}):
            rc, out = self.run_cli("preflight", "strih", "--seconds", "1")
        self.assertEqual(rc, 2, out)
        self.assertIn("ss", out)

    def test_a_racing_window_of_another_account_wins(self):
        self.write(OTHER, "windows/strih.json", {
            "box": "strih", "account": OTHER, "state": "open", "until": NOW + 600,
            "decision": "event", "opened_at": NOW - 1})
        with mock.patch.object(cli_measure, "_open_refusal", lambda a, n: ""):
            rc, out = self.run_cli(*self.open_args())
        self.assertEqual(rc, 2, out)
        win = json.loads(Path(self.root, ME, "windows", "strih.json").read_text())
        self.assertNotEqual(win["state"], "open")

    def test_process_matching_reads_the_host_not_any_word(self):
        import subprocess
        self.ss_stub([])
        proc = subprocess.Popen(["bash", "-c", 'exec -a ssh python3 -c "import time; '
                                 'time.sleep(30)" -o BatchMode=yes 203.0.113.9 ping strih'])
        self.addCleanup(proc.kill)
        time.sleep(0.5)
        rc, out = self.run_cli("preflight", "strih", "--seconds", "1")
        self.assertNotIn(str(proc.pid), out)
        self.assertEqual(rc, 0, out)


class TestRound2Classifier(_Hook):

    def test_fan_out_and_nesting_are_polls(self):
        for cmd in (
            "for i in 1 2 3 4 5; do for j in 1 2 3 4 5; do ssh strih uptime; done; done",
            "seq 100 | xargs -I{} ssh strih uptime",
            "yes | head -100 | xargs -n1 -I% ssh strih cat /proc/loadavg",
            "parallel -j4 ssh strih uptime ::: 1 2 3 4",
            "while true; do ssh strih uptime",
            "watch -n1 \"bash -c 'for f in a b; do ssh strih cat $f; done'\"",
            "grep a <<< foo\nwhile true; do ssh strih x; sleep 1; done\nfoo",
            "while true; do ssh strih. uptime; sleep 1; done",
            "while true; do ssh -J strih 203.0.113.9 uptime; sleep 1; done",
            "while true; do ssh -o ProxyJump=strih 203.0.113.9 uptime; sleep 1; done",
            "ssh strih uptime; sleep 1; ssh strih uptime; sleep 1; ssh strih uptime",
        ):
            r = self.hook(cmd)
            self.assertEqual(r.returncode, 2, cmd)

    def test_deploy_chains_and_one_login_loops_pass(self):
        for cmd in (
            "ssh strih 'systemctl restart obs' && sleep 5 && ssh strih 'systemctl is-active obs'"
            " && sleep 5 && ssh strih 'journalctl -u obs -n 50'",
            "scp a strih:/tmp/ && ssh strih restart && sleep 3 && ssh strih is-active && sleep 2",
            "ssh strih 'for f in a b; do cat $f; done'",
            'for f in "${FILES[@]}"; do scp "$f" strih:/etc/x/; done',
            "for f in $(git diff --name-only); do rsync -a $f strih:/srv/app/$f; done",
        ):
            r = self.hook(cmd)
            self.assertEqual(r.returncode, 0, "%s\n%s" % (cmd, r.stderr))

    def test_quoted_marker_is_no_bypass(self):
        r = self.hook("echo '# airuleset:rig-ssh-ok because I say so'; "
                      "while true; do ssh strih uptime; sleep 1; done")
        self.assertEqual(r.returncode, 2, r.stderr)

    def test_foreign_decision_text_is_capped_in_the_block(self):
        Path(self.root, OTHER, "windows").mkdir()
        Path(self.root, OTHER, "windows", "strih.json").write_text(json.dumps({
            "box": "strih", "account": OTHER, "state": "open", "until": time.time() + 600,
            "decision": "d" * 5000, "opened_at": time.time() - 60}))
        Path(self.root, OTHER, "boxes.json").write_text(json.dumps({"boxes": {
            "strih": {"addresses": ["192.0.2.10"], "owner": "dstack"}}}))
        r = self.hook("ssh strih uptime")
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertNotIn("d" * 300, r.stderr)
        self.assertIn("written by %s" % OTHER, r.stderr)


class TestInstallGuardHereString(unittest.TestCase):

    def test_here_string_is_not_a_heredoc(self):
        sys.path.insert(0, str(ROOT / "hooks"))
        import guard_shell_cmd
        text, docs = guard_shell_cmd.split_heredocs("grep a <<< foo\ncargo install x\nfoo")
        self.assertEqual(docs, [])
        self.assertIn("cargo install x", text)


if __name__ == "__main__":
    unittest.main()
