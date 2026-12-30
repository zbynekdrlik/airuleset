"""#1634: `agy` and `claude` typed by the owner go on with what was done last in the folder, by whichever of the two."""
import contextlib
import io
import json
import os
import subprocess
import sys
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "agy"))
sys.path.insert(0, str(ROOT / "tests"))

import cli_claude_scripts  # noqa: E402
import cli_switch  # noqa: E402
import loop  # noqa: E402
from test_agy_switch_1631 import Tmp, row  # noqa: E402

GOAL = "<local-command-stdout>Goal set: %s</local-command-stdout>"


class Folder(Tmp):
    def setUp(self):
        super().setUp()
        self.work, self.state = self.dir / "devel/my_app.x", self.dir / cli_switch.STATE
        self.projects = self.dir / ".claude/projects" / cli_claude_scripts.encode_project_dir(self.work)
        for d in (self.work, self.state, self.projects):
            d.mkdir(parents=True)
        self.now = time.time()
        self.enterContext(mock.patch.dict(os.environ, {"HOME": str(self.dir), "TMUX_PANE": "%7"}))

    def claude(self, *said, ago=0, name="s1"):
        """Rows of Claude Code's conversation here, the last one `ago` seconds old."""
        at = datetime.fromtimestamp(self.now - ago, timezone.utc).isoformat().replace("+00:00", "Z")
        with open(self.projects / (name + ".jsonl"), "a") as f:
            f.writelines(json.dumps({**r, "timestamp": at}, separators=(",", ":")) + "\n" for r in said)       # as Claude Code writes them

    def agy(self, ago=0, **more):
        transcript = self.dir / "agy.jsonl"
        transcript.write_text(json.dumps({"source": "MODEL", "type": "PLANNER_RESPONSE", "content": "nasadené 1.6.4", "created_at": "2026-12-30T09:00:00Z"}) + "\n")
        cli_switch.last_file(self.dir, self.work).write_text(json.dumps(
            {"conversation": "c1", "transcript": str(transcript), "loop": "loop-c1.jsonl", "cwd": str(self.work), "at": self.now - ago, **more}))

    def running(self, *names):
        """What `ps` says when these programs stand in this folder in a window."""
        self.enterContext(mock.patch.object(cli_switch.os, "readlink", return_value=str(self.work)))
        return "".join("%d pts/3 %s\n" % (os.getpid(), n) for n in names)

    def asked(self, target, runs=""):
        def ask(argv, **k):
            return runs if argv[0] == "ps" else cli_switch.run(argv, **k)
        return cli_switch.by_hand(target, self.dir, str(self.work), ask)

    def handed(self):
        return (self.dir / cli_switch.FOLDER / "handover-7.md").read_text()


class ByHand(Folder):
    def test_nothing_was_done_here(self):
        self.assertEqual((self.asked("agy"), self.asked("claude")), ((["--continue"], ""), ([], "")))

    def test_agy_takes_over_what_claude_code_did_later(self):
        self.agy(ago=600)
        self.claude(row("user", "oprav pesničky"), row("assistant", "robím na tom"), ago=60)
        (flag, text), note = self.asked("agy")
        self.assertEqual((flag, note), ("-i", ""))
        self.assertTrue(text.startswith("You take over this window from Claude Code"), text)
        self.assertIn("handover-7.md", text)
        self.assertIn("**owner:** oprav pesničky", self.handed())

    def test_the_loop_goes_along(self):
        self.claude(row("user", GOAL % "STOP CONDITIONS — x"), row("assistant", "idem"))
        self.assertTrue(self.asked("agy")[0][1].startswith("/autopilot You take over"))

    def test_agy_goes_on_with_its_own_later_conversation(self):
        self.claude(row("assistant", "dávno hotové"), ago=600)
        self.agy(ago=60, model="Gemini 3.8 Flash (Low)")
        model = ["--model", "Gemini 3.8 Flash (Low)"]              # else it comes back with the dearest
        mine = ["--conversation", "c1"]                            # `--continue` would take one opened later without a word
        self.assertEqual(self.asked("agy"), ([*model, *mine], ""))
        (self.state / "loop-c1.jsonl").write_text("{}")
        self.assertEqual(self.asked("agy"), ([*model, *mine, "-i", loop.REOPENED], ""))
        self.assertIn("background is gone", loop.REOPENED)
        self.agy(ago=60, end="USER_CANCELED")                      # the owner pressed Escape
        self.assertEqual(self.asked("agy"), (mine, ""))
        self.agy(ago=60)
        (self.state / "loop-c1.jsonl").write_text('{"rests": true}')
        self.assertEqual(self.asked("agy"), (mine, ""))

    def test_a_second_agy_is_a_new_conversation(self):
        self.agy(ago=60)
        (self.state / "loop-c1.jsonl").write_text("{}")
        args, note = self.asked("agy", runs=self.running("agy"))
        self.assertEqual(args, [])
        self.assertIn("nový rozhovor", note)
        self.claude(row("user", "oprav to"))
        self.assertEqual(self.asked("agy", runs=self.running("agy"))[0], [])

    def test_a_program_that_asked_claude_code_is_no_window(self):
        self.agy(ago=60)
        self.claude({**row("user", "preložiť"), "entrypoint": "sdk-cli"}, {**row("assistant", "hotovo"), "entrypoint": "sdk-cli"}, name="p")
        self.assertEqual(self.asked("agy"), (["--conversation", "c1"], ""))
        self.assertEqual(self.asked("claude")[0][0], "--")

    def test_a_newer_window_without_a_word_does_not_hide_the_work(self):
        self.agy(ago=600)
        self.claude(row("user", "oprav pesničky"), ago=60, name="work")
        self.claude(row("user", "<command-name>/exit</command-name>"), name="empty")
        os.utime(self.projects / "work.jsonl", (self.now - 50, self.now - 50))
        self.assertEqual(self.asked("agy")[0][0], "-i")
        self.assertIn("oprav pesničky", self.handed())

    def test_the_watchdog_opens_claude_code_again_without_new_work(self):
        self.agy(ago=60)
        state = self.dir / ".claude/api-watchdog-state.json"
        for todo, handed in (({"s1": {"cwd": str(self.work), "typed": True}}, False), ({"s1": {"cwd": str(self.work)}}, True),
                             ({"s1": {"cwd": "/other", "typed": True}}, True)):
            state.write_text(json.dumps({"start_again": {"todo": todo}}))
            self.assertEqual(bool(self.asked("claude")[0]), handed, todo)

    def test_claude_code_opened_and_closed_without_a_word_did_nothing(self):
        self.agy(ago=60)
        self.claude(row("assistant", "dávno"), ago=600)
        synthetic = row("assistant", "No response requested.")
        synthetic["message"]["model"] = "<synthetic>"
        self.claude({"type": "attachment", "attachment": {"type": "hook_success"}}, row("user", "<command-name>/exit</command-name>"), synthetic)
        self.assertEqual(self.asked("agy"), (["--conversation", "c1"], ""))

    def test_claude_code_gets_what_agy_did_later(self):
        self.claude(row("assistant", "dávno"), ago=600)
        self.agy(ago=60)
        (dashes, text), note = self.asked("claude")
        self.assertEqual((dashes, note), ("--", ""))
        self.assertTrue(text.startswith("You take over this window from agy"), text)
        self.assertNotIn("\n", text)
        self.assertIn("nasadené 1.6.4", self.handed())
        self.claude(row("assistant", "prevzaté"))
        self.assertEqual(self.asked("claude"), ([], ""))

    def test_the_newest_conversation_of_claude_code_counts(self):
        self.claude(row("user", "stará vec"), ago=900, name="old")
        self.claude(row("user", "nová vec"), ago=30, name="new")
        os.utime(self.projects / "old.jsonl", (1, 1))
        self.asked("agy")
        self.assertIn("nová vec", self.handed())

    def test_two_at_once_get_nothing_and_the_owner_is_told(self):
        self.claude(row("user", "oprav to"))
        me = "%d pts/3 claude\n" % os.getpid()
        with mock.patch.object(cli_switch.os, "readlink", return_value=str(self.work)):
            args, note = self.asked("agy", runs=me)
            self.assertEqual(self.asked("agy", runs=me.replace("pts/3", "?"))[1], "")          # a service, no window
        self.assertEqual(args, ["--continue"])
        self.assertIn("Claude Code", note)
        self.assertIn("beží", note)
        with mock.patch.object(cli_switch.os, "readlink", return_value="/elsewhere"):
            self.assertEqual(self.asked("agy", runs=me)[1], "")

    def test_a_folder_behind_a_link_is_the_same_folder(self):
        self.agy()
        link = self.dir / "link"
        link.symlink_to(self.work)
        self.assertEqual(cli_switch.last_file(self.dir, link), cli_switch.last_file(self.dir, self.work))

    def test_the_command_gives_one_argument_a_line(self):
        self.claude(row("user", "oprav to"))
        p = subprocess.run([sys.executable, str(ROOT / "cli_switch.py"), "by-hand", "agy"], cwd=self.work, capture_output=True, text=True)
        self.assertEqual((p.returncode, p.stderr), (0, ""))
        flag, text = p.stdout.splitlines()
        self.assertEqual((flag, "Read %s/" % self.dir in text), ("-i", True))

    def test_the_note_stands_over_the_program_that_opens(self):
        with mock.patch.object(cli_switch, "by_hand", return_value=([], "beží")), mock.patch.object(cli_switch, "tell") as tell:
            cli_switch.main(["by-hand", "claude"])
            tell.assert_called_once_with("%7", "beží")
            del os.environ["TMUX_PANE"]
            with contextlib.redirect_stderr(io.StringIO()) as err:
                cli_switch.main(["by-hand", "claude"])
        self.assertEqual((tell.call_count, err.getvalue()), (1, "beží\n"))


class Typed(Folder):
    """The function of the shell and the launcher, with programs that only write down how they were called."""

    def setUp(self):
        super().setUp()
        bin_ = self.dir / ".local/bin"
        bin_.mkdir(parents=True)
        for name in ("agy", "claude"):
            (bin_ / name).write_text('#!/bin/bash\nprintf "%s\\n" "${0##*/}" "$@" "ssh=${SSH_CLIENT-}" > "$HOME/called"\n')
            (bin_ / name).chmod(0o755)
        (self.dir / "devel/airuleset").symlink_to(ROOT)
        os.environ["SSH_CLIENT"] = "x"
        os.environ["PATH"] = "%s:%s" % (bin_, os.environ["PATH"])

    def types(self, line):
        (self.dir / "called").unlink(missing_ok=True)
        p = subprocess.run(["bash", "-c", line], cwd=self.work, capture_output=True, text=True, timeout=60)
        self.assertEqual(p.returncode, 0, p.stderr)
        return (self.dir / "called").read_text().splitlines()

    def test_agy_without_anything_goes_on_and_does_not_ask(self):
        source = ". %s && " % (ROOT / "agy/start.sh")
        self.assertEqual(self.types(source + "agy"), ["agy", "--dangerously-skip-permissions", "--continue", "ssh="])
        self.claude(row("user", "oprav to"))
        called = self.types(source + "agy")
        self.assertEqual(called[:3], ["agy", "--dangerously-skip-permissions", "-i"])
        self.assertIn("You take over", called[3])

    def test_agy_with_words_of_the_owner_gets_only_the_approval(self):
        source = ". %s && " % (ROOT / "agy/start.sh")
        self.claude(row("user", "oprav to"))
        self.assertEqual(self.types(source + "agy --conversation=c9"), ["agy", "--dangerously-skip-permissions", "--conversation=c9", "ssh="])
        self.assertEqual(self.types(source + "agy conversations list"), ["agy", "conversations", "list", "ssh="])

    def test_an_open_shell_takes_a_later_version(self):
        mine = self.dir / "start.sh"
        text = (ROOT / "agy/start.sh").read_text()
        mine.write_text(text)
        later = self.dir / "later.sh"
        later.write_text(text.replace("--dangerously-skip-permissions", "--later-version"))
        self.assertIn("--later-version", self.types(". %s; cp %s %s; agy --x" % (mine, later, mine)))
        self.assertIn("--x", self.types(". %s; rm %s; agy --x" % (mine, mine)))              # in the middle of an update

    def launcher(self, *args):
        script = self.dir / "launch.sh"
        script.write_text(cli_claude_scripts.render_claude_launch_script())
        return self.types(" ".join(["bash", str(script), *args]))

    def test_the_launcher_of_claude_code_hands_over(self):
        self.claude(row("assistant", "dávno"), ago=600)
        self.assertNotIn("--", self.launcher("default"))
        self.agy(ago=60)
        called = self.launcher("default")
        self.assertEqual(called[called.index("-c") + 1], "--")
        self.assertIn("You take over this window from agy", called[called.index("--") + 1])
        for args in (("default", "-p", "x"), ("new",), ("plain",)):
            self.assertNotIn("--", self.launcher(*args), args)

    def test_a_shrunk_conversation_with_a_goal_gets_one_message(self):
        self.claude(row("assistant", "dávno"), ago=600)
        (self.projects / "s1.jsonl.shrink-goal").write_text("STOP CONDITIONS x")
        called = self.launcher("default")
        self.assertEqual(called[called.index("--") + 1:], ["/goal STOP CONDITIONS x", "ssh=x"])
        self.agy(ago=60)
        called = self.launcher("default")
        self.assertEqual((called[called.index("--resume") + 1], called.count("--")), ("s1", 1))
        self.assertIn("You take over this window from agy", called[called.index("--") + 1])
        self.assertTrue((self.projects / "s1.jsonl.shrink-goal").exists())            # the goal comes with the next start

    def test_a_shell_that_got_only_the_function_finds_the_rest(self):
        """Claude Code's snapshot of the shell leaves out every function that begins with one underscore."""
        names = subprocess.run(["bash", "-c", ". %s && declare -F" % (ROOT / "agy/start.sh")], capture_output=True, text=True).stdout.split()
        self.assertEqual([n for n in names if n.startswith("_")], [])

    def test_a_first_claude_code_after_agy_gets_it_too(self):
        self.agy()
        called = self.launcher("default")
        self.assertNotIn("-c", called)
        self.assertIn("You take over this window from agy", called[called.index("--") + 1])


if __name__ == "__main__":
    unittest.main()
