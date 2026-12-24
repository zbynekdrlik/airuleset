"""#1550: `scripts/root/fleet-backup-winci`, a throwaway copy of devbridge's Windows
machine with fleet-backup's runner in it.

A copy of the script runs as the test user: only its constants with paths are swapped,
and stub `virsh`, `qemu-img`, `ssh`, `scp`, `systemd-run` and `systemctl` answer from a
state file and record what they were asked."""
import json
import os
import re
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import cli_account_bootstrap as bootstrap  # noqa: E402

SCRIPT = ROOT / "scripts" / "root" / "fleet-backup-winci"
BASE_XML = """<domain type='kvm'>
  <name>devbridge-win</name>
  <uuid>656b0aac-3830-4eb0-9016-fcd94ac51a3f</uuid>
  <memory unit='KiB'>12582912</memory>
  <currentMemory unit='KiB'>12582912</currentMemory>
  <os firmware='efi'><nvram template='/usr/share/OVMF/x.fd'>%s/nvram/devbridge-win_VARS.fd</nvram></os>
  <devices>
    <disk type='file' device='disk'><source file='%s/images/devbridge-win.qcow2'/><target dev='vda' bus='virtio'/></disk>
    <disk type='file' device='cdrom'><source file='/iso/virtio-win.iso'/><target dev='sdb' bus='sata'/></disk>
    <interface type='network'><mac address='52:54:00:0e:3b:c5'/><source network='default'/><model type='virtio'/></interface>
  </devices>
</domain>
"""
STUB = r'''#!/usr/bin/python3 -I
import json, os, sys
STATE, LOG = %(state)r, %(log)r
tool, a = os.path.basename(sys.argv[0]), sys.argv[1:]
st = json.load(open(STATE))
stdin = "" if sys.stdin is None or sys.stdin.isatty() else sys.stdin.read()
with open(LOG, "a") as f:
    f.write(json.dumps([tool] + a + (["<<" + stdin] if stdin else [])) + "\n")
def save():
    json.dump(st, open(STATE, "w"))
if tool == "virsh":
    if a[0] == "domstate":
        s = st["domains"].get(a[1])
        if s is None:
            sys.stderr.write("error: failed to get domain '%%s'\n" %% a[1]); sys.exit(1)
        print(s + "\n")
    elif a[0] == "dumpxml":
        print(open(st["xml"]).read())
    elif a[0] == "create":
        if st.get("create_fails"):
            sys.stderr.write("error: Failed to get shared lock\n"); sys.exit(1)
        st["domains"]["fleet-backup-win"] = "running"; st["created"] = open(a[1]).read(); save()
    elif a[0] == "destroy":
        if a[1] not in st["domains"]:
            sys.exit(1)
        del st["domains"][a[1]]; save()
    elif a[0] == "net-dhcp-leases":
        print(" 2026-12-24 15:00:00   52:54:00:0e:3b:c5   ipv4   192.168.122.13/24   devbridge-win   -")
        if "fleet-backup-win" in st["domains"]:
            print(" 2026-12-24 15:00:00   52:54:00:fb:00:01   ipv4   192.168.122.50/24   devbridge-win   -")
    else:
        sys.exit("virsh stub: unknown %%r" %% a)
elif tool == "nft":
    if a[0] == "list":
        sys.exit(0 if st.get("wall") else 1)
    st["wall"] = stdin if a == ["-f", "-"] else ""; save()
elif tool == "qemu-img":
    open(a[-1], "w").write("overlay")
elif tool == "ssh":
    if st.get("ssh_fails"):
        sys.exit(255)
    sys.stdout.flush(); sys.stdout.buffer.write(b"\xfb Settings Saved.\r\nREADY\r\n")
elif tool == "systemctl" and a[:1] == ["show"]:
    print("Thu 2026-12-24 17:00:00 CET")
'''


class Box:
    """The script with its paths inside a temporary folder."""

    def __init__(self, test):
        tmp = tempfile.TemporaryDirectory(prefix="winci-")
        test.addCleanup(tmp.cleanup)
        self.dir = d = Path(tmp.name)
        for sub in ("bin", "images", "nvram", "own", "run"):
            (d / sub).mkdir()
        (d / "images" / "devbridge-win.qcow2").write_text("base")
        (d / "nvram" / "devbridge-win_VARS.fd").write_text("vars")
        for name in (".runner", ".credentials", ".credentials_rsaparams"):
            (d / "own" / name).write_text("{}")
        (d / "key").write_text("key")
        (d / "base.xml").write_text(BASE_XML % (d, d))
        (d / "meminfo").write_text("MemTotal: 32000000 kB\nMemAvailable:   20971520 kB\n")
        self.state, self.log = d / "state.json", d / "log"
        self.set(domains={"devbridge-win": "shut off"}, xml=str(d / "base.xml"))
        for tool in ("virsh", "qemu-img", "ssh", "scp", "systemd-run", "systemctl", "nft"):
            p = d / "bin" / tool
            p.write_text(STUB % {"state": str(self.state), "log": str(self.log)})
            p.chmod(p.stat().st_mode | stat.S_IXUSR)
        text = SCRIPT.read_text(encoding="utf-8")
        for name, value in (("PATH", str(d / "bin") + ":/usr/bin:/bin"), ("IMAGES", str(d / "images")), ("NVRAM", str(d / "nvram")),
                            ("OWN", str(d / "own")), ("KEY", str(d / "key")), ("RUN", str(d / "run")), ("MEMINFO", str(d / "meminfo")),
                            ("ROOT_UID", os.getuid()), ("PAUSE", 0), ("PATIENCE", 2)):
            text, n = re.subn(r"(?m)^%s = .*$" % name, lambda _m: "%s = %r" % (name, value), text)
            test.assertEqual(n, 1, name)
        self.script = d / "fleet-backup-winci"
        self.script.write_text(text)

    def set(self, **kw):
        st = json.loads(self.state.read_text()) if self.state.exists() else {}
        st.update(kw)
        self.state.write_text(json.dumps(st))

    def get(self):
        return json.loads(self.state.read_text())

    def run(self, *args, **env):
        return subprocess.run(["/usr/bin/python3", "-I", str(self.script), *args], capture_output=True, text=True, timeout=60,
                              stdin=subprocess.DEVNULL, env=dict({"PATH": "/usr/bin:/bin"}, **env))

    def calls(self, tool=None):
        rows = [json.loads(x) for x in self.log.read_text().splitlines()] if self.log.exists() else []
        return [r for r in rows if tool is None or r[0] == tool]


class FleetBackupWinCi(unittest.TestCase):
    def setUp(self):
        self.box = Box(self)
        self.overlay = self.box.dir / "images" / "fleet-backup-win.qcow2"

    def test_start_runs_a_copy_and_leaves_the_machine_below_alone(self):
        r = self.box.run("start")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.box.get()["domains"], {"devbridge-win": "shut off", "fleet-backup-win": "running"})
        (img,) = self.box.calls("qemu-img")
        base = str(self.box.dir / "images" / "devbridge-win.qcow2")
        self.assertEqual(img[1:], ["create", "-q", "-f", "qcow2", "-F", "qcow2", "-b", base, str(self.overlay)])
        self.assertEqual(Path(base).read_text(), "base")
        made = self.box.get()["created"]
        for gone in ("656b0aac", "52:54:00:0e:3b:c5", "images/devbridge-win.qcow2", "devbridge-win_VARS"):
            self.assertNotIn(gone, made)
        self.assertIn("fleet-backup-win_VARS.fd", made)
        self.assertIn("8388608", made)

    def test_the_other_runner_is_off_before_the_copy_reaches_the_internet(self):
        self.box.run("start")
        rows = self.box.calls()
        shut = next(i for i, r in enumerate(rows) if r[:2] == ["nft", "-f"])
        born = next(i for i, r in enumerate(rows) if r[:2] == ["virsh", "create"])
        quiet = next(i for i, r in enumerate(rows) if r[0] == "ssh" and "Stop-Service" in r[-1])
        opened = next(i for i, r in enumerate(rows) if r[:2] == ["nft", "delete"])
        self.assertEqual([shut, born, quiet, opened], sorted([shut, born, quiet, opened]))
        self.assertRegex(rows[shut][-1], r"hook forward priority -\d+; policy accept; ether saddr 52:54:00:fb:00:01 drop")
        self.assertIn("administrators_authorized_keys", "".join(r[-1] for r in rows[quiet:opened] if r[0] == "ssh"))
        self.assertFalse(self.box.get()["wall"])
        self.assertIn("ci@192.168.122.50", rows[quiet])

    def test_it_ends_by_itself(self):
        self.box.run("start")
        (timer,) = self.box.calls("systemd-run")
        self.assertIn("--on-active=2h", timer)
        self.assertEqual(timer[-2:], ["/usr/local/sbin/fleet-backup-winci", "stop"])
        order = [r[:2] for r in self.box.calls()]
        self.assertLess(order.index(timer[:2]), order.index(["virsh", "create"]))

    def test_it_refuses_while_the_machine_below_runs(self):
        for state in ("running", "paused", "in shutdown"):
            self.box.set(domains={"devbridge-win": state})
            r = self.box.run("start")
            self.assertEqual(r.returncode, 3, state)
            self.assertIn("devbridge", r.stderr)
        self.assertEqual((self.box.calls("qemu-img"), self.overlay.exists()), ([], False))

    def test_it_refuses_when_memory_is_short(self):
        (self.box.dir / "meminfo").write_text("MemAvailable:   9000000 kB\n")
        r = self.box.run("start")
        self.assertEqual((r.returncode, "memory" in r.stderr), (3, True))
        self.assertFalse(self.overlay.exists())

    def test_a_second_start_changes_nothing(self):
        self.box.set(domains={"devbridge-win": "shut off", "fleet-backup-win": "running"})
        r = self.box.run("start")
        self.assertEqual((r.returncode, "already" in r.stdout), (0, True), r.stderr)
        self.assertEqual(self.box.calls("qemu-img"), [])

    def test_a_failed_start_leaves_nothing_behind(self):
        for broken in ({"create_fails": True}, {"ssh_fails": True}, {"xml": "/dev/null"}):
            with self.subTest(broken):
                self.box.set(domains={"devbridge-win": "shut off"}, create_fails=False, ssh_fails=False, xml=str(self.box.dir / "base.xml"))
                self.box.set(**broken)
                r = self.box.run("start")
                self.assertEqual(r.returncode, 1)
                self.assertNotIn("Traceback", r.stderr)
                self.assertEqual((self.box.get()["domains"], self.overlay.exists()), ({"devbridge-win": "shut off"}, False))
                self.assertIn(["systemctl", "stop"], [c[:2] for c in self.box.calls()])
                self.assertFalse(self.box.get().get("wall"))

    def test_stop_throws_the_copy_away_and_only_the_copy(self):
        self.box.run("start")
        r = self.box.run("stop")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.box.get()["domains"], {"devbridge-win": "shut off"})
        self.assertEqual([p.name for p in (self.box.dir / "images").iterdir()], ["devbridge-win.qcow2"])
        self.assertEqual([p.name for p in (self.box.dir / "nvram").iterdir()], ["devbridge-win_VARS.fd"])
        self.assertEqual([c for c in self.box.calls("virsh") if c[1] == "destroy" and c[2] != "fleet-backup-win"], [])
        self.assertEqual(self.box.run("stop").returncode, 0)

    def test_status_says_what_is(self):
        self.assertIn("off", self.box.run("status").stdout)
        self.box.run("start")
        self.assertIn("running", self.box.run("status").stdout)

    def test_other_words_are_refused_and_register_is_not_for_the_account(self):
        for args in ((), ("start", "x"), ("restart",), ("--help",), ("register", "$(id)")):
            self.assertEqual(self.box.run(*args).returncode, 2, args)
        r = self.box.run("register", SUDO_USER="fleet-backup")
        self.assertEqual((r.returncode, self.box.calls("qemu-img")), (2, []))

    def test_without_a_registered_runner_it_says_so(self):
        (self.box.dir / "own" / ".credentials").unlink()
        r = self.box.run("start")
        self.assertEqual((r.returncode, "register" in r.stderr), (3, True))

    def test_no_state_of_the_runner_reaches_the_output(self):
        for name in (".runner", ".credentials", ".credentials_rsaparams"):
            (self.box.dir / "own" / name).write_text("SECRETVALUE")
        r = self.box.run("start")
        self.assertNotIn("SECRETVALUE", r.stdout + r.stderr + json.dumps([c for c in self.box.calls() if c[0] != "scp"]))


class Declaration(unittest.TestCase):
    def test_the_account_may_run_this_one_tool(self):
        spec = bootstrap.account_spec("fleet-backup")
        self.assertEqual((spec["sudo"], spec["sudo_commands"]), ("commands", ["/usr/local/sbin/fleet-backup-winci ARGS"]))
        self.assertEqual(bootstrap.validate_account("fleet-backup", spec), [])


if __name__ == "__main__":
    unittest.main()
