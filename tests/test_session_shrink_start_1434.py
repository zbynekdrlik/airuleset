"""#1434 (owner 23.12.2026): a session file must not grow without end. Claude Code only
appends to it, so the launcher shrinks a file over 100 MiB before it resumes it.

Three things were learned on gatekeeper's files of 2.0 and 1.5 GB: the compactor's process
has to live until its rewrite is done, `call-started` rows go away with it, and the goal is
lost with it, so the launcher gives it back as the first prompt."""
import contextlib
import gzip
import io
import json
import os
import signal
import subprocess
import sys
import threading
import time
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
        with open(self.bin, "w") as fh:         # and it does not end with its input either
            fh.write(base.FAKE.replace('if mode == "fail":\n', """if mode == "stuck":
    import time
    print(json.dumps({"type": "system", "subtype": "compact_boundary"}), flush=True)
    time.sleep(100)
if mode == "fail":
""", 1))
        t0 = time.monotonic()
        with mock.patch.object(ss, "REWRITE_START_S", 1), mock.patch.object(ss, "END_S", 1):
            with self.assertRaisesRegex(ss.Refused, "no rewrite"):
                self.shrink(self.write(base._session(self.cwd)), mode="stuck")
        self.assertLess(time.monotonic() - t0, 20)

    def test_an_answer_without_a_compaction_ends_the_wait(self):
        with open(self.bin, "w") as fh:
            fh.write(base.FAKE.replace('if mode == "fail":\n', """if mode == "refuses":
    sys.stdin.readline()
    print(json.dumps({"type": "result", "result": "Not enough messages to compact."}), flush=True)
    sys.stdin.read()
    sys.exit(0)
if mode == "fail":
""", 1))
        t0 = time.monotonic()
        with self.assertRaisesRegex(ss.Refused, "Not enough messages"):
            self.shrink(self.write(base._session(self.cwd)), mode="refuses")
        self.assertLess(time.monotonic() - t0, 10)

    def test_a_big_backup_is_whole(self):
        p = self.write(base._session(self.cwd))
        before = Path(p).read_bytes()
        with mock.patch.object(ss, "PACK_BYTES", 700):          # many pieces, more than there are cores
            self.assertEqual(self.shrink(p)["action"], "shrunk")
        with gzip.open(os.path.join(self.proj, self.backups()[0])) as fh:
            self.assertEqual(fh.read(), before)

    def test_what_a_killed_run_left_is_removed(self):
        left = os.path.join(self.proj, ".%s.jsonl.shrink-0123456789ab.tmp" % base.SID)
        Path(left).write_text("half")
        self.shrink(self.write(base._session(self.cwd)))
        self.assertFalse(os.path.exists(left))

    def test_the_marker_of_a_started_call_may_go(self):
        lines = base._session(self.cwd)
        lines.insert(3, base._meta("call-started", toolUseId="t", name="Bash"))
        with open(self.bin) as fh:
            fake = fh.read()
        with open(self.bin, "w") as fh:
            fh.write(fake.replace('if mode == "drop":\n', 'meta.pop("call-started", None)\nif mode == "drop":\n', 1))
        self.assertEqual(self.shrink(self.write(lines))["action"], "shrunk")


STOP = json.dumps({"type": "user", "uuid": "stop", "sessionId": base.SID, "origin": {"kind": "human"},
                   "promptSource": "typed", "timestamp": "2026-12-21T04:00:00Z",
                   "message": {"role": "user", "content": "pauzni sa"}}, separators=(",", ":"))


class StillFoundByContinue(base._Box):
    """`claude -c` offers a file by the first `entrypoint` in its first 64 KB, and when there is none by
    the LAST one in its last 64 KB (trials on dev1, 24. and 25.12., 2.1.357). After a rewrite that can be
    the compactor's `sdk-cli`, so the window's next start said "No conversation found"."""

    ROW = '{"parentUuid":null,"type":"attachment","uuid":"e%d","entrypoint":"%s"}\n'

    def rewritten(self, before, after, filling=0):
        with open(self.bin, "w") as fh:
            fh.write(base.FAKE + "with open(path) as fh:\n    body = fh.read()\nopen(path, 'w').write(%r + body + %r)\n"
                     % ('{"type":"ai-title","x":"%s"}\n' % ("x" * filling) + self.ROW % (1, after), self.ROW % (2, after)))
        p = self.write([(self.ROW % (0, before)).strip()] * bool(before) + base._session(self.cwd, pad=50 + filling // 200))
        self.assertEqual(self.shrink(p)["action"], "shrunk")
        with open(p) as fh:
            return [json.loads(x)["entrypoint"] for x in fh if '"entrypoint"' in x], p

    def test_a_window_stays_a_window(self):
        self.assertEqual(self.rewritten("cli", "sdk-cli")[0], ["cli", "sdk-cli"])

    def test_a_file_that_does_not_say_what_it_is_counts_as_a_window(self):
        self.assertEqual(self.rewritten("", "sdk-cli")[0], ["cli", "sdk-cli"])

    def test_a_program_stays_a_program(self):
        self.assertEqual(self.rewritten("sdk-cli", "sdk-cli")[0], ["sdk-cli", "sdk-cli"])

    def test_behind_a_long_head_the_last_row_decides(self):
        """The compactor puts megabytes of `data-flow-records` first and its own rows last. The rewrite
        was undone each time, so no such file ever shrank (obs, 25.12.2026: 204 MB, the rewrite had 4)."""
        values, p = self.rewritten("cli", "sdk-cli", 70000)
        self.assertEqual(values, ["sdk-cli", "cli"])
        self.assertEqual(ss.shown_entrypoint(p)[1], "cli")

    def test_behind_a_long_head_a_program_stays_a_program(self):
        self.assertEqual(self.rewritten("sdk-cli", "sdk-cli", 70000)[0], ["sdk-cli", "sdk-cli"])

    def test_without_one_at_either_end_it_is_offered(self):
        p = self.write(base._session(self.cwd))
        self.assertIsNone(ss.shown_entrypoint(p))
        with open(p, "w") as fh:
            fh.write('{"x":"%s"}\n' % ("x" * 70000) + self.ROW % (1, "sdk-cli") + '{"x":"%s"}\n' % ("x" * 70000))
        self.assertIsNone(ss.shown_entrypoint(p))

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

    def test_after_a_failure_it_is_tried_again_when_the_file_has_grown(self):
        p = self.write(base._session(self.cwd))
        self.start(mode="fail")
        self.assertEqual(self.backups(), [])             # the file is unchanged, so its copy is worth nothing
        os.unlink(self.log)
        self.assertEqual((self.start(), os.path.exists(self.log)), (("", ""), False))
        with open(p, "a") as fh:
            fh.write(base._meta("ai-title", aiTitle="t3") + "\n")
        with mock.patch.object(ss, "REGROWN_BYTES", 10):
            self.assertIn(base.SID, self.start()[0])

    def test_a_used_up_limit_is_no_try(self):
        """It ends by itself, and the file need not grow until then (david4, 2.1.2027)."""
        hit = "You've hit your weekly limit · resets 10am (Europe/Prague)"
        probe = json.dumps({"type": "result", "is_error": True, "result": hit, "usage": {"x": "y" * 400}})     # much follows the text
        for in_probe, answer in ((False, "Error during compaction: " + hit), (False, "You've hit your monthly spend limit"), (True, probe)):
            self.setUp()
            p = self.write(base._session(self.cwd))
            before, code = Path(p).read_bytes(), Path(self.bin).read_text()
            where = 'if "--fork-session" in sys.argv:'
            self.assertIn(where, code)
            Path(self.bin).write_text(code.replace(where, 'if ("--fork-session" in sys.argv) == %r: print(%r); sys.exit(1)\n%s' % (in_probe, answer, where), 1))
            goal, said = self.start()
            self.assertEqual((goal, Path(p).read_bytes(), self.backups()), ("", before, []), answer)
            self.assertIn("limit", said)
            Path(self.bin).write_text(code)
            self.assertIn(base.SID, self.start()[0], answer)

    def test_a_limit_known_to_be_used_up_costs_nothing(self):
        self.write(base._session(self.cwd))
        cache = Path(self.home, ".claude", "airuleset-usage-cache.json")
        for year, goal in (("2999", ""), ("2001", base.SID)):
            cache.write_text(json.dumps({"windows": [{"percent": 100, "model": None, "resets_at": year + "-01-02T09:00:00+00:00"}]}))
            got, said = self.start()
            self.assertIn(goal, got)
            self.assertEqual((os.path.exists(self.log), "limit" in said), (bool(goal), not goal))

    def test_a_file_that_stays_big_is_not_shrunk_at_every_start(self):
        self.write(base._session(self.cwd))
        self.assertIn(base.SID, self.start()[0])
        os.unlink(self.log)
        self.assertEqual((self.start(), os.path.exists(self.log)), (("", ""), False))

    def test_a_conversation_the_owner_stopped_is_left_as_it_is(self):
        """The first prompt would set it to work again, and the rewrite would drop the stop (#1257)."""
        p = self.write(base._session(self.cwd) + [goals._arm(), goals._goal(False), STOP])
        before = Path(p).read_bytes()
        self.assertEqual(self.start(), ("", ""))
        self.assertEqual(Path(p).read_bytes(), before)

    def test_a_run_that_was_killed_after_the_rewrite_gives_its_goal_back_at_the_next_start(self):
        """Terminal closed, OOM, reboot: the goal is no longer in the file, and the first row is the compactor's."""
        p = self.write([StillFoundByContinue.ROW.strip() % (0, "sdk-cli")] + base._session(self.cwd))
        Path(p + ".shrink-goal").write_text("x")
        self.assertEqual(self.start(floor=100 * ss.MIB)[0], "--resume\n%s\n--\n/goal x\n" % base.SID)
        self.assertEqual(ss.shown_entrypoint(p)[1], "cli")
        self.assertEqual(self.start(floor=100 * ss.MIB)[0][-8:], "/goal x\n")      # until the file has it again
        with open(p, "a") as fh:
            fh.write(goals._arm() + "\n" + goals._goal(False) + "\n")
        self.assertNotIn("/goal", self.start(floor=100 * ss.MIB)[0])
        self.assertEqual([n for n in os.listdir(self.proj) if "goal" in n], [])
        self.assertEqual(self.start(floor=100 * ss.MIB), ("", ""))

    def test_a_killed_run_leaves_a_window_also_behind_a_long_head(self):
        p = self.write(base._session(self.cwd))
        with open(p, "a") as fh:
            fh.write('{"type":"ai-title","x":"%s"}\n' % ("x" * 70000) + StillFoundByContinue.ROW % (1, "sdk-cli"))
        Path(p + ".shrink-goal").write_text("x")
        self.assertIn("/goal x", self.start(floor=100 * ss.MIB)[0])
        self.assertEqual(ss.shown_entrypoint(p)[1], "cli")

    def test_a_rewrite_that_ends_with_an_error_and_cannot_be_undone_stays_a_window(self):
        """The disk is full: the smaller file is in place, the original does not come back (review)."""
        p = self.write([StillFoundByContinue.ROW.strip() % (0, "cli")] + base._session(self.cwd))

        def rewritten(path, *a, **kw):
            Path(path).write_text(StillFoundByContinue.ROW % (1, "sdk-cli"))
            return 3, "it ended badly"
        with mock.patch.object(ss, "native_compact", rewritten), mock.patch.object(ss, "_restore", side_effect=OSError("full")):
            self.start()
        self.assertEqual(ss.shown_entrypoint(p)[1], "cli")

    def test_a_goal_left_by_a_killed_run_is_not_set_in_a_conversation_the_owner_stopped_since(self):
        p = self.write(base._session(self.cwd) + [STOP])
        Path(p + ".shrink-goal").write_text("x")
        self.assertNotIn("/goal", self.start(floor=100 * ss.MIB)[0])
        self.assertEqual([n for n in os.listdir(self.proj) if "goal" in n], [])

    def test_a_repaired_old_conversation_does_not_come_before_todays(self):
        old = self.write([StillFoundByContinue.ROW.strip() % (0, "sdk-cli")] + base._session(self.cwd), name=base.OTHER)
        Path(old + ".shrink-goal").write_text("x")
        os.utime(self.write(base._session(self.cwd)), ns=(base.OLD_NS + 10 ** 12, base.OLD_NS + 10 ** 12))
        self.assertEqual(self.start(floor=100 * ss.MIB), ("", ""))
        self.assertEqual(ss.shown_entrypoint(old)[1], "cli")
        self.assertEqual(os.stat(old).st_mtime_ns, base.OLD_NS)

    def test_what_a_killed_run_left_running_is_ended_first(self):
        """It has its own session, and would put its rewrite in place after the note was used up (review)."""
        p = self.write(base._session(self.cwd))
        Path(p + ".shrink-goal").write_text("x")
        left = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)", "--resume", base.SID, "-p", "--input-format",
                                 *ss.ISOLATION_ARGS], start_new_session=True)
        self.addCleanup(left.wait)
        self.addCleanup(left.kill)
        other = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)", "--resume", base.SID, "--fork-session", "-p"],
                                 start_new_session=True)
        self.addCleanup(other.wait)
        self.addCleanup(other.kill)
        threading.Thread(target=left.wait, daemon=True).start()
        self.assertIn("/goal x", self.start(floor=100 * ss.MIB)[0])
        self.assertEqual((left.wait(5), other.poll()), (-signal.SIGKILL, None))      # what a person runs stays

    def test_a_run_that_was_killed_before_the_rewrite_sets_no_second_goal(self):
        p = self.write(base._session(self.cwd) + [goals._arm(), goals._goal(False)])
        Path(p + ".shrink-goal").write_text("x")
        self.assertNotIn("/goal", self.start(floor=100 * ss.MIB)[0])
        self.assertEqual([n for n in os.listdir(self.proj) if "goal" in n], [])

    def test_the_goal_is_kept_on_disk_while_the_rewrite_runs(self):
        p = self.write(base._session(self.cwd) + [goals._arm(), goals._goal(False)])
        seen = []
        real = ss.native_compact
        with mock.patch.object(ss, "native_compact", lambda *a, **kw: (seen.append(Path(p + ".shrink-goal").read_text()),
                                                                       real(*a, **kw))[1]):
            self.start()
        self.assertEqual((seen, os.path.exists(p + ".shrink-goal")), (["x"], True))     # who gets it may be gone

    def test_the_goal_is_owed_until_the_file_has_a_goal_row_again(self):
        p = self.write(base._session(self.cwd) + [goals._arm(), goals._goal(False)])
        self.assertEqual(ss.owed_goal(p), "")                                     # never shrunk
        self.assertIn("/goal x", self.start()[0])
        self.assertEqual(ss.owed_goal(p), "x")
        with open(p, "a") as fh:
            fh.write(goals._arm() + "\n")
        self.assertEqual((ss.owed_goal(p), os.path.exists(p + ".shrink-goal")), ("", True))

    def test_a_goal_that_is_still_owed_is_never_written_over(self):
        """The process that ended is still seen by the first look and no longer by the second (review)."""
        p = self.write(base._session(self.cwd))
        Path(p + ".shrink-goal").write_text("x")
        before = Path(p).read_bytes()
        with mock.patch.object(ss, "claude_reason", side_effect=["it runs", "", "", "", ""]):
            self.assertEqual(self.start()[0], "")
        self.assertEqual((Path(p + ".shrink-goal").read_text(), Path(p).read_bytes()), ("x", before))

    def test_a_shrink_by_hand_uses_up_the_note_whose_goal_was_cleared_since(self):
        """Its rewrite drops the row that says so, and the next start would set the goal again (review)."""
        cleared = goals._arm().replace("Goal set: finish it", "Goal cleared: finish it")
        p = self.write(base._session(self.cwd) + [goals._arm(), cleared])
        note = Path(p + ".shrink-goal")
        for action, kept in (("skip", True), ("shrunk", False)):          # untouched: the start still needs the note
            note.write_text("x")
            with mock.patch.object(ss, "_shrink", lambda *a, **kw: {"action": action}):
                self.assertEqual(ss.shrink(p, home=self.home)["action"], action)
            self.assertEqual(note.exists(), kept)
        Path(p).write_text("".join(row + "\n" for row in base._session(self.cwd)))               # no goal row: still owed
        note.write_text("x")
        with mock.patch.object(ss, "_shrink", lambda *a, **kw: {"action": "shrunk"}):
            ss.shrink(p, home=self.home)
        self.assertTrue(note.exists())

    def test_a_shrink_by_hand_keeps_the_window_of_a_launcher_that_died(self):
        """Its first row is the compactor's, and only the note told the next start that it is a window (review)."""
        p = self.write([StillFoundByContinue.ROW.strip() % (0, "sdk-cli")] + base._session(self.cwd))
        Path(p + ".shrink-goal").write_text("")
        with mock.patch.object(ss, "_shrink", lambda *a, **kw: {"action": "shrunk"}):
            ss.shrink(p, home=self.home)
        self.assertEqual((ss.shown_entrypoint(p)[1], os.path.exists(p + ".shrink-goal")), ("cli", False))

    def test_a_note_that_cannot_be_written_loses_nothing(self):
        self.write(base._session(self.cwd) + [goals._arm(), goals._goal(False)])
        os.makedirs(os.path.join(self.home, ".claude", "airuleset-session-shrink.json.tmp"))
        self.assertIn("/goal x", self.start()[0])

    def test_a_window_opened_meanwhile_keeps_its_conversation_to_itself(self):
        self.write(base._session(self.cwd) + [goals._arm(), goals._goal(False)])
        with mock.patch.object(ss, "claude_reason", return_value="claude pid 1 names it"):
            self.assertEqual(self.start()[0], "")
        self.assertIn("/goal x", self.start(floor=100 * ss.MIB)[0])         # it is given back at the next start

    def test_it_ends_with_its_time(self):
        with open(self.bin, "w") as fh:
            fh.write(base.FAKE.replace('if mode == "fail":\n', 'if mode == "mute":\n    sys.stdin.read()\nif mode == "fail":\n', 1))
        self.write(base._session(self.cwd))
        t0 = time.monotonic()
        with mock.patch.object(ss, "START_TIMEOUT_S", 2):
            self.assertEqual(self.start(mode="mute")[0], "")
        self.assertLess(time.monotonic() - t0, 20)

    def test_a_second_window_does_not_open_it_while_it_is_compacted(self):
        with open(self.bin, "w") as fh:
            fh.write(base.FAKE.replace('if mode == "fail":\n', SLOW + 'if mode == "fail":\n', 1))
        p = self.write(base._session(self.cwd))
        first = threading.Thread(target=self.start, kwargs={"mode": "slow"})
        first.start()
        while not os.path.exists(self.log):             # the compactor runs
            time.sleep(0.05)
        self.assertEqual(self.start(floor=os.path.getsize(p) - 10, mode="slow")[0], "")
        self.assertFalse(any(".compact.tmp." in n for n in os.listdir(self.proj)))
        self.assertTrue(self.backups())
        first.join(30)

    def test_a_second_window_waits_for_the_first(self):
        self.write(base._session(self.cwd))
        with ss.alone(self.home, self.proj):
            t = threading.Thread(target=self.start)
            t.start()
            t.join(0.7)
            self.assertTrue(t.is_alive())
            self.assertFalse(os.path.exists(self.log))
        t.join(30)
        self.assertTrue(self.backups())

    def test_the_time_named_follows_the_size(self):
        self.write(base._session(self.cwd))
        self.assertIn("asi 1 min", self.start()[1])

    def test_the_signals_are_as_before_afterwards(self):
        """An ignored signal is inherited: programs started later could not be ended (0.1.784, first try)."""
        stops = (signal.SIGINT, signal.SIGHUP, signal.SIGTERM)
        before = [signal.getsignal(s) for s in stops]
        for mode in ("noload", "gc"):
            with self.subTest(mode):
                self.write(base._session(self.cwd))
                self.start(mode=mode)
                self.assertEqual([signal.getsignal(s) for s in stops], before)
        with self.assertRaises(ss.Refused):
            self.shrink(self.write(base._session(self.cwd)), mode="noload")
        self.assertEqual([signal.getsignal(s) for s in stops], before)

    def test_a_stop_between_two_steps_never_cuts_the_way_back(self):
        """Review of 0.1.784, one signal before each line: the rejected rewrite stayed, or a failed copy did."""
        def stop():
            os.kill(os.getpid(), signal.SIGINT)

        class Loud(ss.Refused):
            def __str__(self):                      # read by the start step after the original is back
                stop()
                return super().__str__()

        def before(real):
            return lambda *a, **kw: (stop(), real(*a, **kw))[1]

        def after(real):
            def call(*a, **kw):
                try:
                    return real(*a, **kw)
                except ss.Refused as exc:
                    raise Loud(*exc.args) from None
            return call

        for place, wrap, mode in (("clean_native_temps", before, "gc"),     # the compactor is done, nothing checked yet
                                  ("_give_up", before, "noload"),           # the check has said no
                                  ("_give_up", after, "noload")):
            with self.subTest((place, wrap.__name__)):
                p = self.write(base._session(self.cwd) + [goals._arm(), goals._goal(False)])
                was = Path(p).read_bytes()
                with mock.patch.object(ss, place, wrap(getattr(ss, place))):
                    out, _said = self.start(mode=mode)
                self.assertEqual((out, Path(p).read_bytes()), ("", was))
                self.assertEqual([n for n in os.listdir(self.proj) if ".shrink-" in n], [])
                Path(self.home, ".claude", "airuleset-session-shrink.json").unlink()     # else it is not tried again

    def test_a_stop_while_the_load_check_starts_ends_the_check_too(self):
        """Its process lived on, so the unchecked rewrite was not undone (review)."""
        with open(self.bin, "w") as fh:
            fh.write(base.FAKE.replace('    if mode == "noload":\n', '    import time\n    time.sleep(20)\n    if mode == "noload":\n', 1))
        p = self.write(base._session(self.cwd) + [goals._arm(), goals._goal(False)])
        was, real, checks = Path(p).read_bytes(), subprocess.Popen, []

        def popen(argv, *a, **kw):
            run = real(argv, *a, **kw)
            if "--fork-session" in argv:
                checks.append(run)
                self.addCleanup(run.kill)
                os.kill(os.getpid(), signal.SIGINT)
            return run

        with mock.patch.object(subprocess, "Popen", popen):
            out, _said = self.start()
        self.assertEqual((out, Path(p).read_bytes()), ("", was))
        self.assertEqual([run.poll() for run in checks], [-signal.SIGKILL])

    def test_without_a_kept_goal_the_file_is_not_searched_for_one(self):
        """That reads the whole file, 22 s for 2.8 GB, and nothing on the screen says so (review)."""
        p = self.write(base._session(self.cwd))
        Path(p + ".shrink-goal").write_text("")
        with mock.patch("watchdog.goal_scan.seed_goal_marker", side_effect=AssertionError("searched")):
            self.assertEqual(self.start(floor=100 * ss.MIB)[0], "--resume\n%s\n" % base.SID)

    def test_only_the_newest_conversation_is_touched(self):
        old = self.write(base._session(self.cwd), name=base.OTHER)
        os.utime(old, ns=(base.OLD_NS - 10 ** 12, base.OLD_NS - 10 ** 12))
        self.write(base._session(self.cwd))
        self.start()
        self.assertEqual(self.backups(base.OTHER), [])
        self.assertTrue(self.backups())

    def test_a_programs_conversation_is_passed_over_as_by_continue(self):
        row = StillFoundByContinue.ROW.strip() % (0, "cli")
        self.write([row] + base._session(self.cwd) + [row])
        newer = self.write([StillFoundByContinue.ROW.strip() % (0, "sdk-cli")], name=base.OTHER)
        os.utime(newer)
        self.assertIn(base.SID, self.start()[0])

    def test_a_programs_long_first_prompt_does_not_make_it_a_window(self):
        """`claude -p` with a prompt over 64 KB: only its tail says `sdk-cli` (review)."""
        p = self.write(base._session(self.cwd))
        other = os.path.join(self.proj, base.OTHER + ".jsonl")
        Path(other).write_text('{"type":"queue-operation","x":"%s"}\n' % ("x" * 70000) + StillFoundByContinue.ROW % (1, "sdk-cli"))
        os.utime(other, ns=(base.OLD_NS + 10 ** 12, base.OLD_NS + 10 ** 12))
        self.assertEqual(ss._newest_window(self.proj), p)

    def test_it_says_why_it_leaves_a_big_file_alone(self):
        self.write(base._session("/somewhere/else"))
        goal, said = self.start()
        self.assertEqual(goal, "")
        self.assertIn("nedá zmenšiť", said)
        self.assertIn("no recorded cwd", said)

    def test_a_conversation_that_went_on_in_a_worktree(self):
        """30.12.2026: codex-bridge had worked in a worktree for its last 8 MB, and 652 MB stayed 652 MB."""
        away = json.loads(base._rec(1, "u0", os.path.join(self.cwd, ".claude", "worktrees", "issue-1")))
        away["message"] = {"role": "user", "content": "x" * 100000}
        rows = [json.dumps(dict(away, uuid="w%d" % i), separators=(",", ":")) for i in range(45)]
        p = self.write(base._session(self.cwd) + rows)
        self.assertEqual(ss.recorded_cwd(p), (self.cwd, None))
        args, said = self.start()
        self.assertIn(base.SID, args)
        self.assertNotIn("nedá zmenšiť", said)

    def test_a_torn_name_is_passed_over(self):
        for torn in (rb'{"type":"user","cwd":"/x/\u12"}', b'{"type":"user","cwd":"/x/\xc3"}'):
            p = self.write(base._session(self.cwd))
            with open(p, "ab") as fh:
                fh.write(torn + b"\n")
            self.assertEqual(ss.recorded_cwd(p), (self.cwd, None))

    def test_a_goal_that_cannot_be_read_is_noted_so_the_watchdog_lets_the_window_be(self):
        p = self.write(base._session(self.cwd))
        with mock.patch.object(ss, "goal_active", lambda _p: ""):
            self.assertEqual(self.start()[0], "")
        notes = json.loads(Path(self.home, ".claude", "airuleset-session-shrink.json").read_text())
        self.assertEqual(notes, {base.SID: os.path.getsize(p)})

    def test_a_file_that_never_names_its_folder_is_read_once(self):
        p = self.write(base._session("/somewhere/else"))
        real, reads = ss._cwds, []
        with mock.patch.object(ss, "_cwds", lambda path: reads.append(path) or real(path)):
            with self.assertRaisesRegex(ss.Refused, "no recorded cwd"):
                ss.fit(p)
        self.assertEqual(len(reads), 1)

    def test_a_row_across_the_border_of_two_blocks_is_read(self):
        p = self.write([base._rec(0, None, "/other"), base._rec(1, "u0", self.cwd), base._rec(2, "u1", "/other"), base._rec(3, "u2", "/other")])
        for block in range(40, 140):
            with mock.patch.object(ss, "PACK_BYTES", block):
                self.assertEqual(list(ss._cwds(p)), ["/other", self.cwd, "/other"], block)

    def test_a_folder_without_a_conversation(self):
        self.assertEqual(self.start(), ("", ""))


class Launcher(unittest.TestCase):
    """The real launcher against a fake claude and a fake shrink tool."""

    def run_it(self, *args, size=101, tool='printf "%s\\n" --resume abc -- "/goal finish it"', name="s.jsonl", beside="x"):
        import tempfile
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        home, cwd = os.path.join(d.name, "home"), os.path.join(d.name, "work")
        proj = os.path.join(home, ".claude", "projects", cwd.replace("/", "-").replace(".", "-").replace("_", "-"))
        for x in (cwd, proj, os.path.join(home, ".local/bin"), os.path.join(home, "devel/airuleset")):
            os.makedirs(x)
        with open(os.path.join(proj, name), "wb") as f:
            f.truncate(size * ss.MIB)
        Path(proj, beside).write_text("x")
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

    def test_the_tool_runs_without_a_project_with_its_own_model(self):
        with mock.patch("model_lineup.PROJECT_MAIN_MODELS", {}):
            self.assertTrue(self.run_it("default")[1])

    def test_a_small_file_with_a_goal_to_give_back_starts_it(self):
        self.assertTrue(self.run_it("default", size=1, name="s.jsonl", beside="s.jsonl.shrink-goal")[1])

    def test_a_small_file_never_starts_the_tool(self):
        self.assertFalse(self.run_it("default", size=99)[1])

    def test_the_plain_and_the_new_mode_and_own_arguments_are_left_alone(self):
        for args in (("plain",), ("new",), ("default", "--resume", "abc")):
            with self.subTest(args):
                argv, called = self.run_it(*args)
                self.assertEqual((called, "--" in argv), (False, False))


class CtrlC(base._Box):
    """A person at the window may give up the wait: the file is as before and Claude opens it."""

    def test_it_stops_the_shrink_and_starts_claude(self):
        self.stopped(SLOW.replace("time.sleep(1.2)", "time.sleep(60)"), "",
                     lambda: any(".compact.tmp." in n for n in os.listdir(self.proj)))

    def test_also_when_the_smaller_file_is_in_place_already(self):
        """Then the goal is out of the file and `claude -c` would not find it (review)."""
        self.stopped("", "import time\ntime.sleep(60)\n",
                     lambda: os.path.getsize(os.path.join(self.proj, base.SID + ".jsonl")) < 9000)

    def test_a_closed_terminal_is_undone_too(self):
        self.stopped("", "import time\ntime.sleep(60)\n",
                     lambda: os.path.getsize(os.path.join(self.proj, base.SID + ".jsonl")) < 9000, signal.SIGHUP)

    def test_while_the_original_is_put_back_it_changes_nothing(self):
        """The check has rejected the rewrite; a stop then would leave just that one (review)."""
        self.slow_restore = True
        self.stopped("", "", lambda: any(".restore-" in n for n in os.listdir(self.proj)), mode="noload")

    def test_a_window_that_waits_for_the_same_conversation_does_not_open_it(self):
        p = self.write(base._session(self.cwd))
        Path(p + ".shrink-goal").write_text("")
        out, err, rc = self.interrupted_while_waiting(p, self.proj)
        self.assertEqual((out, rc), ("", 1))
        self.assertIn("Otvorte ho znova", err)

    def test_a_window_that_waits_for_another_conversation_opens_its_own(self):
        p = self.write(base._session(self.cwd))
        Path(p + ".shrink-goal").write_text("x")            # stays from its last shrink until the next start
        out, _err, rc = self.interrupted_while_waiting(p, "/some/other/project")
        self.assertEqual(("-c" in out.splitlines(), rc), (True, 0))

    def interrupted_while_waiting(self, p, holder):
        with ss.alone(self.home, holder):
            run = self.launch(p, "gc")
            self.assertIn("čakám", run.stderr.readline())
            os.killpg(run.pid, signal.SIGINT)
            return (*run.communicate(timeout=30), run.returncode)

    slow_restore = False

    def launch(self, p, mode):
        bin_dir = os.path.join(self.home, ".local/bin")
        os.makedirs(bin_dir, exist_ok=True)
        Path(bin_dir, "claude").write_text("#!/bin/bash\nif [[ $* == *stream-json* || $* == *fork-session* ]]; then exec %s \"$@\"; fi\n"
                                           "printf '%%s\\n' \"$@\"\n" % self.bin)
        os.chmod(os.path.join(bin_dir, "claude"), 0o755)
        tool = os.path.join(self.home, "devel/airuleset")
        os.makedirs(tool, exist_ok=True)
        slow = "import os, time\nreal = os.fsync\nss.os.fsync = lambda fd: (time.sleep(2), real(fd))\n" if self.slow_restore else ""
        Path(tool, "cli_session_shrink.py").write_text(
            "import sys\nsys.path.insert(0, %r)\nimport cli_session_shrink as ss\nss.START_MIN_BYTES = 0\n%ssys.exit(ss.main(sys.argv[1:]))\n"
            % (str(Path(ss.__file__).parent), slow))
        script = os.path.join(self.root, "launch.sh")
        Path(script).write_text(scripts.render_claude_launch_script().replace("-size +100M", "-size +0"))
        run = subprocess.Popen(["bash", script, "default"], cwd=self.cwd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                               text=True, start_new_session=True,
                               env={"HOME": self.home, "PATH": bin_dir + ":" + os.environ["PATH"], "FAKE_LOG": self.log,
                                    "FAKE_MODE": mode, "FAKE_TRANSCRIPT": p})
        self.addCleanup(run.kill)
        return run

    def stopped(self, slow, after, ready, sig=signal.SIGINT, mode="slow"):
        with open(self.bin, "w") as fh:
            fh.write(base.FAKE.replace('if mode == "fail":\n', slow + 'if mode == "fail":\n', 1) + after)
        p = self.write(base._session(self.cwd) + [goals._arm(), goals._goal(False)])
        before = Path(p).read_bytes()
        run = self.launch(p, mode)
        for _ in range(200):
            if ready():
                break
            time.sleep(0.1)
        else:
            self.fail("it never came that far")
        os.killpg(run.pid, sig)                          # what the terminal does
        out, err = run.communicate(timeout=30)
        if sig == signal.SIGINT:
            self.assertIn("-c", out.splitlines())
            self.assertNotIn("--", out.splitlines())
        self.assertEqual(Path(p).read_bytes(), before)
        self.assertEqual([n for n in os.listdir(self.proj) if n != os.path.basename(p)], [])
        self.assertIn("bez zmeny", err)
        self.assertNotIn("backup", err)


if __name__ == "__main__":
    unittest.main()
