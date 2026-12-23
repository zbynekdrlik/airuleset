"""#1434 (owner 23.12.2026): a session file must not grow without end. Claude Code only
appends to it, so the launcher shrinks a file over 100 MiB before it resumes it.

Three things were learned on gatekeeper's files of 2.0 and 1.5 GB: the compactor's process
has to live until its rewrite is done, `call-started` rows go away with it, and the goal is
lost with it, so the launcher gives it back as the first prompt."""
import contextlib
import io
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import cli_claude_scripts as scripts                      # noqa: E402
import cli_session_shrink as ss                           # noqa: E402
import test_session_shrink_1395 as base                   # noqa: E402
import test_session_shrink_goal_1434 as goals             # noqa: E402

# the real one answers at once, compacts, and rewrites the file only then, as long as its input is open
SLOW = '''if mode == "slow":
    import threading, time
    asked = json.loads(sys.stdin.readline())
    assert asked["message"]["content"] == "/compact", asked
    print(json.dumps({"type": "result", "result": ""}), flush=True)
    time.sleep(0.3)
    open(path, "a").write('{"parentUuid":null,"type":"system","subtype":"compact_boundary","uuid":"b-slow","sessionId":"x"}\\n')
    print(json.dumps({"type": "result", "result": ""}), flush=True)
    threading.Thread(target=lambda: (sys.stdin.read(), os._exit(0)), daemon=True).start()   # input closed = gone
    open(path + ".compact.tmp.slow", "w").write("x\\n")
    time.sleep(1.2)
    os.unlink(path + ".compact.tmp.slow")
'''


class RewriteOfABigFile(base._Box):
    def setUp(self):
        super().setUp()
        with open(self.bin, "w") as fh:
            fh.write(base.FAKE.replace('if mode == "fail":\n', SLOW + 'if mode == "fail":\n', 1))

    def test_the_compactor_lives_until_its_rewrite_is_done(self):
        p = self.write(base._session(self.cwd))
        res = self.shrink(p, mode="slow")
        self.assertEqual(res["action"], "shrunk")
        self.assertLess(res["after"], res["before"])
        self.assertEqual([n for n in os.listdir(self.proj) if ".compact.tmp." in n], [])

    def test_a_compactor_that_never_rewrites_is_not_waited_for_long(self):
        p = self.write(base._session(self.cwd))
        with mock.patch.object(ss, "REWRITE_START_S", 1):
            with self.assertRaises(ss.Refused):
                self.shrink(p, mode="noop")

    def test_the_marker_of_a_started_call_may_go(self):
        lines = base._session(self.cwd)
        lines.insert(3, base._meta("call-started", toolUseId="t", name="Bash"))
        with open(self.bin) as fh:
            fake = fh.read()
        with open(self.bin, "w") as fh:
            fh.write(fake.replace('if mode == "drop":\n', 'meta.pop("call-started", None)\nif mode == "drop":\n', 1))
        self.assertEqual(self.shrink(self.write(lines))["action"], "shrunk")


class StillFoundByContinue(base._Box):
    """`claude -c` offers a file by its FIRST `entrypoint` (trials on dev1, 24.12., 2.1.357): after a
    rewrite that is the compactor's `sdk-cli`, so the window's next start said "No conversation found"."""

    ROW = '{"parentUuid":null,"type":"attachment","uuid":"e%d","entrypoint":"%s"}\n'

    def rewritten(self, before, after):
        with open(self.bin, "w") as fh:
            fh.write(base.FAKE + "with open(path) as fh:\n    body = fh.read()\nopen(path, 'w').write(%r + body + %r)\n"
                     % (self.ROW % (1, after), self.ROW % (2, after)))
        p = self.write([(self.ROW % (0, before)).strip()] + base._session(self.cwd))
        self.assertEqual(self.shrink(p)["action"], "shrunk")
        with open(p) as fh:
            return [json.loads(x)["entrypoint"] for x in fh if '"entrypoint"' in x], p

    def test_a_window_stays_a_window(self):
        self.assertEqual(self.rewritten("cli", "sdk-cli")[0], ["cli", "sdk-cli"])

    def test_a_program_stays_a_program(self):
        self.assertEqual(self.rewritten("sdk-cli", "sdk-cli")[0], ["sdk-cli", "sdk-cli"])

    def test_the_rows_of_a_window_are_not_touched(self):
        self.assertEqual(self.rewritten("cli", "cli")[0], ["cli", "cli"])


class AtTheStart(base._Box):
    def start(self, mode="gc", floor=0, **kw):
        env = dict(os.environ, FAKE_LOG=self.log, FAKE_MODE=mode, HOME=self.home,
                   FAKE_TRANSCRIPT=os.path.join(self.proj, base.SID + ".jsonl"))
        err = io.StringIO()
        with mock.patch.object(ss, "START_MIN_BYTES", floor), contextlib.redirect_stderr(err):
            goal = ss.start(cwd=self.cwd, home=self.home, claude_bin=self.bin, env=env, **kw)
        return goal, err.getvalue()

    def test_a_big_file_is_shrunk_and_the_goal_given_back(self):
        p = self.write(base._session(self.cwd) + [goals._arm(), goals._goal(False)])
        before = os.path.getsize(p)
        goal, said = self.start()
        # `-c` passes over a file whose rows are all the compactor's (trial 24.12.): "No conversation found"
        self.assertEqual(goal, "--resume\n%s\n--\n/goal x\n" % base.SID)
        self.assertLess(os.path.getsize(p), before)
        self.assertIn("MB", said)
        self.assertIn("zmenš", said)

    def test_a_goal_that_ended_is_not_set_again(self):
        self.write(base._session(self.cwd) + [goals._arm(), goals._goal(False), goals._goal(True)])
        self.assertEqual(self.start()[0], "--resume\n%s\n" % base.SID)
        self.assertTrue(self.backups())

    def test_a_small_file_costs_nothing_and_says_nothing(self):
        self.write(base._session(self.cwd))
        self.assertEqual(self.start(floor=100 * ss.MIB), ("", ""))
        self.assertFalse(os.path.exists(self.log))

    def test_a_failure_leaves_the_file_and_the_start_alone(self):
        p = self.write(base._session(self.cwd) + [goals._arm(), goals._goal(False)])
        before = Path(p).read_bytes()
        goal, said = self.start(mode="fail")
        self.assertEqual((goal, Path(p).read_bytes()), ("", before))     # Claude Code restores the goal itself
        self.assertIn("bez zmeny", said)

    def test_only_the_newest_conversation_is_touched(self):
        old = self.write(base._session(self.cwd), name=base.OTHER)
        os.utime(old, ns=(base.OLD_NS - 10 ** 12, base.OLD_NS - 10 ** 12))
        self.write(base._session(self.cwd))
        self.start()
        self.assertEqual(self.backups(base.OTHER), [])
        self.assertTrue(self.backups())

    def test_a_programs_conversation_is_passed_over_as_by_continue(self):
        self.write([StillFoundByContinue.ROW.strip() % (0, "cli")] + base._session(self.cwd))
        newer = self.write([StillFoundByContinue.ROW.strip() % (0, "sdk-cli")], name=base.OTHER)
        os.utime(newer)
        self.assertIn(base.SID, self.start()[0])

    def test_a_folder_without_a_conversation(self):
        self.assertEqual(self.start(), ("", ""))


class Launcher(unittest.TestCase):
    """The real launcher against a fake claude and a fake shrink tool."""

    def run_it(self, *args, size=101, tool='printf "%s\\n" --resume abc -- "/goal finish it"', name="s.jsonl"):
        import tempfile
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        home, cwd = os.path.join(d.name, "home"), os.path.join(d.name, "work")
        proj = os.path.join(home, ".claude", "projects", cwd.replace("/", "-").replace(".", "-").replace("_", "-"))
        for x in (cwd, proj, os.path.join(home, ".local/bin"), os.path.join(home, "devel/airuleset")):
            os.makedirs(x)
        with open(os.path.join(proj, name), "wb") as f:
            f.truncate(size * ss.MIB)
        with open(os.path.join(home, "devel/airuleset/cli_session_shrink.py"), "w") as f:
            f.write("import subprocess, sys\nassert sys.argv[1:] == ['--start'], sys.argv\nopen(%r, 'w').close()\nsys.exit(subprocess.call(%r, shell=True))\n"
                    % (os.path.join(d.name, "called"), tool))
        with open(os.path.join(home, ".local/bin/claude"), "w") as f:
            f.write('#!/bin/bash\n[ -z "$CLAUDE_CODE_NO_FLICKER" ] || echo no-flicker\nprintf "%s\\n" "$@"\n')
        os.chmod(os.path.join(home, ".local/bin/claude"), 0o755)
        script = os.path.join(d.name, "launch.sh")
        with open(script, "w") as f:
            f.write(scripts.render_claude_launch_script())
        r = subprocess.run(["bash", script, *args], cwd=cwd, capture_output=True, text=True, timeout=30,
                           env={"HOME": home, "PATH": os.environ["PATH"]})
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout.splitlines(), os.path.exists(os.path.join(d.name, "called"))

    def test_the_shrunk_conversation_is_resumed_with_its_goal(self):
        for mode in ("default", "ultracode", "fullscreen"):
            with self.subTest(mode):
                argv, called = self.run_it(mode)
                self.assertTrue(called)
                self.assertNotIn("-c", argv)
                self.assertEqual(argv[-4:], ["--resume", "abc", "--", "/goal finish it"])      # after `--`: --allowedTools takes a list

    def test_when_nothing_was_shrunk_the_start_is_as_before(self):
        argv, called = self.run_it("default", tool="true")
        self.assertEqual((called, "--" in argv, "-c" in argv), (True, False, True))

    def test_a_failing_tool_never_stops_the_start(self):
        argv, _called = self.run_it("default", tool="exit 7")
        self.assertIn("-c", argv)
        self.assertNotIn("--", argv)

    def test_what_each_mode_starts(self):
        for mode, resumed, flicker in (("default", True, False), ("ultracode", True, False), ("fullscreen", True, True),
                                       ("new", False, False), ("plain", False, False)):
            with self.subTest(mode):
                argv, _called = self.run_it(mode, size=1)
                self.assertEqual(("-c" in argv, "no-flicker" in argv), (resumed, flicker))
                self.assertEqual("--dangerously-skip-permissions" in argv and "--model" in argv, mode != "plain")

    def test_a_small_file_never_starts_the_tool(self):
        self.assertFalse(self.run_it("default", size=99)[1])

    def test_the_plain_and_the_new_mode_and_own_arguments_are_left_alone(self):
        for args in (("plain",), ("new",), ("default", "--resume", "abc")):
            with self.subTest(args):
                argv, called = self.run_it(*args)
                self.assertEqual((called, "--" in argv), (False, False))


if __name__ == "__main__":
    unittest.main()
