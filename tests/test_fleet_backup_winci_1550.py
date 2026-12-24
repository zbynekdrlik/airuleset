"""#1550: `scripts/root/fleet-backup-winci`, a throwaway copy of devbridge's Windows
machine with fleet-backup's runner in it.

A copy of the script runs as the test user: only its constants with paths are swapped,
and stub `virsh`, `qemu-img`, `ssh`, `scp`, `systemd-run` and `systemctl` answer from a
state file and record what they were asked."""
import fcntl
import json
import os
import re
import stat
import subprocess
import sys
import tempfile
import threading
import time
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
    <disk type='file' device='disk'><driver name='qemu' type='qcow2' discard='unmap' cache='none' io='native'/><source file='%s/images/devbridge-win.qcow2'/><target dev='vda' bus='virtio'/></disk>
    <disk type='file' device='cdrom'><source file='/iso/virtio-win.iso'/><target dev='sdb' bus='sata'/></disk>
    <interface type='network'><mac address='52:54:00:0e:3b:c5'/><source network='default'/><model type='virtio'/></interface>
    <graphics type='vnc' port='-1'/><redirdev bus='usb'/><shmem name='x'/><filesystem type='mount'/><hostdev mode='subsystem'/>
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
def fails_now(what):
    """`{"virsh list": 2}`: the second call from now on fails, once."""
    left = st.get("fail_once") or {}
    if what in left:
        left[what] -= 1
        if left[what] == 0:
            del left[what]; save(); return True
        save()
    return False
if tool == "virsh":
    if fails_now("virsh " + a[0]):
        sys.stderr.write("error: failed to connect to the hypervisor\n"); sys.exit(1)
    if st.get("away") == a[0] or st.get("away") == "all":
        if st["away"] != "all":
            st["away"] = "all"; save()
        sys.stderr.write("error: failed to connect to the hypervisor\n"); sys.exit(1)
    if a[0] == "list":
        print("\n".join(st["domains"]) + "\n")
    elif a[0] == "domstate":
        s = st["domains"].get(a[1])
        if s is None:
            sys.stderr.write("error: failed to get domain '%%s'\n" %% a[1]); sys.exit(1)
        print(s + "\n")
    elif a[0] == "dumpxml":
        print(open(st["xml"]).read())
    elif a[0] == "create":
        if st.get("create_fails"):
            sys.stderr.write("error: Failed to get shared lock\n"); sys.exit(1)
        st["domains"]["fleet-backup-win"] = "running"; st["created"] = open(a[1]).read()
        st["creating"] = os.path.exists(os.path.join(os.path.dirname(a[1]), "fleet-backup-win.creating")); save()
    elif a[0] == "destroy":
        if a[1] not in st["domains"] or st.get("destroy_fails"):
            sys.stderr.write("error: Failed to destroy domain\n"); sys.exit(1)
        del st["domains"][a[1]]; save()
    elif a[0] == "net-dhcp-leases":
        if st.get("old_lease"):
            print(" 2026-12-24 14:00:00   52:54:00:fb:00:01   ipv4   192.168.122.49/24   devbridge-win   -")
            st["old_lease"] = False; save(); sys.exit(0)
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
elif tool == "scp":
    if a[-1].startswith(st["own"]):
        open(a[-1], "w").write("made in the copy")
elif tool == "ssh":
    if st.get("devbridge_starts"):
        del st["domains"]["fleet-backup-win"]; save(); sys.exit(255)
    if st.get("quiet_says") and "Stop-Service" in a[-1]:
        print(st["quiet_says"]); sys.exit(1)
    if st.get("ssh_fails") or "ci@192.168.122.49" in a:
        sys.exit(255)
    if st.get("gone_at_last_look") and "Listening for Jobs" in a[-1]:
        del st["domains"]["fleet-backup-win"]; save()
    if st.get("says") and "config.cmd" in a[-1]:
        print(st["says"]); sys.exit(1)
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
        (d / "tmpfiles").mkdir()
        (d / "key").write_text("key")
        (d / "hook").write_text("")
        (d / "hook").chmod(0o755)
        (d / "base.xml").write_text(BASE_XML % (d, d))
        (d / "meminfo").write_text("MemTotal: 32000000 kB\nMemAvailable:   20971520 kB\n")
        self.state, self.log = d / "state.json", d / "log"
        self.set(domains={"devbridge-win": "shut off"}, xml=str(d / "base.xml"), own=str(d / "own"))
        for tool in ("virsh", "qemu-img", "ssh", "scp", "systemd-run", "systemctl", "nft"):
            p = d / "bin" / tool
            p.write_text(STUB % {"state": str(self.state), "log": str(self.log)})
            p.chmod(p.stat().st_mode | stat.S_IXUSR)
        text = SCRIPT.read_text(encoding="utf-8")
        for name, value in (("PATH", str(d / "bin") + ":/usr/bin:/bin"), ("IMAGES", str(d / "images")), ("NVRAM", str(d / "nvram")),
                            ("OWN", str(d / "own")), ("KEY", str(d / "key")), ("RUN", str(d / "run")), ("MEMINFO", str(d / "meminfo")), ("TMPFILES", str(d / "tmpfiles" / "winci.conf")),
                            ("DISK_FLOOR", 1), ("HOOK", str(d / "hook")),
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

    def run(self, *args, text="", **env):
        return subprocess.run(["/usr/bin/python3", "-I", str(self.script), *args], capture_output=True, text=True, timeout=60,
                              input=text, env=dict({"PATH": "/usr/bin:/bin"}, **env))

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
        self.assertRegex(made, r'<driver name="qemu" type="qcow2" discard="unmap" cache="unsafe" */>')     # "native" needs "none"
        for part in ("cdrom", "graphics", "filesystem", "hostdev", "redirdev", "shmem"):
            self.assertNotIn(part, made)

    def test_the_other_runner_is_off_before_the_copy_reaches_the_internet(self):
        self.box.run("start")
        rows = self.box.calls()
        shut = next(i for i, r in enumerate(rows) if r[:2] == ["nft", "-f"])
        born = next(i for i, r in enumerate(rows) if r[:2] == ["virsh", "create"])
        quiet = next(i for i, r in enumerate(rows) if r[0] == "ssh" and "Stop-Service" in r[-1])
        opened = next(i for i, r in enumerate(rows) if r[:2] == ["nft", "delete"])
        files = next(i for i, r in enumerate(rows) if r[0] == "scp")
        went = next(i for i, r in enumerate(rows) if r[0] == "ssh" and "Listening for Jobs" in r[-1])
        self.assertEqual([shut, born, quiet, files, opened, went], sorted([shut, born, quiet, files, opened, went]))
        for must in ("Set-Service", "Disabled", "Runner.Listener", "throw", r"^\.(runner|credentials)", "Flush($true)", "Remove-Item"):
            self.assertIn(must, rows[quiet][-1])
        self.assertLess(rows[quiet][-1].index("Disabled"), rows[quiet][-1].index("Stop-Service"))
        self.assertRegex(rows[shut][-1], r"hook forward priority -\d+; policy accept; ether saddr 52:54:00:fb:00:01 drop")
        self.assertIn("administrators_authorized_keys", rows[went][-1])
        self.assertIn("Set-ExecutionPolicy -Scope LocalMachine Unrestricted", rows[went][-1])   # as on GitHub's own Windows
        self.assertIn("throw", rows[went][-1])
        self.assertFalse(self.box.get()["wall"])
        self.assertIn("ci@192.168.122.50", rows[quiet])

    def test_it_ends_by_itself(self):
        self.box.run("start")
        (timer,) = self.box.calls("systemd-run")
        self.assertIn("--on-active=2h", timer)
        self.assertIn("Restart=on-failure", timer)
        self.assertIn("r! " + str(self.overlay), (self.box.dir / "tmpfiles" / "winci.conf").read_text())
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

    def test_it_refuses_when_the_disk_is_short(self):
        self.box.script.write_text(self.box.script.read_text().replace("DISK_FLOOR = 1", "DISK_FLOOR = 10 ** 18"))
        r = self.box.run("start")
        self.assertEqual((r.returncode, "disk" in r.stderr, self.box.calls("qemu-img")), (3, True, []))

    def test_without_an_answer_of_virsh_nothing_counts_as_gone(self):
        """qemu lives on when libvirtd is away: the wall, the timer and the disk stay as they are."""
        self.box.set(away="net-dhcp-leases")
        r = self.box.run("start")
        self.assertEqual((r.returncode, "Traceback" in r.stderr), (1, False))
        self.assertTrue(self.overlay.exists())
        self.assertTrue(self.box.get()["wall"])
        self.assertNotIn(["systemctl", "stop", "fleet-backup-winci-stop.timer"], self.box.calls()[-3:])
        for word in ("stop", "status"):
            r = self.box.run(word)
            self.assertEqual((r.returncode, "off" in r.stdout), (1, False), word)
        self.assertTrue(self.overlay.exists())
        self.box.set(away=None)
        self.assertEqual(self.box.run("stop").returncode, 0)
        self.assertEqual((self.overlay.exists(), self.box.get()["wall"]), (False, ""))

    def test_a_copy_that_does_not_die_keeps_its_wall_and_its_timer(self):
        self.box.set(domains={"devbridge-win": "shut off", "fleet-backup-win": "running"}, wall="up", destroy_fails=True)
        self.overlay.write_text("in use")
        self.assertEqual(self.box.run("stop").returncode, 1)
        self.assertEqual((self.box.get()["wall"], self.overlay.exists(), self.box.calls("systemctl")), ("up", True, []))

    def test_a_start_that_was_cut_off_is_begun_again(self):
        self.box.set(domains={"devbridge-win": "shut off", "fleet-backup-win": "running"}, wall="up")
        r = self.box.run("start")
        self.assertEqual((r.returncode, "already" in r.stdout), (0, False), r.stderr)
        self.assertEqual((len(self.box.calls("qemu-img")), self.box.get()["wall"]), (1, ""))

    def test_an_old_lease_does_not_hold_it_up(self):
        self.box.set(old_lease=True)
        r = self.box.run("start")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual({x[-2] if "C:" not in x[-1] else x[-1].split(":")[0] for x in self.box.calls("scp")}, {"ci@192.168.122.50"})

    def test_register_makes_the_files_for_root_alone(self):
        for name in (".runner", ".credentials", ".credentials_rsaparams"):
            (self.box.dir / "own" / name).unlink()
        r = self.box.run("register", text="ABCDEFGHIJ1234567890ABCD\n")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(sorted((p.name, oct(p.stat().st_mode & 0o777)) for p in (self.box.dir / "own").iterdir()),
                         [(".credentials", "0o600"), (".credentials_rsaparams", "0o600"), (".runner", "0o600")])
        self.assertEqual((self.box.get()["domains"], self.overlay.exists()), ({"devbridge-win": "shut off"}, False))
        self.assertNotIn("ABCDEFGHIJ", json.dumps([c[:-1] for c in self.box.calls()]) + r.stdout + r.stderr)

    def test_register_hides_the_token_and_leaves_a_running_copy_alone(self):
        self.box.set(says="bad token ABCDEFGHIJ1234567890ABCD")
        r = self.box.run("register", text="ABCDEFGHIJ1234567890ABCD\n")
        self.assertEqual((r.returncode, "bad token" in r.stderr, "ABCDEFGHIJ" in r.stderr), (1, True, False))
        self.box.set(domains={"devbridge-win": "shut off", "fleet-backup-win": "running"})
        self.assertEqual(self.box.run("register", text="ABCDEFGHIJ1234567890ABCD\n").returncode, 3)
        self.assertIn("fleet-backup-win", self.box.get()["domains"])

    def test_a_second_start_changes_nothing(self):
        self.assertEqual(self.box.run("start").returncode, 0)
        r = self.box.run("start")
        self.assertEqual((r.returncode, "stop" in r.stderr), (3, True), r.stdout)
        self.assertEqual((len(self.box.calls("qemu-img")), "fleet-backup-win" in self.box.get()["domains"]), (1, True))

    def test_one_silent_answer_of_virsh_does_not_cost_a_running_copy(self):
        self.assertEqual(self.box.run("start").returncode, 0)
        for word, call in (("start", "virsh list"), ("start", "virsh domstate"), ("register", "virsh list")):
            self.box.set(fail_once={call: 1})
            self.assertEqual(self.box.run(word, text="ABCDEFGHIJ1234567890ABCD\n").returncode, 1, (word, call))
            self.assertIn("fleet-backup-win", self.box.get()["domains"], (word, call))
            self.assertTrue(self.overlay.exists())

    def test_a_copy_that_fails_to_start_does_not_hold_devbridge_up(self):
        self.box.set(away="create")
        self.assertEqual(self.box.run("start").returncode, 1)
        self.assertEqual(list((self.box.dir / "run").glob("*.creating")), [])

    def test_a_start_that_says_it_failed_leaves_no_copy(self):
        self.box.set(fail_once={"virsh domstate": 3})     # the last look, for the closing words
        self.assertEqual(self.box.run("start").returncode, 1)
        self.assertNotIn("fleet-backup-win", self.box.get()["domains"])

    def test_devbridge_started_at_the_very_end(self):
        self.box.set(gone_at_last_look=True)
        r = self.box.run("start")
        self.assertEqual((r.returncode, "online" in r.stdout), (1, False), r.stdout)

    def test_devbridge_started_in_the_middle(self):
        self.box.set(devbridge_starts=True)
        r = self.box.run("start")
        self.assertEqual((r.returncode, "devbridge" in r.stderr, self.overlay.exists()), (1, True, False), r.stderr)

    def test_it_says_what_the_copy_said(self):
        self.box.set(quiet_says="no runner service here")
        self.assertIn("no runner service here", self.box.run("start").stderr)
        self.box.set(quiet_says=None, ssh_fails=True, domains={"devbridge-win": "shut off"})
        self.assertNotIn("***", self.box.run("start").stderr)

    def test_it_refuses_without_the_rule_that_devbridge_wins(self):
        (self.box.dir / "hook").chmod(0o644)
        r = self.box.run("start")
        self.assertEqual((r.returncode, "hook" in r.stderr, self.box.calls("qemu-img")), (3, True, []))

    def test_devbridge_can_see_that_a_copy_is_being_made(self):
        self.assertEqual(self.box.run("start").returncode, 0)
        self.assertTrue(self.box.get()["creating"])
        self.assertEqual(list((self.box.dir / "run").glob("*.creating")), [])

    def test_an_old_timer_and_its_stop_are_out_of_the_way(self):
        self.box.run("start")
        rows = self.box.calls()
        made = next(i for i, r in enumerate(rows) if r[0] == "systemd-run")
        self.assertIn(["systemctl", "stop", "fleet-backup-winci-stop.timer", "fleet-backup-winci-stop.service"], rows[:made])
        self.assertIn("--collect", rows[made])

    def test_one_at_a_time_and_nothing_readable_for_others(self):
        lock = open(self.box.dir / "run" / "fleet-backup-winci.lock", "w")
        self.addCleanup(lock.close)
        fcntl.flock(lock, fcntl.LOCK_EX)
        p = subprocess.Popen(["/usr/bin/python3", "-I", str(self.box.script), "start"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.assertRaises(subprocess.TimeoutExpired, p.wait, 1.5)
        self.assertEqual(self.box.calls(), [])
        fcntl.flock(lock, fcntl.LOCK_UN)
        self.assertEqual(p.wait(30), 0)
        for f in list((self.box.dir / "run").iterdir()) + [self.box.dir / "nvram" / "fleet-backup-win_VARS.fd"]:
            if f.name != "fleet-backup-winci.lock":
                self.assertEqual(f.stat().st_mode & 0o077, 0, f.name)

    def test_a_stopped_copy_is_no_complete_one(self):
        self.box.run("start")
        self.box.run("stop")
        self.assertEqual(list((self.box.dir / "run").glob("*.ready")), [])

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


class DevbridgeWins(unittest.TestCase):
    """`scripts/root/fleet-backup-winci-hook`: libvirt runs it before devbridge's machine starts."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="winci-hook-")
        self.addCleanup(tmp.cleanup)
        self.pid = Path(tmp.name) / "fleet-backup-win.pid"
        text = (ROOT / "scripts" / "root" / "fleet-backup-winci-hook").read_text(encoding="utf-8")
        self.assertEqual(text.count("/run/libvirt/qemu/fleet-backup-win.pid"), 1)
        self.assertEqual(text.count("/run/fleet-backup-win.creating"), 1)
        self.creating = Path(tmp.name) / "creating"
        self.hook = Path(tmp.name) / "hook"
        self.hook.write_text(text.replace("/run/libvirt/qemu/fleet-backup-win.pid", str(self.pid)).replace(
            "/run/fleet-backup-win.creating", str(self.creating)))

    def machine(self, name, slow=False):
        code = "import signal, time\nsignal.signal(signal.SIGTERM, lambda *a: (time.sleep(1.5), exit(0)))\nprint(1, flush=True)\ntime.sleep(60)"
        p = subprocess.Popen(["/usr/bin/python3", "-I", "-c", code if slow else "print(1, flush=True)\nimport time; time.sleep(60)",
                              "-name", "guest=%s,debug-threads=on" % name], stdout=subprocess.PIPE)
        p.stdout.readline()
        self.addCleanup(p.stdout.close)
        self.addCleanup(p.wait)
        self.addCleanup(p.kill)
        self.pid.write_text(str(p.pid))
        return p

    def ran(self, *args):
        return subprocess.run(["bash", str(self.hook), *args], capture_output=True, text=True, timeout=30, input="<domain/>").returncode

    def test_the_copy_ends_before_devbridge_starts(self):
        p = self.machine("fleet-backup-win")
        reaper = threading.Thread(target=p.wait)
        reaper.start()
        self.assertEqual(self.ran("devbridge-win", "prepare", "begin", "-"), 0)
        reaper.join(5)
        self.assertIsNotNone(p.poll())

    def test_it_waits_until_the_copy_is_gone(self):
        p = self.machine("fleet-backup-win", slow=True)
        t0 = time.monotonic()
        self.assertEqual(self.ran("devbridge-win", "prepare", "begin", "-"), 0)
        self.assertGreater(time.monotonic() - t0, 1.2)
        self.assertEqual(Path("/proc/%d/cmdline" % p.pid).read_text(), "")   # ended, only not collected yet

    def test_a_copy_that_is_just_being_made_is_waited_for(self):
        self.creating.write_text("")
        made = []
        t = threading.Timer(1, lambda: (made.append(self.machine("fleet-backup-win")), self.creating.unlink()))
        t.start()
        self.assertEqual(self.ran("devbridge-win", "prepare", "begin", "-"), 0)
        t.join()
        self.assertEqual(made[0].wait(5), -15)

    def test_nothing_else_ends_it(self):
        p = self.machine("fleet-backup-win")
        for args in (("fleet-backup-win", "prepare", "begin", "-"), ("devbridge-win", "stopped", "end", "-"), ("other", "prepare", "begin", "-"), ()):
            self.assertEqual(self.ran(*args), 0, args)
        self.assertIsNone(p.poll())

    def test_a_reused_number_or_no_copy_is_left_alone(self):
        p = self.machine("devbridge-win")
        self.assertEqual(self.ran("devbridge-win", "prepare", "begin", "-"), 0)
        self.assertIsNone(p.poll())
        self.pid.unlink()
        self.assertEqual(self.ran("devbridge-win", "prepare", "begin", "-"), 0)


class Declaration(unittest.TestCase):
    def test_the_account_may_run_this_one_tool(self):
        spec = bootstrap.account_spec("fleet-backup")
        self.assertEqual((spec["sudo"], spec["sudo_commands"]), ("commands", ["/usr/local/sbin/fleet-backup-winci ARGS"]))
        self.assertEqual(bootstrap.validate_account("fleet-backup", spec), [])


if __name__ == "__main__":
    unittest.main()
