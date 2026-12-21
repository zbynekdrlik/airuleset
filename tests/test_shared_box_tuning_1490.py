"""#1490: tuning changes on a shared rig box start from that box's history.

intercom asked camera-box to move the hub CPU 0 -> 0-1 without reading the
strih-snv attempt history camera-box keeps (owner 16.12.2026). The measure
registry now records where a box's history lives (``--history owner/repo:path``,
kept in its own ``histories.json`` so older code still reads ``boxes.json``),
``measure history <box>`` prints it, the rig ssh guard refuses a tuning write
run on such a box unless the command cites the rows it builds on, and the
trigger table delivers ``rules/shared-box-tuning.md`` to av-rig sessions that
tune or ask for tuning (a peer request is refused once, with the rule).

Addresses are documentation ranges: the repository is public.
"""
import json
import os
import re
import subprocess
import sys
import tempfile
import time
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
CONF = ROOT / "hooks" / "situational-triggers.conf"
PEER = "mcp__plugin_peer_peer__peer_send"
RULE_MARK = "Tuning a Shared Box Starts From Its History"
BOX = {"addresses": ["192.0.2.10"], "owner": "camera-box"}


class TestHistoryField(_Registry):
    def histories(self, acct=ME):
        return json.loads(Path(self.root, acct, "histories.json").read_text())

    def test_the_history_reference_is_strict(self):
        self.assertEqual(cli_measure.validate_histories({"histories": {"strih": HIST}}), [])
        for bad in ("../..:etc/passwd", "a/..:x", "a/.:x", "-a/b:x", "a/b:x\n", "camera-box",
                    "a/b:", "a/b:../x", "a/b:/abs", "a b/c:d", 7, ""):
            self.assertTrue(cli_measure.validate_histories({"histories": {"strih": bad}}), bad)
        self.assertTrue(cli_measure.validate_histories({"histories": {"../x": HIST}}))
        self.assertTrue(cli_measure.validate_histories({"histories": {}, "x": 1}))

    def test_boxes_json_stays_readable_by_older_code(self):
        self.declare_strih()
        rc, out = self.run_cli("boxes", "declare", "strih", "--history", HIST)
        self.assertEqual(rc, 0, out)
        boxes = json.loads(Path(self.root, ME, "boxes.json").read_text())
        self.assertEqual(boxes, {"boxes": {"strih": BOX}})          # the 1419 shape, untouched
        self.assertEqual(cli_measure.validate_boxes(boxes), [])
        self.assertEqual(self.histories(), {"histories": {"strih": HIST}})
        boxes["boxes"]["strih"]["history"] = HIST                    # never in boxes.json
        self.assertTrue(cli_measure.validate_boxes(boxes))

    def test_a_later_declare_keeps_the_history(self):
        self.declare_strih()
        self.run_cli("boxes", "declare", "strih", "--history", HIST)
        rc, out = self.run_cli("boxes", "declare", "strih", "--address", "192.0.2.11",
                               "--owner", "camera-box")
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.histories(), {"histories": {"strih": HIST}})
        rc, out = self.run_cli("boxes", "list")
        self.assertIn("history: " + HIST, out)
        self.assertEqual(cli_measure.load_boxes()["strih"]["histories"], [HIST])

    def test_history_alone_needs_a_declared_box(self):
        rc, out = self.run_cli("boxes", "declare", "strih", "--history", HIST)
        self.assertEqual(rc, 2, out)
        self.assertFalse(Path(self.root, ME, "boxes.json").exists())
        self.assertFalse(Path(self.root, ME, "histories.json").exists())

    def test_bad_history_is_refused_before_anything_is_written(self):
        rc, out = self.run_cli("boxes", "declare", "strih", "--address", "192.0.2.10",
                               "--owner", "camera-box", "--history", "x/y:../z")
        self.assertEqual(rc, 2, out)
        self.assertFalse(Path(self.root, ME, "boxes.json").exists())

    def test_union_of_two_accounts_and_no_box_from_a_history_alone(self):
        self.declare_strih()
        self.write(OTHER, "histories.json", {"histories": {"strih": HIST, "ghost": HIST}})
        boxes = cli_measure.load_boxes()
        self.assertEqual(boxes["strih"]["histories"], [HIST])
        self.assertNotIn("ghost", boxes)
        self.write(OTHER, "histories.json", {"histories": {"strih": "../..:x"}})
        self.assertEqual(cli_measure.load_boxes()["strih"]["histories"], [])


class TestHistoryCommand(_Registry):
    def fake_gh(self, script):
        bindir = Path(self.tmp, "bin")
        bindir.mkdir(exist_ok=True)
        gh = bindir / "gh"
        gh.write_text("#!/bin/sh\necho \"$@\" > %s/gh-args\n%s\n" % (self.tmp, script))
        gh.chmod(0o755)
        p = mock.patch.dict(os.environ, {"PATH": "%s:%s" % (bindir, os.environ["PATH"])})
        p.start()
        self.addCleanup(p.stop)

    def declare_with_history(self):
        self.declare_strih()
        self.write(ME, "histories.json", {"histories": {"strih": HIST}})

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


# Writes run ON strih (it keeps a history): each is refused.
WRITES = (
    "ssh strih sudo taskset -cp 0-1 4242",
    "ssh admin@192.0.2.10 'taskset -c 2 obs'",
    "ssh strih 'sudo taskset -cp 0-1 \"$(pidof obs)\"'",
    "ssh strih \"sudo taskset -cp 0-1 '4242'\"",
    "ssh strih 'sudo chrt -f -p 50 4242'",
    "ssh strih 'sudo chrt -p 50 \"$(pidof obs)\"'",
    "ssh strih sudo renice -n -5 -p 4242",
    "ssh strih 'sudo nice -n -5 obs'",
    "ssh strih sudo numactl --physcpubind=2 obs",
    "ssh strih sudo tuna --cpus=2 --isolate",
    "ssh strih sudo tuned-adm profile latency-performance",
    "ssh strih 'echo 2 | sudo tee /proc/irq/135/smp_affinity_list'",
    "ssh strih 'echo 2 | sudo tee --append /proc/irq/135/smp_affinity_list'",
    "ssh strih 'echo f > /sys/class/net/enp7s0/queues/rx-0/rps_cpus'",
    "ssh strih 'echo 2 | sudo dd of=/proc/irq/135/smp_affinity_list'",
    "ssh strih 'echo 0-1 | sudo tee /sys/fs/cgroup/hub.slice/cpuset.cpus'",
    "ssh strih 'echo 0 | sudo tee /sys/devices/system/cpu/cpu3/online'",
    "ssh strih 'echo 2 | sudo tee /sys/class/net/enp7s0/napi_defer_hard_irqs'",
    "ssh strih sudo systemctl set-property intercom-hub CPUAffinity=0-1",
    "ssh strih \"printf '[Service]\\nCPUAffinity=0-1\\n' | sudo tee "
    "/etc/systemd/system/hub.service.d/cpu.conf\"",
    "ssh strih \"printf '[Service]\\nStartupAllowedCPUs=2-3\\n' | sudo tee "
    "/etc/systemd/system/hub.service.d/cpu.conf\"",
    "ssh strih 'echo net.core.netdev_budget=600 | sudo tee /etc/sysctl.d/90-net.conf'",
    "ssh strih sudo bash -s <<'EOF'\ncat > /etc/systemd/system/hub.service.d/cpu.conf <<'X'\n"
    "[Service]\nCPUAffinity=0-1\nX\nsystemctl daemon-reload\nEOF",
    "ssh strih sudo systemctl stop irqbalance",
    "ssh strih sudo systemctl -q stop irqbalance",
    "ssh strih sudo systemctl --no-block stop irqbalance.service",
    "ssh strih sudo service irqbalance stop",
    "ssh strih sudo pkill irqbalance",
    "ssh strih sudo sysctl -w net.core.netdev_budget=600",
    "ssh strih sudo sysctl --quiet --write net.core.netdev_budget=600",
    "ssh strih sudo sysctl net.core.netdev_budget=600",
    "ssh strih sudo ethtool -G enp7s0 rx 8184",
    "ssh strih sudo ethtool -L enp7s0 combined 4",
    "ssh strih sudo ethtool -X enp7s0 weight 1 1",
    "ssh strih sudo ethtool -N enp7s0 flow-type udp4 vlan 70 action 1",
    "ssh strih sudo ethtool --config-nfc enp7s0 flow-type udp4 action 1",
    "ssh strih sudo ethtool --set-tunable enp7s0 rx-copybreak 256",
    "ssh strih sudo cpupower frequency-set -g performance",
    "ssh strih \"sudo grubby --update-kernel=ALL --args='isolcpus=2-3'\"",
    "ssh strih sudo ip link set enp7s0 txqueuelen 10000",
    "ssh strih sudo tc qdisc replace dev enp7s0 root fq",
)
# Reads, other boxes and other hosts: each passes.
READS = (
    "ssh strih taskset -p 4242",
    "ssh strih taskset -cp 4242; ssh strih uptime",
    "ssh strih 'taskset -cp $(pidof obs)'",
    "ssh strih 'taskset -cp `pidof obs`'",
    "ssh strih taskset -cp 4242 2>/dev/null",
    "ssh strih 'taskset -cp 4242 > /tmp/aff.txt'",
    "ssh strih chrt -p 4242 2>&1",
    "ssh strih bash -s <<'EOF'\ntaskset -cp 4242\nchrt -p 4242\nEOF",
    "ssh strih cat /proc/irq/135/smp_affinity_list",
    "ssh strih 'cat /sys/class/net/enp7s0/queues/rx-0/rps_cpus' > rps_cpus.txt",
    "ssh strih \"grep -rn 'CPUAffinity=' /etc/systemd/system/\"",
    "ssh strih \"grep -E 'CPUAffinity=|AllowedCPUs=' /etc/systemd/system/hub.service\"",
    "ssh strih 'sudo grubby --info=ALL | grep isolcpus='",
    "ssh strih ethtool -g enp7s0",
    "ssh strih ethtool -S enp7s0",
    "ssh strih systemctl show -p CPUAffinity intercom-hub",
    "ssh strih sysctl net.core.netdev_budget",
    "ssh strih systemctl status irqbalance",
    "ssh strih uptime  # taskset -cp 0-1 4242 later",
    "sudo sysctl -w net.core.rmem_max=1 && ssh strih uptime",
    "ssh pp sudo taskset -cp 0-1 4242 && ssh strih uptime",
    "ssh pp sudo taskset -cp 0-1 4242",               # declared, no history
    "ssh 203.0.113.5 sudo taskset -cp 0-1 4242",      # not declared
    "sudo taskset -cp 0-1 4242",                      # this host
)


class TestTuningLeg(unittest.TestCase):
    """The REAL rig ssh hook: a tuning write run on a box with a history."""

    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.tmp = Path(td.name)
        self.root = self.tmp / "measure"
        self.logs = self.tmp / "logs"
        self.logs.mkdir()
        for acct, name, addr in ((ME, "strih", "192.0.2.10"), (OTHER, "pp", "198.51.100.8")):
            Path(self.root, acct).mkdir(parents=True)
            Path(self.root, acct, "boxes.json").write_text(json.dumps(
                {"boxes": {name: {"addresses": [addr], "owner": "camera-box"}}}))
        Path(self.root, ME, "histories.json").write_text(json.dumps(
            {"histories": {"strih": HIST}}))
        (self.tmp / "home").mkdir()

    def hook(self, command):
        env = dict(os.environ, HOME=str(self.tmp / "home"),
                   AIRULESET_MEASURE_ROOT=str(self.root),
                   AIRULESET_RIG_SSH_LOG_DIR=str(self.logs))
        payload = json.dumps({"tool_name": "Bash", "tool_input": {"command": command}})
        return subprocess.run(["bash", str(HOOK)], input=payload, capture_output=True,
                              text=True, env=env, timeout=30)

    def logged(self):
        return "".join(p.read_text() for p in self.logs.iterdir())

    def test_tuning_writes_are_refused_with_the_history_pointer(self):
        for cmd in WRITES:
            r = self.hook(cmd)
            self.assertEqual(r.returncode, 2, "%s\n%s" % (cmd, r.stderr))
            self.assertIn(HIST, r.stderr, cmd)
            self.assertIn("measure history strih", r.stderr, cmd)
            self.assertIn("# tuning-history:", r.stderr, cmd)

    def test_reads_other_boxes_and_other_hosts_pass(self):
        for cmd in READS:
            r = self.hook(cmd)
            self.assertEqual(r.returncode, 0, "%s\n%s" % (cmd, r.stderr))
        self.assertNotIn("error", self.logged())

    def test_a_cited_history_row_lets_it_through_and_is_logged(self):
        r = self.hook("ssh strih sudo taskset -cp 0-1 4242"
                      "  # tuning-history: 1.12 07:38 row failed (intercom#92), owner go 16.12.")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("1.12 07:38 row failed", self.logged())

    def test_a_citation_is_a_shell_comment_with_a_row(self):
        for tail in ("# tuning-history:", "# tuning-history: read it",
                     "#tuning-history:x2", "foo#tuning-history: 1.12",
                     "'# tuning-history: 1.12 07:38'", "\"x \\\"# tuning-history: 1.12\\\"\""):
            r = self.hook("ssh strih sudo taskset -cp 0-1 4242 " + tail)
            self.assertEqual(r.returncode, 2, tail)

    def test_the_generic_bypass_never_clears_a_tuning_write(self):
        r = self.hook("ssh strih sudo taskset -cp 0-1 4242  # airuleset:rig-ssh-ok just testing")
        self.assertEqual(r.returncode, 2, r.stderr)
        r = self.hook("while true; do ssh strih sudo taskset -cp 0-1 4242; sleep 1; done"
                      "  # airuleset:rig-ssh-ok watching the hub")
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn("#1490", r.stderr)
        r = self.hook("while true; do ssh strih sudo taskset -cp 0-1 4242; sleep 1; done"
                      "  # airuleset:rig-ssh-ok watching the hub\n# tuning-history: 1.12 row 3")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("watching the hub", self.logged())

    def test_long_option_runs_and_redirect_runs_stay_fast(self):
        for cmd in ("ssh strih chrt" + " --a" * 40, "ssh strih taskset" + " --a" * 40,
                    "ssh strih " + ">" * 50000, "ssh strih " + "a>" * 25000,
                    "ssh strih " + "grubby " * 7000, "ssh strih " + "systemctl stop " * 3300):
            t = time.monotonic()
            self.hook(cmd)
            self.assertLess(time.monotonic() - t, 4.0, cmd[:40])


class TestRuleDelivery(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.tmp = Path(td.name)
        self.env = hermetic_hook_env(self, TMPDIR=str(self.tmp))
        self.n = 0
        self.rig = git_repo(self.tmp / "intercom", "git@github.com:zbynekdrlik/intercom.git")
        self.other = git_repo(self.tmp / "odoo-erp", "git@github.com:zbynekdrlik/odoo-erp.git")

    def run_injector(self, tool, tool_input, cwd, sid=None):
        self.n += 1
        payload = {"session_id": sid or "tune1490-%s-%d" % (self.id()[-12:], self.n),
                   "cwd": str(cwd), "tool_name": tool, "tool_input": tool_input}
        r = subprocess.run(["bash", str(INJECTOR)], input=json.dumps(payload),
                           capture_output=True, text=True, env=self.env, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        out = r.stdout.strip()
        return json.loads(out)["hookSpecificOutput"] if out else {}

    def inject(self, tool, tool_input, cwd, sid=None):
        out = self.run_injector(tool, tool_input, cwd, sid)
        return out.get("additionalContext") or out.get("permissionDecisionReason") or ""

    def test_the_rig_actions_that_tune_or_ask_get_the_rule(self):
        cases = (
            ("Bash", {"command": "ssh strih 'sudo taskset -cp 0-1 4242'"}),
            ("Write", {"file_path": str(self.rig / "deploy" / "hub.conf"),
                       "content": "[Service]\nCPUAffinity=0-1\n"}),
            ("Write", {"file_path": str(self.rig / "deploy" / "pin.sh"),
                       "content": "#!/bin/bash\ntaskset -cp 0-1 \"$PID\"\n"}),
            ("Edit", {"file_path": str(self.rig / ".env"), "old_string": "X=1",
                      "new_string": "X=1\nSTRIH_INTERCOM_HUB_CPUS=0-1"}),
            (PEER, {"to": "camera-box", "text": "Ahoj camera-box,\nmove the intercom hub "
                                                "to CPU 0-1 on strih-snv"}),
        )
        for tool, ti in cases:
            self.assertIn(RULE_MARK, self.inject(tool, ti, self.rig), (tool, ti))

    def test_a_peer_request_is_refused_once_with_the_rule(self):
        ask = {"to": "camera-box", "text": "Please pin the hub to cores 0-1 on strih-snv."}
        first = self.run_injector(PEER, ask, self.rig, sid="peer1490")
        self.assertEqual(first.get("permissionDecision"), "deny", first)
        self.assertIn(RULE_MARK, first["permissionDecisionReason"])
        self.assertEqual(self.run_injector(PEER, ask, self.rig, sid="peer1490"), {})
        bash = self.run_injector("Bash", {"command": "ssh strih sudo taskset -cp 0-1 9"},
                                 self.rig, sid="bash1490")
        self.assertNotIn("permissionDecision", bash)          # deny-first is peer only
        self.assertIn(RULE_MARK, bash["additionalContext"])

    def test_a_non_rig_project_and_unrelated_text_get_nothing(self):
        self.assertNotIn(RULE_MARK, self.inject(
            "Bash", {"command": "ssh box 'sudo taskset -cp 0-1 4242'"}, self.other))
        self.assertEqual(self.run_injector(
            PEER, {"to": "camera-box", "text": "The ticket is on GitHub: #92."}, self.rig), {})

    def test_a_tuning_command_over_ssh_is_never_deferred(self):
        for cmd in ("rsync -a build/ strih:/opt/hub/ && ssh strih "
                    "'sudo tcpdump -c 5 -i enp7s0; sudo taskset -cp 0-1 4242'",
                    "scp hub.conf strih:/tmp/ && ssh strih 'sudo ethtool -c enp7s0; "
                    "sudo ethtool -G enp7s0 rx 8184'"):
            self.assertIn(RULE_MARK, self.inject("Bash", {"command": cmd}, self.rig), cmd)

    def test_the_peer_tool_reaches_the_injector(self):
        settings = json.loads((ROOT / "settings" / "hooks.json").read_text())
        commands = [h["command"] for block in settings["hooks"]["PreToolUse"]
                    if block.get("matcher") == PEER for h in block["hooks"]]
        self.assertIn("bash ~/devel/airuleset/hooks/inject-situational-rule.sh", commands)

    def test_the_rule_carries_the_three_obligations(self):
        text = " ".join((ROOT / "rules" / "shared-box-tuning.md").read_text().split())
        for phrase in ("measure history <box>", "# tuning-history:",
                       "never made or requested without the owner's go",
                       "under real production load", "stays unproven"):
            self.assertIn(phrase, text)


def _rows():
    rows = [ln.split("\t") for ln in CONF.read_text(encoding="utf-8").splitlines()
            if ln.startswith("shared-box-tuning\t")]
    return {r[1]: r[2] for r in rows}


# What the shared pattern must find, in plain text and inside a JSON payload
# (also after an escaped line break), and what it must leave alone.
ASKS = (
    "Please move the intercom hub from CPU 0 to CPU 0-1", "presuň hub na cpu0",
    "daj hub na jadro 2", "nastav RT prioritu pre hub", "zvýš prioritu hubu na RT",
    "put the hub on cores 0-1", "assign enp7s0 interrupts to CPU 2", "set rps_cpus to f",
    "bump the ethtool rx ring", "pin obs to cores 2-3", "SCHED_FIFO for the pump",
    "STRIH_INTERCOM_HUB_CPUS=0-1", "jxs_cores = 4", "irqbalance --oneshot", "nohz_full=2-3",
    "sysctl --quiet --write k=1", "ethtool -X enp7s0 weight 1 1", "renice -n 5 1",
    "chrt -f 50 obs", "cpupower frequency-set -g performance", "[Service]\nNice=-5\nCPUAffinity=2",
)
CALM = (
    "ssh strih uptime", "cargo test", "The ticket is on GitHub: #92.", "realtime audio mixer",
    "the hub restarted at 07:38 and recovered", "ethtool -g enp7s0", "ethtool -S enp7s0",
    "num_cpus = os.cpu_count()", "set up the OBS scene", "move the file to docs/",
    "artwork tunables", "the core team",
)


class TestPattern(unittest.TestCase):
    def test_one_pattern_on_all_three_surfaces(self):
        rows = _rows()
        self.assertEqual(sorted(rows), sorted(["Bash", "Write|Edit", PEER]))
        self.assertEqual(len(set(rows.values())), 1)

    def test_asks_fire_in_text_and_in_json_and_calm_text_does_not(self):
        rx = re.compile(_rows()["Bash"])
        for s in ASKS:
            for hay in (s, json.dumps({"text": s}, ensure_ascii=False),
                        json.dumps({"text": "Ahoj,\n" + s}, ensure_ascii=False)):
                self.assertTrue(rx.search(hay), hay)
        for s in CALM:
            for hay in (s, json.dumps({"text": "x\n" + s}, ensure_ascii=False)):
                self.assertFalse(rx.search(hay), hay)

    def test_the_bash_row_precedes_the_rows_that_co_fire_with_ssh(self):
        topics = [ln.split("\t")[0] for ln in CONF.read_text(encoding="utf-8").splitlines()
                  if "\tBash\t" in ln and not ln.startswith("#")]
        for later in ("measurement-gate", "deploy-ssh", "post-deploy-verification"):
            self.assertLess(topics.index("shared-box-tuning"), topics.index(later), later)

    def test_the_pattern_stays_linear(self):
        # CPU time of THIS process, not wall time: the push gate runs the suite
        # next to lanes, and a wall clock there counts the time spent waiting
        # for a CPU (3.66 s wall for 0.66 s CPU on "move " * 40000, 21.12.).
        # A super-linear pattern needs tens of seconds of CPU on these inputs.
        rx = re.compile(_rows()["Bash"])
        for probe in ("cpu " * 50000, "move " * 40000, "\\n" * 100000, "_cpus" * 40000,
                      "sysctl " * 30000, "priorit " * 25000):
            t = time.process_time()
            rx.search(probe)
            self.assertLess(time.process_time() - t, 2.0, probe[:12])


if __name__ == "__main__":
    unittest.main()
