"""#1419: a shared gate for measurements against rig / broadcast boxes.

Owner 30.11.2026: projects kept measuring their rig boxes while their own
standing watchdogs (and other projects' sessions) logged in to the same box,
then threw the results away. ``cli_measure`` keeps a small registry under
``/var/lib/airuleset/measure/<account>/`` (boxes, jobs, windows, burned
methods; each project writes only its own dir, everyone reads all), and
``airuleset.py measure`` refuses to open a window without a clean or accepted
preflight, a named decision and fixed limits.

All addresses here are documentation ranges (192.0.2.0/24, 198.51.100.0/24):
the repository is public and never carries real box addresses.
"""
import contextlib
import io
import json
import os
import pwd
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

try:
    import cli_measure  # noqa: E402
except ImportError:          # RED before the module exists
    cli_measure = None

ME = pwd.getpwuid(os.geteuid()).pw_name
OTHER = "otherproj"
NOW = 1_800_000_000.0        # a fixed clock for every window decision


class _Registry(unittest.TestCase):
    """A temp registry root, the env seam pointed at it, and a fixed clock."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="measure-1419-")
        self.addCleanup(lambda: __import__("shutil").rmtree(self.tmp, True))
        self.root = Path(self.tmp, "measure")
        self.root.mkdir()
        for acct in (ME, OTHER):
            Path(self.root, acct).mkdir()
        p = mock.patch.dict(os.environ, {"AIRULESET_MEASURE_ROOT": str(self.root)})
        p.start()
        self.addCleanup(p.stop)
        self.now = NOW
        c = mock.patch.object(cli_measure, "_now", lambda: self.now)
        c.start()
        self.addCleanup(c.stop)
        s = mock.patch.object(cli_measure, "_sleep", lambda _s: None)
        s.start()
        self.addCleanup(s.stop)

    def run_cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = cli_measure.main(list(argv))
        return rc, out.getvalue() + err.getvalue()

    def write(self, acct, name, obj):
        path = Path(self.root, acct, name)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(obj) if not isinstance(obj, str) else obj)
        return path

    def declare_strih(self, acct=ME, addr="192.0.2.10"):
        self.write(acct, "boxes.json",
                   {"boxes": {"strih": {"addresses": [addr], "owner": "camera-box"}}})

    def ss_stub(self, lines):
        """Put a fake ``ss`` on PATH that prints ``lines`` (one sample)."""
        bindir = Path(self.tmp, "bin")
        bindir.mkdir(exist_ok=True)
        body = "\n".join(lines)
        Path(bindir, "ss").write_text("#!/bin/sh\ncat <<'EOF'\n%s\nEOF\n" % body)
        Path(bindir, "ss").chmod(0o755)
        p = mock.patch.dict(os.environ, {"PATH": "%s:%s" % (bindir, os.environ["PATH"])})
        p.start()
        self.addCleanup(p.stop)

    def clean_preflight(self):
        self.ss_stub([])
        rc, out = self.run_cli("preflight", "strih", "--seconds", "1")
        self.assertEqual(rc, 0, out)

    def open_args(self, *extra):
        return ("window", "open", "strih", "--until", self.hhmm(3600),
                "--decision", "keep or drop the 2-pass encoder",
                "--max-attempts", "2", "--stop-rules-checked",
                "loss cap cannot fire on the measured effect",
                "--no-box-tool") + extra

    def hhmm(self, ahead):
        return time.strftime("%H:%M", time.localtime(self.now + ahead))


class TestBoxes(_Registry):

    def test_validator(self):
        good = {"boxes": {"strih": {"addresses": ["192.0.2.10", "strih.example"],
                                    "owner": "camera-box"}}}
        self.assertEqual(cli_measure.validate_boxes(good), [])
        bad = [
            [],
            {"boxes": []},
            {"boxes": {"Bad Name": {"addresses": ["192.0.2.1"], "owner": "x"}}},
            {"boxes": {"strih": {"addresses": [], "owner": "x"}}},
            {"boxes": {"strih": {"addresses": ["192.0.2.1;id"], "owner": "x"}}},
            {"boxes": {"strih": {"addresses": ["192.0.2.1"]}}},
            {"boxes": {"strih": {"addresses": ["192.0.2.1"], "owner": "x", "extra": 1}}},
        ]
        for obj in bad:
            self.assertTrue(cli_measure.validate_boxes(obj), repr(obj))

    def test_declare_writes_own_file_and_merges(self):
        rc, out = self.run_cli("boxes", "declare", "strih", "--address", "192.0.2.10",
                               "--owner", "camera-box")
        self.assertEqual(rc, 0, out)
        rc, out = self.run_cli("boxes", "declare", "strih", "--address", "192.0.2.11",
                               "--owner", "camera-box")
        self.assertEqual(rc, 0, out)
        data = json.loads(Path(self.root, ME, "boxes.json").read_text())
        self.assertEqual(data["boxes"]["strih"]["addresses"], ["192.0.2.10", "192.0.2.11"])
        self.assertEqual(oct(Path(self.root, ME, "boxes.json").stat().st_mode & 0o777), "0o644")
        self.assertFalse(Path(self.root, OTHER, "boxes.json").exists())

    def test_declare_refuses_bad_address(self):
        rc, out = self.run_cli("boxes", "declare", "strih", "--address", "$(id)",
                               "--owner", "camera-box")
        self.assertEqual(rc, 2, out)
        self.assertFalse(Path(self.root, ME, "boxes.json").exists())

    def test_union_merges_addresses_and_owners(self):
        self.declare_strih(ME, "192.0.2.10")
        self.write(OTHER, "boxes.json", {"boxes": {
            "strih": {"addresses": ["198.51.100.7"], "owner": "dstack"},
            "pp": {"addresses": ["198.51.100.8"], "owner": "dstack"}}})
        self.write("broken", "boxes.json", "{not json")
        boxes = cli_measure.load_boxes()
        self.assertEqual(boxes["strih"]["addresses"], ["192.0.2.10", "198.51.100.7"])
        self.assertEqual(boxes["strih"]["owners"], ["camera-box", "dstack"])
        self.assertIn("pp", boxes)
        rc, out = self.run_cli("boxes", "list")
        self.assertEqual(rc, 0, out)
        self.assertIn("strih", out)
        self.assertIn("camera-box, dstack", out)

    def test_no_registry_at_all_is_empty(self):
        with mock.patch.dict(os.environ, {"AIRULESET_MEASURE_ROOT": str(Path(self.tmp, "nope"))}):
            self.assertEqual(cli_measure.load_boxes(), {})


class TestPreflight(_Registry):

    def test_clean_records_result(self):
        self.declare_strih()
        self.ss_stub(["ESTAB 0 0 10.0.0.5:51000 198.51.100.99:22",
                      "ESTAB 0 0 10.0.0.5:51001 192.0.2.10:443"])
        rc, out = self.run_cli("preflight", "strih", "--seconds", "1")
        self.assertEqual(rc, 0, out)
        rec = json.loads(Path(self.root, ME, "preflight", "strih.json").read_text())
        self.assertTrue(rec["clean"])
        self.assertEqual(rec["at"], NOW)

    def test_background_ssh_is_seen_and_everything_listed(self):
        """A standing job logged in to the box: exit 3, and the jobs, the
        other project's window and the burned methods are all printed."""
        self.declare_strih()
        self.write(OTHER, "jobs.json", {"jobs": [
            {"name": "obs-log-watchdog", "box": "strih", "every": "60s", "in_window": "skip"},
            {"name": "other-box-job", "box": "pp", "every": "60s", "in_window": "skip"}]})
        self.write(OTHER, "burned.jsonl", json.dumps(
            {"at": NOW, "box": "strih", "account": OTHER, "method": "1 ms NIC logger",
             "found": "OOM after 14 h", "instead": "fixed-size state"}) + "\n")
        self.write(OTHER, "windows/strih.json", {
            "box": "strih", "account": OTHER, "state": "open", "until": NOW + 600,
            "decision": "event", "opened_at": NOW - 60})
        self.ss_stub(["ESTAB 0 0 10.0.0.5:51000 192.0.2.10:22",
                      "ESTAB 0 0 [2001:db8::5]:51002 [2001:db8::10]:22"])
        rc, out = self.run_cli("preflight", "strih", "--seconds", "1")
        self.assertEqual(rc, 3, out)
        self.assertIn("1 ssh connection", out)
        self.assertIn("obs-log-watchdog", out)
        self.assertNotIn("other-box-job", out)
        self.assertIn("1 ms NIC logger", out)
        self.assertIn(OTHER, out)
        rec = json.loads(Path(self.root, ME, "preflight", "strih.json").read_text())
        self.assertFalse(rec["clean"])

    def test_unknown_box(self):
        self.ss_stub([])
        rc, out = self.run_cli("preflight", "nosuch", "--seconds", "1")
        self.assertEqual(rc, 2, out)

    def test_parse_ss_counts_distinct_connections(self):
        text = ("State Recv-Q Send-Q Local Address:Port Peer Address:Port\n"
                "ESTAB 0 0 10.0.0.5:51000 192.0.2.10:22\n"
                "SYN-SENT 0 1 10.0.0.5:51003 192.0.2.10:22\n"
                "ESTAB 0 0 10.0.0.5:51004 192.0.2.10:2222\n"
                "ESTAB 0 0 10.0.0.5:22 192.0.2.10:40000\n")
        self.assertEqual(len(cli_measure.parse_ss(text, {"192.0.2.10"})), 2)


class TestWindow(_Registry):

    def setUp(self):
        super().setUp()
        self.declare_strih()

    def test_refuses_without_preflight(self):
        rc, out = self.run_cli(*self.open_args())
        self.assertEqual(rc, 2, out)
        self.assertIn("preflight", out)
        self.assertFalse(Path(self.root, ME, "windows", "strih.json").exists())

    def test_refuses_stale_preflight(self):
        self.clean_preflight()
        self.now += 16 * 60
        rc, out = self.run_cli(*self.open_args())
        self.assertEqual(rc, 2, out)

    def test_standing_job_running_refuses_the_measurement(self):
        """The ticket's acceptance test: a job touching the box during the
        preflight refuses the window until the background is accepted."""
        self.ss_stub(["ESTAB 0 0 10.0.0.5:51000 192.0.2.10:22"])
        self.assertEqual(self.run_cli("preflight", "strih", "--seconds", "1")[0], 3)
        rc, out = self.run_cli(*self.open_args())
        self.assertEqual(rc, 2, out)
        self.assertIn("--accept", out)
        rc, out = self.run_cli(*self.open_args("--accept", "the event watchdog stays on"))
        self.assertEqual(rc, 0, out)
        win = json.loads(Path(self.root, ME, "windows", "strih.json").read_text())
        self.assertEqual(win["accept"], "the event watchdog stays on")
        self.assertEqual(win["state"], "open")

    def test_required_lines(self):
        self.clean_preflight()
        base = list(self.open_args())
        for flag in ("--decision", "--until", "--max-attempts", "--stop-rules-checked"):
            i = base.index(flag)
            argv = base[:i] + base[i + 2:]
            rc, out = self.run_cli(*argv)
            self.assertNotEqual(rc, 0, flag)
        argv = [a for a in base if a != "--no-box-tool"]
        rc, out = self.run_cli(*argv)
        self.assertEqual(rc, 2, out)
        self.assertIn("--tool-memory", out)
        rc, out = self.run_cli(*(argv + ["--tool-memory", "64M"]))
        self.assertEqual(rc, 0, out)

    def test_until_more_than_12h_refused(self):
        self.clean_preflight()
        argv = list(self.open_args())
        argv[argv.index("--until") + 1] = self.hhmm(-60)   # tomorrow, ~24 h
        rc, out = self.run_cli(*argv)
        self.assertEqual(rc, 2, out)

    def test_refuses_while_another_account_holds_the_box(self):
        self.write(OTHER, "windows/strih.json", {
            "box": "strih", "account": OTHER, "state": "open", "until": NOW + 600,
            "decision": "Sunday service", "opened_at": NOW - 60})
        self.ss_stub([])
        rc, out = self.run_cli("preflight", "strih", "--seconds", "1")
        self.assertEqual(rc, 3, out)          # another project's window is background
        rc, out = self.run_cli(*self.open_args("--accept", "x"))
        self.assertEqual(rc, 2, out)
        self.assertIn(OTHER, out)

    def test_self_disturbed_needs_burned_line_then_method_fixed(self):
        self.clean_preflight()
        self.assertEqual(self.run_cli(*self.open_args())[0], 0)
        rc, out = self.run_cli("window", "close", "strih", "--verdict", "self-disturbed")
        self.assertEqual(rc, 2, out)
        rc, out = self.run_cli("window", "close", "strih", "--verdict", "self-disturbed",
                               "--burned-method", "ssh poll every 2 s",
                               "--found", "35 logins in the window",
                               "--instead", "passive ss count on dev1")
        self.assertEqual(rc, 0, out)
        burned = Path(self.root, ME, "burned.jsonl").read_text().splitlines()
        self.assertEqual(json.loads(burned[-1])["method"], "ssh poll every 2 s")
        self.clean_preflight()
        rc, out = self.run_cli(*self.open_args())
        self.assertEqual(rc, 2, out)
        self.assertIn("--method-fixed", out)
        rc, out = self.run_cli(*self.open_args("--method-fixed", "dry run: 0 logins"))
        self.assertEqual(rc, 0, out)

    def test_close_clean_and_list(self):
        self.clean_preflight()
        self.assertEqual(self.run_cli(*self.open_args())[0], 0)
        rc, out = self.run_cli("window", "list")
        self.assertIn("strih", out)
        self.assertIn(ME, out)
        rc, out = self.run_cli("window", "close", "strih", "--verdict", "clean")
        self.assertEqual(rc, 0, out)
        win = json.loads(Path(self.root, ME, "windows", "strih.json").read_text())
        self.assertEqual((win["state"], win["verdict"]), ("closed", "clean"))
        self.assertNotIn("strih", self.run_cli("window", "list")[1])

    def test_close_without_open_window(self):
        rc, out = self.run_cli("window", "close", "strih", "--verdict", "external")
        self.assertEqual(rc, 2, out)


class TestCheck(_Registry):

    def test_free(self):
        self.assertEqual(self.run_cli("check", "strih")[0], 0)

    def test_open_window_of_any_account(self):
        self.write(OTHER, "windows/strih.json", {
            "box": "strih", "account": OTHER, "state": "open", "until": NOW + 600,
            "decision": "Sunday service", "opened_at": NOW - 60})
        rc, out = self.run_cli("check", "strih")
        self.assertEqual(rc, 3, out)
        self.assertIn(OTHER, out)
        self.assertIn("Sunday service", out)

    def test_expired_or_closed_window_is_free(self):
        self.write(OTHER, "windows/strih.json", {
            "box": "strih", "account": OTHER, "state": "open", "until": NOW - 1,
            "decision": "old", "opened_at": NOW - 600})
        self.assertEqual(self.run_cli("check", "strih")[0], 0)
        self.write(OTHER, "windows/strih.json", {
            "box": "strih", "account": OTHER, "state": "closed", "until": NOW + 600,
            "decision": "done", "opened_at": NOW - 600})
        self.assertEqual(self.run_cli("check", "strih")[0], 0)


class TestBurned(_Registry):

    def test_add_and_list_union(self):
        rc, out = self.run_cli("burned", "add", "strih", "--method", "ethtool -C on a live NIC",
                               "--found", "2 s receive gap", "--instead", "read the driver first")
        self.assertEqual(rc, 0, out)
        self.write(OTHER, "burned.jsonl", json.dumps(
            {"at": NOW, "box": "pp", "account": OTHER, "method": "unbounded logger",
             "found": "OOM", "instead": "memory cap"}) + "\n")
        rc, out = self.run_cli("burned", "list")
        self.assertIn("ethtool -C", out)
        self.assertIn("unbounded logger", out)
        rc, out = self.run_cli("burned", "list", "strih")
        self.assertIn("ethtool -C", out)
        self.assertNotIn("unbounded logger", out)

    def test_add_requires_all_three(self):
        rc, out = self.run_cli("burned", "add", "strih", "--method", "x", "--found", "y")
        self.assertNotEqual(rc, 0)
        self.assertFalse(Path(self.root, ME, "burned.jsonl").exists())


class TestWiring(unittest.TestCase):

    def test_airuleset_measure_subcommand(self):
        import subprocess
        with tempfile.TemporaryDirectory() as tmp:
            env = dict(os.environ, AIRULESET_MEASURE_ROOT=str(Path(tmp, "measure")))
            r = subprocess.run([sys.executable, str(ROOT / "airuleset.py"), "measure",
                                "boxes", "list"], capture_output=True, text=True, env=env)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("no box declared", r.stdout)
            r = subprocess.run([sys.executable, str(ROOT / "airuleset.py"), "measure",
                                "check", "strih"], capture_output=True, text=True, env=env)
            self.assertEqual(r.returncode, 0, r.stderr)


class TestBootstrapStep(unittest.TestCase):
    """Step 3d-meas: the root bootstrap creates the shared registry dir and the
    account's own subdir, after the memory cap (#1416)."""

    def _run(self, tmp, account="dstack"):
        import subprocess
        import cli_account_hardening as hardening
        bindir = Path(tmp, "bin")
        bindir.mkdir()
        log = Path(tmp, "install.log")
        Path(bindir, "install").write_text(
            '#!/bin/sh\necho "install $*" >> "%s"\nfor a; do last=$a; done\nmkdir -p "$last"\n'
            % log)
        Path(bindir, "install").chmod(0o755)
        step = hardening.render_measure_step().replace("/var/lib/airuleset", str(Path(tmp, "lib")))
        script = "set -euo pipefail\nACCOUNT=%s\n%s" % (account, step)
        env = dict(os.environ, PATH="%s:%s" % (bindir, os.environ["PATH"]))
        r = subprocess.run(["bash", "-c", script], capture_output=True, text=True, env=env)
        return r, (log.read_text() if log.exists() else "")

    def test_creates_root_and_account_dirs(self):
        with tempfile.TemporaryDirectory() as tmp:
            r, log = self._run(tmp)
            self.assertEqual(r.returncode, 0, r.stderr)
            lib = str(Path(tmp, "lib"))
            self.assertIn("install -d -o root -g root -m 0755 %s\n" % lib, log)
            self.assertIn("install -d -o root -g root -m 0755 %s/measure\n" % lib, log)
            self.assertIn('install -d -o dstack -g dstack -m 0755 %s/measure/dstack\n' % lib, log)

    def test_existing_parent_is_not_remoded(self):
        """/var/lib/airuleset already holds the controller's fleet feed (#971)."""
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "lib").mkdir()
            r, log = self._run(tmp)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertNotIn("0755 %s\n" % Path(tmp, "lib"), log)
            self.assertIn("/measure/dstack", log)

    def test_wired_after_the_memory_cap(self):
        import cli_account_bootstrap as bootstrap
        for account in ("vstack", "dstack", "fohmixer"):
            text = bootstrap.render_root_bootstrap(account)
            self.assertIn("# 3d-meas.", text, account)
            self.assertLess(text.index("# 3d-mem."), text.index("# 3d-meas."))
            self.assertLess(text.index("# 3d-meas."), text.index("# 3d-ns."))


if __name__ == "__main__":
    unittest.main()
