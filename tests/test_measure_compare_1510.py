"""#1510 (owner 22.12.2026: "ci meranie nesposobuje vypadky ktore sa meraju"): a verdict needs the
effect with and without the measuring tool, and the rule loads on an HTTP poll loop against a rig
address and on a trace tool started through the fleet gateway."""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_measure_gate_1419 import INJECTOR, ME, ROOT, RULE, TOPIC, _Registry  # noqa: E402

LOOP = "while true; do curl -s http://10.77.9.201:8920/api/status >> /tmp/s.jsonl; sleep 10; done"


class TestVerdictNeedsTheComparison(_Registry):
    def setUp(self):
        super().setUp()
        self.declare_strih()
        self.clean_preflight()
        self.assertEqual(self.run_cli(*self.open_args())[0], 0)

    def close(self, *extra):
        return self.run_cli("window", "close", "strih", "--verdict", *extra)

    def window(self):
        return json.loads(Path(self.root, ME, "windows", "strih.json").read_text())

    def test_clean_and_external_are_refused_without_it(self):
        for verdict in ("clean", "external"):
            for extra in ((), ("--compared", "  ")):
                rc, out = self.close(verdict, *extra)
                self.assertEqual(rc, 2, out)
                self.assertIn("--compared", out)
                self.assertEqual(self.window()["state"], "open")
        self.assertIn("--compared", self.run_cli("window", "close", "strih")[1])
        self.now += 2 * 3600
        self.clean_preflight()
        self.assertIn("--compared", self.run_cli(*self.open_args())[1], "the hint for an expired window")

    def test_the_two_numbers_are_kept_with_the_verdict(self):
        rc, out = self.close("external", "--compared", "0.605 missed per window with a poll, 0.599 without")
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.window()["compared"], "0.605 missed per window with a poll, 0.599 without")

    def test_self_disturbed_already_says_what_it_found(self):
        rc, out = self.close("self-disturbed", "--burned-method", "ssh poll", "--found", "35 logins",
                             "--instead", "passive count")
        self.assertEqual(rc, 0, out)


class TestTheRuleReachesTheSession(unittest.TestCase):
    def fires(self, tool, tool_input):
        tmp = tempfile.mkdtemp(prefix="inject-1510-")
        self.addCleanup(shutil.rmtree, tmp, True)
        payload = json.dumps({"session_id": "s1510-" + uuid.uuid4().hex, "tool_name": tool, "tool_input": tool_input})
        r = subprocess.run(["bash", str(INJECTOR)], input=payload, capture_output=True, text=True,
                           env=dict(os.environ, HOME=tmp, TMPDIR=tmp))
        return TOPIC in r.stdout.replace('\\"', '"')

    def test_on_a_poll_loop_typed_or_written(self):
        py = "import time, requests\nwhile True:\n    requests.get('http://10.77.9.21:8920/x')\n    time.sleep(10)\n"
        self.assertTrue(self.fires("Bash", {"command": LOOP}))
        self.assertTrue(self.fires("Write", {"file_path": "/tmp/x/poll.sh", "content": "#!/bin/bash\n" + LOOP}))
        self.assertTrue(self.fires("Write", {"file_path": "/tmp/x/poll.py", "content": py}))
        for ending in ("    if time.time() > end: break\n", "    except KeyboardInterrupt: break\n"):
            self.assertTrue(self.fires("Write", {"file_path": "/tmp/x/poll.py", "content": py + ending}), ending)

    def test_not_on_a_single_read_a_wait_or_another_host(self):
        for command in ("curl -s http://10.77.9.201:8920/api/status",
                        "for h in 10.77.9.21 10.77.9.22; do curl -s http://$h/version; done",
                        "for i in $(seq 30); do curl -sf http://10.77.9.21/health && break; sleep 2; done",
                        "for i in $(seq 30); do if curl -sf http://10.77.9.21/health; then exit 0; fi; sleep 2; done",
                        "until curl -sf http://10.77.9.21/health; do sleep 2; done",
                        "while ! curl -sf http://10.77.9.21/health; do sleep 2; done",
                        "sleep 5; curl -s http://10.77.9.21/health  # wait for the restart",
                        LOOP.replace("10.77.9.201", "app.example.com")):
            with self.subTest(command=command):
                self.assertFalse(self.fires("Bash", {"command": command}))
        self.assertFalse(self.fires("Write", {"file_path": "/tmp/x/notes.md", "content": LOOP}))
        wait = "for i in $(seq 30); do\n  curl -sf http://10.77.9.21/health && break\n  sleep 2\ndone\n"
        self.assertFalse(self.fires("Write", {"file_path": "/tmp/x/deploy.sh", "content": wait}))

    def test_on_a_trace_or_counter_tool_through_the_fleet(self):
        def call(command):
            return self.fires("mcp__fleet__Call", {"machine": "win-resolume", "tool": "Shell",
                                                   "arguments": {"command": command}})
        poll = "while ($true) { Invoke-RestMethod http://127.0.0.1:8920/api/status; Start-Sleep 10 }"
        for command in ("logman start gpu -p Microsoft-Windows-DxgKrnl -ets", "cd C:\\t\nwpr -start GPU",
                        "logman.exe create trace x", "& 'C:\\wpt\\wpr.exe' -start GPU", "xperf -on base", poll,
                        "typeperf '\\Memory\\*' -sc 60", "PresentMon.exe -timed 60", "tcpdump -i eth0 -c 100",
                        "iperf3 -c 10.77.9.21", "strace -c -p 1", "perf stat -a sleep 10",
                        "Get-Counter '\\GPU Engine(*)\\*' -Continuous", "nvidia-smi dmon -c 600", "vmstat 1 60"):
            with self.subTest(command=command):
                self.assertTrue(call(command))
        for command in ("hostname", "logman query -ets", "nvidia-smi", "Get-Service GraphicsPerfSvc"):
            with self.subTest(command=command):
                self.assertFalse(call(command))

    def test_the_injector_runs_on_fleet_calls(self):
        rows = json.loads((ROOT / "settings" / "hooks.json").read_text(encoding="utf-8"))
        rows = (rows.get("hooks") or rows)["PreToolUse"]
        self.assertTrue([r for r in rows if "mcp__fleet__Call" in r.get("matcher", "").split("|")
                         and any("inject-situational-rule.sh" in h["command"] for h in r["hooks"])])

    def test_the_patterns_are_fast_on_large_files(self):
        conf = (ROOT / "hooks" / "situational-triggers.conf").read_text(encoding="utf-8")
        rows = [ln.split("\t") for ln in conf.splitlines() if ln.startswith("measurement-gate\t")]
        for row in rows:
            for pattern in [row[2], *row[4:]]:
                for hay in ("while curl sleep 10.77.9." * 8000, "while " * 40000, "10.77." * 40000):
                    t0 = time.monotonic()
                    re.search(pattern, hay)
                    self.assertLess(time.monotonic() - t0, 1.0, pattern[:60])

    def test_the_rule_asks_for_the_comparison_and_the_boxs_own_monitors(self):
        text = RULE.read_text(encoding="utf-8")
        for words in ("--compared", "GraphicsPerfSvc", "logman query -ets", "the tool on against one with it off",
                      "Nothing measured"):
            self.assertIn(words, text)


if __name__ == "__main__":
    unittest.main()
