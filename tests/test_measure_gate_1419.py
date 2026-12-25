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
        # remoteos-mcp#151 gateway counter: strih measured at 0 MCP calls, so a clean
        # preflight stays reachable (an unknown count is not clean since 30.11.)
        gw = Path(self.root, "gateway-fixture")
        gw.mkdir()
        (gw / "mcp-calls.json").write_text(json.dumps(
            {"updated": NOW, "period_s": 86400, "boxes": {"strih": 0}}))   # fresh across clock jumps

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
        rc, out = self.run_cli("window", "close", "strih", "--verdict", "clean", "--compared", "same with and without")
        self.assertEqual(rc, 0, out)
        win = json.loads(Path(self.root, ME, "windows", "strih.json").read_text())
        self.assertEqual((win["state"], win["verdict"]), ("closed", "clean"))
        self.assertNotIn("strih", self.run_cli("window", "list")[1])

    def test_close_without_open_window(self):
        rc, out = self.run_cli("window", "close", "strih", "--verdict", "external", "--compared", "same with and without")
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


class TestOneRegistryForTheRig(unittest.TestCase):
    """#1563: the rig is shared by projects on two hosts, the registry is on one.
    On a host of ``REGISTRY_AT`` every subcommand runs there over ssh."""

    def run_on(self, host, argv, rc=0, env=None):
        """``airuleset.py <argv>`` on a host of that name; the ssh is recorded."""
        calls = []

        def ssh(cmd, **kw):
            calls.append((cmd, kw))
            return mock.Mock(returncode=rc)

        out = io.StringIO()
        environ = {k: v for k, v in os.environ.items() if k != "AIRULESET_MEASURE_ROOT"}
        environ.update(env or {})
        with mock.patch.dict(os.environ, environ, clear=True), \
                mock.patch.object(cli_measure.socket, "gethostname", lambda: host), \
                mock.patch.object(cli_measure.subprocess, "run", ssh), \
                contextlib.redirect_stdout(out):
            return cli_measure.main(argv), out.getvalue(), calls

    def test_dev2_asks_the_registry_of_dev1(self):
        rc, _out, calls = self.run_on("dev2", ["window", "list"])
        self.assertEqual(rc, 0)
        self.assertEqual(len(calls), 1)
        cmd, kw = calls[0]
        dest, name = cli_measure.REGISTRY_AT["dev2"]
        self.assertEqual((cmd[0], cmd[-2]), ("ssh", dest))
        self.assertEqual(cmd[-1], "AIRULESET_MEASURE_AS=%s python3 ~/devel/airuleset/airuleset.py "
                                  "measure window list" % name)
        # it can neither ask for a password nor wait without an end
        self.assertLessEqual({"BatchMode=yes", "ConnectTimeout=10", "ServerAliveInterval=15"},
                             set(cmd))
        self.assertEqual(kw["stdin"], cli_measure.subprocess.DEVNULL)

    def test_a_text_with_spaces_and_quotes_arrives_as_one_word(self):
        import shlex
        argv = ["window", "close", "strih", "--verdict", "clean", "--compared",
                "with it 3; without it's 3 $(id) `id`"]
        _rc, _out, calls = self.run_on("dev2", argv)
        remote = calls[0][0][-1]
        self.assertEqual(shlex.split(remote.split(" measure ", 1)[1]), argv)

    def test_a_held_box_is_held_on_dev2_too(self):
        rc, _out, _calls = self.run_on("dev2", ["check", "strih"], rc=3)
        self.assertEqual(rc, 3)

    def test_no_answer_is_a_refusal_never_free(self):
        rc, out, _calls = self.run_on("dev2", ["check", "strih"], rc=255)
        self.assertEqual(rc, 2)
        self.assertIn("REFUSED", out)

    def test_the_host_of_the_registry_and_a_test_root_stay_local(self):
        with tempfile.TemporaryDirectory() as tmp:
            for host, env in (("dev1", {}), ("dev2", {"AIRULESET_MEASURE_ROOT": tmp})):
                with mock.patch.object(cli_measure, "DEFAULT_ROOT", tmp):
                    rc, out, calls = self.run_on(host, ["boxes", "list"], env=env)
                self.assertEqual((rc, calls), (0, []), host)
                self.assertIn("no box declared", out)

    def test_the_real_command_passes_its_own_words_on(self):
        """Through ``airuleset.py measure``, with a fake ssh first in PATH."""
        import socket
        import subprocess
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "ssh").write_text('#!/bin/sh\nfor a; do last=$a; done\necho "$last"\nexit 3\n')
            Path(tmp, "ssh").chmod(0o755)
            env = {k: v for k, v in os.environ.items() if k != "AIRULESET_MEASURE_ROOT"}
            env["PATH"] = "%s:%s" % (tmp, env["PATH"])
            code = ("import sys, cli_measure; cli_measure.REGISTRY_AT[%r] = ('x@192.0.2.1', 'presenter'); "
                    "import airuleset; sys.argv = ['airuleset.py', 'measure', 'check', 'strih']; "
                    "sys.exit(airuleset.main())" % socket.gethostname())
            r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                               env=env, cwd=str(ROOT))
            self.assertEqual(r.returncode, 3, r.stderr)
            self.assertEqual(r.stdout.strip(), "AIRULESET_MEASURE_AS=presenter python3 "
                             "~/devel/airuleset/airuleset.py measure check strih")


class TestTwoProjectsOfOneAccount(_Registry):
    """#1563: presenter comes from dev2 as the account camera-box still uses on
    dev1. Its own name keeps the two windows apart."""

    def as_presenter(self, *argv):
        with mock.patch.dict(os.environ, {"AIRULESET_MEASURE_AS": "presenter"}):
            return self.run_cli(*argv)

    def setUp(self):
        super().setUp()
        Path(self.root, "presenter").mkdir()
        self.ss_stub([])
        self.write(ME, "windows/strih.json", json.dumps({
            "box": "strih", "account": ME, "state": "open", "until": NOW + 600,
            "decision": "Sunday service", "opened_at": NOW - 60}))
        rc, out = self.as_presenter("boxes", "declare", "strih", "--address", "192.0.2.10",
                                    "--owner", "camera-box")
        self.assertEqual(rc, 0, out)

    def test_the_other_window_is_seen_and_cannot_be_closed(self):
        rc, out = self.as_presenter("preflight", "strih", "--seconds", "1")
        self.assertEqual(rc, 3, out)
        self.assertIn("open window: ", out)
        rc, out = self.as_presenter("window", "close", "strih", "--verdict", "clean",
                                    "--compared", "nothing measured")
        self.assertEqual(rc, 2, out)
        self.assertEqual(self.run_cli("check", "strih")[0], 3)

    def test_check_knows_the_box_by_its_address_and_names_an_unknown_one(self):
        """On dev2 ``check`` is what a session asks before it touches a box."""
        rc, out = self.as_presenter("check", "192.0.2.10")
        self.assertEqual(rc, 3, out)
        rc, out = self.as_presenter("check", "strihh")
        self.assertEqual(rc, 0, out)
        self.assertIn("unknown box", out)

    def test_preflight_names_the_host_it_counted_on(self):
        with mock.patch.object(cli_measure.socket, "gethostname", lambda: "dev1"):
            _rc, out = self.as_presenter("preflight", "strih", "--seconds", "1")
        self.assertIn("ssh connection(s) from dev1", out)

    def test_it_writes_into_its_own_folder(self):
        self.assertTrue(Path(self.root, "presenter", "boxes.json").exists())
        self.assertFalse(Path(self.root, ME, "boxes.json").exists())

    def test_a_name_that_is_a_path_is_not_taken(self):
        with mock.patch.dict(os.environ, {"AIRULESET_MEASURE_AS": "../x"}):
            self.assertEqual(cli_measure.caller_account(), ME)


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


HOOK = ROOT / "hooks" / "block-rig-ssh-polling.sh"


class TestRigSshHook(unittest.TestCase):
    """The REAL hook script, on a temp registry and a temp log dir."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="rig-hook-1419-")
        self.addCleanup(lambda: __import__("shutil").rmtree(self.tmp, True))
        self.root = Path(self.tmp, "measure")
        self.logs = Path(self.tmp, "logs")
        self.logs.mkdir()
        for acct, name, addr, owner in ((ME, "strih", "192.0.2.10", "camera-box"),
                                        (OTHER, "pp", "198.51.100.8", "dstack")):
            Path(self.root, acct).mkdir(parents=True)
            Path(self.root, acct, "boxes.json").write_text(json.dumps(
                {"boxes": {name: {"addresses": [addr], "owner": owner}}}))
        self.home = Path(self.tmp, "home")
        self.home.mkdir()

    def hook(self, command, hook=HOOK, root=None):
        import subprocess
        env = dict(os.environ, HOME=str(self.home),
                   AIRULESET_MEASURE_ROOT=str(root or self.root),
                   AIRULESET_RIG_SSH_LOG_DIR=str(self.logs))
        payload = json.dumps({"tool_name": "Bash", "tool_input": {"command": command}})
        return subprocess.run(["bash", str(hook)], input=payload, capture_output=True,
                              text=True, env=env)

    def window(self, acct, box):
        Path(self.root, acct, "windows").mkdir(exist_ok=True)
        Path(self.root, acct, "windows", "%s.json" % box).write_text(json.dumps({
            "box": box, "account": acct, "state": "open", "until": time.time() + 600,
            "decision": "Sunday service", "opened_at": time.time() - 60}))

    def test_polling_loops_against_a_rig_box_are_blocked(self):
        for cmd in (
            "while true; do ssh strih uptime; sleep 5; done",
            "while :; do ssh admin@192.0.2.10 'cat /proc/loadavg'; sleep 1; done",
            "until ssh strih test -f /tmp/x; do sleep 2; done",
            "for i in $(seq 100); do scp strih:/var/log/obs.log /tmp/; done",
            "watch -n 1 ssh strih uptime",
            "ssh strih uptime; sleep 2; ssh strih uptime; sleep 2; ssh strih uptime",
            "bash -c 'while true; do ssh strih uptime; sleep 1; done'",
            "ssh strih 'while true; do cat /proc/loadavg; sleep 1; done'",
            "timeout 60 sshpass -p x ssh -o BatchMode=yes strih 'watch -n1 uptime'",
            "for i in 1 2 3\ndo\n  rsync -a pp:/var/log/x /tmp/\n  sleep 1\ndone",
        ):
            r = self.hook(cmd)
            self.assertEqual(r.returncode, 2, cmd)
            self.assertIn("airuleset.py measure", r.stderr, cmd)
            self.assertIn("airuleset:rig-ssh-ok", r.stderr, cmd)

    def test_one_off_reads_and_other_hosts_pass(self):
        for cmd in (
            "ssh strih uptime",
            "rsync -a strih:/var/log/obs.log /tmp/",
            "scp /tmp/x 192.0.2.10:/tmp/",
            "while true; do ssh 203.0.113.5 uptime; sleep 1; done",
            "for f in a b; do cat $f; done; ssh strih uptime",
            "ssh-keygen -t ed25519 -f /tmp/k",
            "gh issue comment 1 --body-file - <<'EOF'\nwhile true; do ssh strih x; sleep 1; done\nEOF",
            "git commit -m 'while true; do ssh strih x; done'",
        ):
            r = self.hook(cmd)
            self.assertEqual(r.returncode, 0, "%s\n%s" % (cmd, r.stderr))

    def test_no_registry_allows_everything(self):
        r = self.hook("while true; do ssh strih uptime; sleep 1; done",
                      root=Path(self.tmp, "absent"))
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_another_projects_window_blocks_even_one_read(self):
        self.window(OTHER, "strih")
        r = self.hook("ssh 192.0.2.10 uptime")
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn(OTHER, r.stderr)
        self.assertIn("Sunday service", r.stderr)

    def test_own_window_does_not_block_a_one_off(self):
        self.window(ME, "strih")
        self.assertEqual(self.hook("ssh strih uptime").returncode, 0)

    def test_bypass_marker_is_logged(self):
        r = self.hook("while true; do ssh strih uptime; sleep 5; done"
                      "  # airuleset:rig-ssh-ok owner asked for a 2 min live check")
        self.assertEqual(r.returncode, 0, r.stderr)
        logs = "".join(p.read_text() for p in self.logs.iterdir())
        self.assertIn("owner asked for a 2 min live check", logs)

    def test_bare_bypass_marker_does_not_count(self):
        r = self.hook("while true; do ssh strih uptime; sleep 5; done  # airuleset:rig-ssh-ok")
        self.assertEqual(r.returncode, 2, r.stderr)

    def test_internal_error_fails_open_and_is_logged(self):
        import shutil
        fake = Path(self.tmp, "repo")
        Path(fake, "hooks").mkdir(parents=True)
        for name in ("block-rig-ssh-polling.sh", "rig_ssh_guard.py", "vault_guard_shell.py",
                     "project_account_install_guard.py", "guard_shell_cmd.py",
                     "tuning_cmd.py"):                               # #1490 leg (c)
            shutil.copy(ROOT / "hooks" / name, Path(fake, "hooks", name))
        Path(fake, "cli_measure.py").write_text("raise RuntimeError('broken on purpose')\n")
        r = self.hook("while true; do ssh strih uptime; sleep 1; done",
                      hook=Path(fake, "hooks", "block-rig-ssh-polling.sh"))
        self.assertEqual(r.returncode, 0, r.stderr)
        logs = "".join(p.read_text() for p in self.logs.iterdir())
        self.assertIn("broken on purpose", logs)

    def test_wired_under_pretooluse_bash(self):
        settings = json.loads((ROOT / "settings" / "hooks.json").read_text())
        commands = [h["command"] for block in settings["hooks"]["PreToolUse"]
                    if block.get("matcher") == "Bash" for h in block["hooks"]]
        self.assertIn("bash ~/devel/airuleset/hooks/block-rig-ssh-polling.sh", commands)


class TestReviewRegistry(_Registry):
    """Review round 1: short logins, hostile files, attempts, jobs, ownership."""

    def setUp(self):
        super().setUp()
        self.declare_strih()

    def counting_ss(self, lines_by_call):
        """A fake ``ss`` that prints ``lines_by_call[n]`` on its n-th call, and
        (like the real one) shows TIME-WAIT rows only with ``-a``."""
        bindir = Path(self.tmp, "bin2")
        bindir.mkdir(exist_ok=True)
        count = Path(self.tmp, "ss.count")
        count.write_text("0")
        script = ["#!/bin/sh", 'n=$(cat "%s"); echo $((n+1)) > "%s"' % (count, count),
                  'case "$*" in *a*) all=1;; *) all=0;; esac']
        for i, lines in enumerate(lines_by_call):
            script.append('if [ "$n" = %d ]; then :' % i)
            for ln in lines:
                if ln.startswith("TIME-WAIT"):
                    script.append('  [ $all = 1 ] && echo "%s"' % ln)
                else:
                    script.append('  echo "%s"' % ln)
            script.append("fi")
        Path(bindir, "ss").write_text("\n".join(script) + "\nexit 0\n")
        Path(bindir, "ss").chmod(0o755)
        p = mock.patch.dict(os.environ, {"PATH": "%s:%s" % (bindir, os.environ["PATH"])})
        p.start()
        self.addCleanup(p.stop)

    def test_time_wait_logins_are_counted(self):
        self.counting_ss([["TIME-WAIT 0 0 10.0.0.5:51000 192.0.2.10:22"]])
        rc, out = self.run_cli("preflight", "strih", "--seconds", "1")
        self.assertEqual(rc, 3, out)

    def test_every_sample_counts(self):
        self.counting_ss([[], [], ["ESTAB 0 0 10.0.0.5:51009 192.0.2.10:22"]])
        rc, out = self.run_cli("preflight", "strih", "--seconds", "3")
        self.assertEqual(rc, 3, out)
        self.assertIn("1 ssh connection", out)

    def test_local_process_naming_the_box_is_listed(self):
        # its own box + address: a real process is visible to every parallel
        # test worker, and 192.0.2.10 (strih) would make their preflights unclean
        import subprocess
        self.write(ME, "boxes.json",
                   {"boxes": {"proc-box": {"addresses": ["192.0.2.77"], "owner": "camera-box"}}})
        self.counting_ss([[]])
        proc = subprocess.Popen(["bash", "-c", 'exec -a ssh python3 -c "import time; '
                                 'time.sleep(30)" -o BatchMode=yes 192.0.2.77 uptime'])
        self.addCleanup(lambda: (proc.kill(), proc.wait()))
        time.sleep(0.5)
        rc, out = self.run_cli("preflight", "proc-box", "--seconds", "1")
        self.assertEqual(rc, 3, out)
        self.assertIn("process", out)
        self.assertIn(str(proc.pid), out)

    def test_fifo_and_symlink_are_never_read(self):
        import subprocess
        os.mkfifo(Path(self.root, OTHER, "boxes.json"))
        os.symlink(Path(self.root, ME, "boxes.json"), Path(self.root, OTHER, "jobs.json"))
        code = ("import cli_measure, json; b = cli_measure.load_boxes(); "
                "print(json.dumps(b)); print(cli_measure.jobs_for('strih'))")
        r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                           timeout=20, cwd=str(ROOT),
                           env=dict(os.environ, AIRULESET_MEASURE_ROOT=str(self.root)))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("strih", r.stdout)

    def test_attempts_are_limited_per_decision(self):
        for attempt in (1, 2):
            self.clean_preflight()
            rc, out = self.run_cli(*self.open_args())
            self.assertEqual(rc, 0, "attempt %d: %s" % (attempt, out))
            self.run_cli("window", "close", "strih", "--verdict", "clean", "--compared", "same with and without")
        self.clean_preflight()
        rc, out = self.run_cli(*self.open_args())
        self.assertEqual(rc, 2, out)
        self.assertIn("attempt", out)

    def test_expired_unclosed_window_must_be_closed_first(self):
        self.clean_preflight()
        self.assertEqual(self.run_cli(*self.open_args())[0], 0)
        self.now += 2 * 3600
        self.clean_preflight()
        rc, out = self.run_cli(*self.open_args())
        self.assertEqual(rc, 2, out)
        self.assertIn("window close", out)

    def test_only_a_declaring_project_opens_a_window(self):
        self.write(OTHER, "boxes.json", {"boxes": {
            "pp": {"addresses": ["198.51.100.8"], "owner": "dstack"}}})
        self.counting_ss([[]])
        self.run_cli("preflight", "pp", "--seconds", "1")
        argv = list(self.open_args())
        argv[2] = "pp"
        rc, out = self.run_cli(*argv)
        self.assertEqual(rc, 2, out)
        self.assertIn("boxes declare", out)

    def test_jobs_declare_list_and_validation(self):
        rc, out = self.run_cli("jobs", "declare", "obs-log-watchdog", "--box", "strih",
                               "--every", "60s", "--in-window", "skip")
        self.assertEqual(rc, 0, out)
        rc, out = self.run_cli("jobs", "declare", "x", "--box", "strih", "--every", "60s",
                               "--in-window", "maybe")
        self.assertEqual(rc, 2, out)
        rc, out = self.run_cli("jobs", "list", "strih")
        self.assertIn("obs-log-watchdog", out)
        self.write(OTHER, "jobs.json", {"jobs": [
            {"name": "bad", "box": "strih", "every": "1s", "in_window": "whatever"}]})
        self.counting_ss([[]])
        rc, out = self.run_cli("preflight", "strih", "--seconds", "1")
        self.assertIn("INVALID", out)

    def test_unprovisioned_dir_is_a_clear_refusal(self):
        own = Path(self.root, ME)
        for f in own.iterdir():
            f.unlink()
        own.chmod(0o555)
        self.addCleanup(own.chmod, 0o755)
        rc, out = self.run_cli("burned", "add", "strih", "--method", "a", "--found", "b",
                               "--instead", "c")
        self.assertEqual(rc, 2, out)
        self.assertIn("bootstrap", out)


class TestReviewClassifier(TestRigSshHook):
    """Review round 1: classifier false negatives and false positives."""

    def setUp(self):
        super().setUp()
        Path(self.root, ME, "boxes.json").write_text(json.dumps({"boxes": {
            "strih": {"addresses": ["192.0.2.10", "2001:db8::10"], "owner": "camera-box"}}}))

    def test_more_polling_shapes_are_blocked(self):
        for cmd in (
            "while true; do ssh 2001:db8::10 uptime; sleep 1; done",
            "while true; do ssh admin@2001:db8:0::10 uptime; sleep 1; done",
            "{ while true; do ssh strih uptime; sleep 1; done; } | tee log",
            "if true; then while true; do ssh strih uptime; sleep 1; done; fi",
            "watch -d -n 1 ssh strih uptime",
            "ssh strih bash -s <<'EOF'\nwhile true; do cat /proc/loadavg; sleep 1; done\nEOF",
            "while true; do timeout -s KILL 5 ssh strih uptime; sleep 1; done",
            "while true; do ionice -c 3 ssh strih uptime; sleep 1; done",
            "while true; do sftp strih:/tmp/x /tmp/; sleep 1; done",
            "while true; do autossh -M 0 strih uptime; sleep 1; done",
            "for i in 1 2 3; do ssh strih cat /proc/net/dev; sleep 1; done",
            "for i in {1..500}; do ssh strih uptime; done",
        ):
            r = self.hook(cmd)
            self.assertEqual(r.returncode, 2, cmd)

    def test_deploy_shapes_pass(self):
        for cmd in (
            "ssh strih 'sudo systemctl restart obs; sleep 5; systemctl is-active obs'",
            "scp bin strih:/tmp/ && ssh strih 'sudo systemctl restart x' && sleep 3 && "
            "ssh strih systemctl is-active x",
            "for f in a.conf b.conf; do scp $f strih:/etc/x/; done",
        ):
            r = self.hook(cmd)
            self.assertEqual(r.returncode, 0, "%s\n%s" % (cmd, r.stderr))

    def test_block_names_who_declared_the_box(self):
        r = self.hook("while true; do ssh strih uptime; sleep 1; done")
        self.assertIn("declared by %s" % ME, r.stderr)

    def test_hook_is_executable(self):
        self.assertTrue(HOOK.stat().st_mode & 0o111)


INJECTOR = ROOT / "hooks" / "inject-situational-rule.sh"
RULE = ROOT / "rules" / "measurement-gate.md"
TOPIC = 'source="airuleset:measurement-gate"'


class TestRuleAndTrigger(unittest.TestCase):
    """rules/measurement-gate.md reaches the session on the ACTION (a measure
    command, or measurement words next to ssh/scp/rsync), never always-on."""

    def inject(self, command):
        import subprocess
        import uuid
        tmp = tempfile.mkdtemp(prefix="inject-1419-")
        self.addCleanup(lambda: __import__("shutil").rmtree(tmp, True))
        env = dict(os.environ, HOME=tmp, TMPDIR=tmp)
        payload = json.dumps({"session_id": "s1419-" + uuid.uuid4().hex,
                              "tool_name": "Bash", "tool_input": {"command": command}})
        r = subprocess.run(["bash", str(INJECTOR)], input=payload, capture_output=True,
                           text=True, env=env)
        if not r.stdout.strip():
            return ""
        return json.loads(r.stdout)["hookSpecificOutput"]["additionalContext"]

    def test_rule_content(self):
        text = RULE.read_text(encoding="utf-8")
        self.assertTrue(text.startswith("---\npaths:"))
        for token in ("measure preflight", "measure window open", "--decision",
                      "--stop-rules-checked", "--tool-memory", "measure burned list",
                      "measure check", "--method-fixed", "one-off read",
                      "more than one sample", "jobs.json"):
            self.assertIn(token, text, token)
        for case in ("Reading a large log over ssh from several watchdogs made a program link drop",
                     "A logger that kept every sample filled the memory", "`ethtool -C`",
                     "the effect you measure can trigger a stop rule",
                     "neither MCP calls through the remoteos gateway nor jobs on other hosts",
                     "Without a decision there is no measurement"):
            self.assertIn(case, text, case)

    def test_not_always_on(self):
        profile = (ROOT / "profiles" / "universal.profile").read_text()
        self.assertNotIn("measurement-gate", profile)

    def test_fires_on_the_action(self):
        for cmd in ("python3 ~/devel/airuleset/airuleset.py measure preflight strih",
                    "ssh strih 'sudo tcpdump -i eth0 -c 1000 -w /tmp/x.pcap'",
                    'ssh strih "vmstat 1 60"',
                    "ssh strih uptime  # meranie záťaže počas služby",
                    "for i in 1 2 3; do ssh 192.0.2.10 cat /proc/net/dev; done  # load test"):
            self.assertTrue(TOPIC in self.inject(cmd), cmd)

    def test_silent_on_everyday_commands(self):
        for cmd in ("ssh strih uptime", "ssh-keygen -t ed25519 -f /tmp/k",
                    "git push origin dev", "python3 -m pytest -q tests/test_measure_gate_1419.py",
                    "rsync -a dist/ web:/srv/app/",
                    "python3 -c 'import asyncio; asyncio.create_task(x)'",
                    "curl -s https://example.com/latency",
                    "ssh strih 'grep error /var/log/latency.log'"):
            self.assertFalse(TOPIC in self.inject(cmd), cmd)

    def test_wins_over_cofiring_deploy_rows(self):
        """An rsync that measures fires deploy-ssh + post-deploy-verification too;
        the measurement rule is ordered first so it is never the deferred one."""
        out = self.inject("rsync -a strih:/var/log/load-test-samples.csv /tmp/")
        self.assertTrue(TOPIC in out, "measurement rule deferred")
        self.assertIn('source="airuleset:deploy-ssh"', out)

    def test_pattern_is_linear(self):
        conf = (ROOT / "hooks" / "situational-triggers.conf").read_text(encoding="utf-8")
        rows = [ln.split("\t") for ln in conf.splitlines()
                if ln.startswith("measurement-gate\t")]
        self.assertTrue(rows)
        import re
        for row in rows:
            rx = re.compile(row[2])
            for hay in ("meran" * 4000, "ssh " * 4000, "measur ssh" * 2000, "ssh" + "x" * 50000):
                t0 = time.monotonic()
                rx.search(hay)
                self.assertLess(time.monotonic() - t0, 1.0)


if __name__ == "__main__":
    unittest.main()
