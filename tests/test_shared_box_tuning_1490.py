"""#1490: tuning changes on a shared rig box start from that box's history.

intercom asked camera-box to move the hub CPU 0 -> 0-1 without reading the
strih-snv attempt history camera-box keeps (owner 16.12.2026). The measure
registry now records where a box's history lives (``--history owner/repo:path``),
``measure history <box>`` prints it, the rig ssh guard refuses a tuning write
over ssh to such a box unless the command cites the rows it builds on, and the
trigger table delivers ``rules/shared-box-tuning.md`` to av-rig sessions that
tune or ask for tuning.

Addresses are documentation ranges: the repository is public.
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import cli_measure  # noqa: E402
from _hook_state_cleanup import hermetic_hook_env  # noqa: E402
from _stack_testlib import git_repo  # noqa: E402
from test_measure_gate_1419 import ME, OTHER, _Registry  # noqa: E402

HIST = "zbynekdrlik/camera-box:.claude/rules/strih-cpu-map.md"
HOOK = ROOT / "hooks" / "block-rig-ssh-polling.sh"
INJECTOR = ROOT / "hooks" / "inject-situational-rule.sh"
RULE_MARK = "Tuning a Shared Box Starts From Its History"


class TestHistoryField(_Registry):
    def test_validator_takes_an_optional_history(self):
        ok = {"boxes": {"strih": {"addresses": ["192.0.2.10"], "owner": "camera-box",
                                  "history": HIST}}}
        self.assertEqual(cli_measure.validate_boxes(ok), [])
        for bad in ("../etc/passwd", "camera-box", "a/b:", "a/b:../x", "a/b:/abs",
                    "a b/c:d", 7, ""):
            obj = json.loads(json.dumps(ok))
            obj["boxes"]["strih"]["history"] = bad
            self.assertTrue(cli_measure.validate_boxes(obj), bad)
        obj = json.loads(json.dumps(ok))
        obj["boxes"]["strih"]["extra"] = 1
        self.assertTrue(cli_measure.validate_boxes(obj))

    def test_declare_history_on_a_declared_box_keeps_it(self):
        self.declare_strih()
        rc, out = self.run_cli("boxes", "declare", "strih", "--history", HIST)
        self.assertEqual(rc, 0, out)
        spec = json.loads(Path(self.root, ME, "boxes.json").read_text())["boxes"]["strih"]
        self.assertEqual(spec, {"addresses": ["192.0.2.10"], "owner": "camera-box",
                                "history": HIST})
        rc, out = self.run_cli("boxes", "declare", "strih", "--address", "192.0.2.11",
                               "--owner", "camera-box")
        self.assertEqual(rc, 0, out)
        spec = json.loads(Path(self.root, ME, "boxes.json").read_text())["boxes"]["strih"]
        self.assertEqual(spec["history"], HIST)           # an address change keeps it
        rc, out = self.run_cli("boxes", "list")
        self.assertIn("history: " + HIST, out)
        self.assertEqual(cli_measure.load_boxes()["strih"]["histories"], [HIST])

    def test_history_alone_needs_a_declared_box(self):
        rc, out = self.run_cli("boxes", "declare", "strih", "--history", HIST)
        self.assertEqual(rc, 2, out)
        self.assertFalse(Path(self.root, ME, "boxes.json").exists())

    def test_bad_history_is_refused(self):
        self.declare_strih()
        rc, out = self.run_cli("boxes", "declare", "strih", "--history", "x/y:../z")
        self.assertEqual(rc, 2, out)

    def test_union_of_two_accounts(self):
        self.declare_strih()
        self.write(OTHER, "boxes.json", {"boxes": {"strih": {
            "addresses": ["192.0.2.10"], "owner": "camera-box", "history": HIST}}})
        self.assertEqual(cli_measure.load_boxes()["strih"]["histories"], [HIST])


class TestHistoryCommand(_Registry):
    def fake_gh(self, script):
        bindir = Path(self.tmp, "bin")
        bindir.mkdir(exist_ok=True)
        gh = bindir / "gh"
        gh.write_text("#!/bin/sh\necho \"$@\" > %s/gh-args\n%s\n" % (self.tmp, script))
        gh.chmod(0o755)
        env = {"PATH": "%s:%s" % (bindir, os.environ["PATH"])}
        p = mock.patch.dict(os.environ, env)
        p.start()
        self.addCleanup(p.stop)

    def declare_with_history(self):
        self.write(ME, "boxes.json", {"boxes": {"strih": {
            "addresses": ["192.0.2.10"], "owner": "camera-box", "history": HIST}}})

    def test_prints_the_history_file(self):
        self.declare_with_history()
        self.fake_gh("printf '| 1.12 | 1569 | hub to CPU 0 | Failed |\\n'")
        rc, out = self.run_cli("history", "strih")
        self.assertEqual(rc, 0, out)
        self.assertIn(HIST, out)
        self.assertIn("hub to CPU 0 | Failed", out)
        args = Path(self.tmp, "gh-args").read_text()
        self.assertIn("repos/zbynekdrlik/camera-box/contents/.claude/rules/strih-cpu-map.md", args)

    def test_unreadable_history_names_the_url(self):
        self.declare_with_history()
        self.fake_gh("echo 'HTTP 404' >&2; exit 1")
        rc, out = self.run_cli("history", "strih")
        self.assertEqual(rc, 2, out)
        self.assertIn("https://github.com/zbynekdrlik/camera-box/blob/HEAD/"
                      ".claude/rules/strih-cpu-map.md", out)

    def test_box_without_history_says_how_to_declare(self):
        self.declare_strih()
        rc, out = self.run_cli("history", "strih")
        self.assertEqual(rc, 0, out)
        self.assertIn("--history", out)

    def test_unknown_box(self):
        rc, out = self.run_cli("history", "strih")
        self.assertEqual(rc, 2, out)


class TestTuningLeg(unittest.TestCase):
    """The REAL rig ssh hook: a tuning write over ssh to a box with a history."""

    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.tmp = Path(td.name)
        self.root = self.tmp / "measure"
        self.logs = self.tmp / "logs"
        self.logs.mkdir()
        for acct, name, addr, extra in ((ME, "strih", "192.0.2.10", {"history": HIST}),
                                        (OTHER, "pp", "198.51.100.8", {})):
            Path(self.root, acct).mkdir(parents=True)
            Path(self.root, acct, "boxes.json").write_text(json.dumps(
                {"boxes": {name: dict({"addresses": [addr], "owner": "camera-box"}, **extra)}}))
        (self.tmp / "home").mkdir()

    def hook(self, command):
        env = dict(os.environ, HOME=str(self.tmp / "home"),
                   AIRULESET_MEASURE_ROOT=str(self.root),
                   AIRULESET_RIG_SSH_LOG_DIR=str(self.logs))
        payload = json.dumps({"tool_name": "Bash", "tool_input": {"command": command}})
        return subprocess.run(["bash", str(HOOK)], input=payload, capture_output=True,
                              text=True, env=env, timeout=30)

    def test_tuning_writes_are_refused_with_the_history_pointer(self):
        for cmd in (
            "ssh strih sudo taskset -cp 0-1 4242",
            "ssh admin@192.0.2.10 'taskset -c 2 obs'",
            "ssh strih 'sudo chrt -f -p 50 4242'",
            "ssh strih sudo renice -n -5 -p 4242",
            "ssh strih 'echo 2 | sudo tee /proc/irq/135/smp_affinity_list'",
            "ssh strih 'echo f > /sys/class/net/enp7s0/queues/rx-0/rps_cpus'",
            "ssh strih sudo systemctl set-property intercom-hub CPUAffinity=0-1",
            "ssh strih sudo systemctl stop irqbalance",
            "ssh strih sudo sysctl -w net.core.netdev_budget=600",
            "ssh strih sudo ethtool -G enp7s0 rx 8184",
            "ssh strih sudo ethtool -L enp7s0 combined 4",
            "ssh strih sudo cpupower frequency-set -g performance",
            "ssh strih \"sudo grubby --update-kernel=ALL --args='isolcpus=2-3'\"",
        ):
            r = self.hook(cmd)
            self.assertEqual(r.returncode, 2, cmd)
            self.assertIn(HIST, r.stderr, cmd)
            self.assertIn("measure history strih", r.stderr, cmd)
            self.assertIn("# tuning-history:", r.stderr, cmd)

    def test_reads_other_boxes_and_other_hosts_pass(self):
        for cmd in (
            "ssh strih taskset -p 4242",
            "ssh strih taskset -cp 4242; ssh strih uptime",
            "ssh strih chrt -p 4242",
            "ssh strih cat /proc/irq/135/smp_affinity_list",
            "ssh strih ethtool -g enp7s0",
            "ssh strih ethtool -S enp7s0",
            "ssh strih systemctl show -p CPUAffinity intercom-hub",
            "ssh strih sysctl net.core.netdev_budget",
            "ssh strih systemctl status irqbalance",
            "ssh pp sudo taskset -cp 0-1 4242",               # declared, no history
            "ssh 203.0.113.5 sudo taskset -cp 0-1 4242",      # not declared
            "sudo taskset -cp 0-1 4242",                      # this host
        ):
            r = self.hook(cmd)
            self.assertEqual(r.returncode, 0, "%s\n%s" % (cmd, r.stderr))

    def test_a_cited_history_row_lets_it_through_and_is_logged(self):
        r = self.hook("ssh strih sudo taskset -cp 0-1 4242"
                      "  # tuning-history: 1.12 07:38 row failed (intercom#92), owner go 16.12.")
        self.assertEqual(r.returncode, 0, r.stderr)
        logs = "".join(p.read_text() for p in self.logs.iterdir())
        self.assertIn("1.12 07:38 row failed", logs)

    def test_a_citation_needs_a_row(self):
        for marker in ("# tuning-history:", "# tuning-history: read it",
                       "'# tuning-history: 1.12 07:38'"):
            r = self.hook("ssh strih sudo taskset -cp 0-1 4242  " + marker)
            self.assertEqual(r.returncode, 2, marker)


class TestRuleDelivery(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.tmp = Path(td.name)
        self.env = hermetic_hook_env(self, TMPDIR=str(self.tmp))
        self.n = 0
        self.rig = git_repo(self.tmp / "intercom", "git@github.com:zbynekdrlik/intercom.git")
        self.other = git_repo(self.tmp / "odoo-erp", "git@github.com:zbynekdrlik/odoo-erp.git")

    def inject(self, tool, tool_input, cwd):
        self.n += 1
        payload = {"session_id": "tune1490-%s-%d" % (self.id()[-12:], self.n),
                   "cwd": str(cwd), "tool_name": tool, "tool_input": tool_input}
        r = subprocess.run(["bash", str(INJECTOR)], input=json.dumps(payload),
                           capture_output=True, text=True, env=self.env, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        out = r.stdout.strip()
        return json.loads(out)["hookSpecificOutput"]["additionalContext"] if out else ""

    def test_the_rig_actions_that_tune_or_ask_get_the_rule(self):
        cases = (
            ("Bash", {"command": "ssh strih 'sudo taskset -cp 0-1 4242'"}),
            ("Write", {"file_path": str(self.rig / "deploy" / "hub.conf"),
                       "content": "[Service]\nCPUAffinity=0-1\n"}),
            ("mcp__plugin_peer_peer__peer_send",
             {"to": "camera-box", "message": "Please move the intercom hub from CPU 0 to "
                                             "CPU 0-1 on strih-snv: the pump loses blocks."}),
        )
        for tool, ti in cases:
            self.assertIn(RULE_MARK, self.inject(tool, ti, self.rig), tool)

    def test_a_non_rig_project_and_unrelated_text_get_nothing(self):
        self.assertNotIn(RULE_MARK, self.inject(
            "Bash", {"command": "ssh box 'sudo taskset -cp 0-1 4242'"}, self.other))
        self.assertNotIn(RULE_MARK, self.inject(
            "mcp__plugin_peer_peer__peer_send",
            {"to": "camera-box", "message": "The ticket is on GitHub: #92."}, self.rig))

    def test_the_peer_tool_reaches_the_injector(self):
        settings = json.loads((ROOT / "settings" / "hooks.json").read_text())
        commands = [h["command"] for block in settings["hooks"]["PreToolUse"]
                    if block.get("matcher") == "mcp__plugin_peer_peer__peer_send"
                    for h in block["hooks"]]
        self.assertIn("bash ~/devel/airuleset/hooks/inject-situational-rule.sh", commands)

    def test_the_rule_carries_the_three_obligations(self):
        text = " ".join((ROOT / "rules" / "shared-box-tuning.md").read_text().split())
        for phrase in ("measure history <box>", "# tuning-history:",
                       "never made or requested without the owner's go",
                       "under real production load", "stays unproven"):
            self.assertIn(phrase, text)


if __name__ == "__main__":
    unittest.main()
