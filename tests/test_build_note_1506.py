"""#1506: on a nearly full disk the session that compiles learns which build folders its account
holds. 23.12.2026: six projects, asked by hand, gave back 120 GB in three minutes."""
import json
import os
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from gates import buildnote
from watchdog import disk_guard_target_cap as tc

REPO = Path(__file__).resolve().parents[1]
HOOK = REPO / "hooks" / "nudge-old-builds.sh"
GIB = 1 << 30
NOW = time.time()


class _Home(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = tmp.name
        self.targets, self.cwd = {}, None
        disk = mock.patch.object(buildnote, "disk", return_value=(93, 64))
        self.disk = disk.start()
        self.addCleanup(disk.stop)

    def build(self, name, gb, hours=1, origin="git@github.com:me/app.git"):
        d = Path(self.home, name, "target")
        (d / "debug" / "deps").mkdir(parents=True)
        for p in (d / "debug" / "deps", d / "debug", d):
            os.utime(p, (NOW - hours * 3600,) * 2)
        if origin:
            (d.parent / ".git").mkdir()
            (d.parent / ".git" / "config").write_text('[remote "origin"]\n\turl = %s\n' % origin)
        self.targets[str(d)] = {"measured": NOW, "bytes": gb * GIB}
        return d

    def note(self, now=NOW):
        folder = Path(self.home, ".claude", "disk-guard")
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "target-cap.json").write_text(json.dumps({"targets": self.targets, "list": list(self.targets)}))
        return buildnote.note(self.home, now, self.cwd or str(Path(self.home, "devel/app")))


class WhatItSays(_Home):
    def test_a_build_that_goes_on_is_not_called_old(self):
        """Cargo writes into deps/, and the folders above keep their time."""
        d = self.build("devel/app", 60, hours=300)
        os.utime(d / "debug" / "deps", (NOW - 60,) * 2)
        self.assertIn("last build 0 h ago", self.note())

    def test_the_time_the_disk_guard_saw_counts_too(self):
        """target/<triple>/debug/deps and build/<package>/<hash> lie deeper than this looks."""
        d = self.build("devel/app", 60, hours=300)
        self.targets[str(d)]["built"] = NOW - 2 * 3600
        self.assertIn("last build 2 h ago", self.note())

    def test_a_clone_of_the_folder_beside_it_is_the_same_project(self):
        self.build("devel/app", 20)
        self.build("scratch/copy", 21, origin=self.home + "/devel/app")
        self.assertIn("scratch/copy/target", self.note())

    def test_only_the_folders_of_this_project(self):
        """newlevel on dev1 has six projects in one account."""
        self.build("devel/app", 20)
        self.build("devel/app-second-clone", 21, origin="https://github.com/me/app")
        self.build("devel/other", 90, origin="git@github.com:me/other.git")
        wt = self.build("devel/app-wt", 22, origin=None).parent
        (Path(self.home, "devel/app/.git/worktrees/x")).mkdir(parents=True)
        (wt / ".git").write_text("gitdir: %s/devel/app/.git/worktrees/x\n" % self.home)
        self.build("scratch", 9, origin=None)
        text = self.note()
        for there in ("app/target", "app-second-clone/target", "app-wt/target"):
            self.assertIn(there, text)
        self.assertNotIn("~/devel/other", text)
        self.assertIn("9 GB ~/scratch/target (last build 1 h ago, in no repository)", text)
        self.assertIn("63 GB", text)                            # the one of nobody does not count as this project's

    def test_one_unreadable_folder_hides_nothing(self):
        self.build("devel/app", 20)
        real = os.scandir
        self.build("devel/app-wt", 21)
        with mock.patch.object(buildnote.os, "scandir", side_effect=lambda p: (_ for _ in ()).throw(
                PermissionError(p)) if "app-wt" in str(p) else real(p)):
            self.assertIn("20 GB", self.note())
    def test_it_names_the_folders_the_largest_first_with_size_and_age(self):
        self.build("devel/app", 5), self.build("devel/app-wt-9", 41, hours=30)
        text = self.note()
        self.assertIn("93 % full, 64 GB free", text)
        self.assertIn("46 GB", text)
        self.assertLess(text.index("41 GB ~/devel/app-wt-9/target (last build 30 h ago)"),
                        text.index("5 GB ~/devel/app/target (last build 1 h ago)"))

    def test_among_the_work_products_only_the_build_folder_itself_is_meant(self):
        """That folder is the owner's data (#1380), and the note must not send anybody to clean it."""
        self.build("devel/app", 5), self.build(".claude/work-products/event/wt", 39)
        text = self.note()
        self.assertIn("- 39 GB ~/.claude/work-products/event/wt/target (last build 1 h ago; it lies among the work "
                      "products: only this build folder may go, nothing beside it)", text)
        self.assertEqual(text.count("nothing beside it"), 1)

    def test_the_same_when_the_work_products_are_a_link(self):
        self.build("devel/app", 5), self.build("wp/event", 39)
        Path(self.home, ".claude").mkdir()
        Path(self.home, ".claude", "work-products").symlink_to(Path(self.home, "wp"))
        self.assertIn("nothing beside it", self.note())

    def test_a_long_list_is_cut(self):
        self.build("devel/app", 2)
        for i in range(19):
            self.build("w%d" % i, 2)
        text = self.note()
        self.assertEqual(text.count("/target"), buildnote.ROWS)
        self.assertIn("and %d smaller ones" % (20 - buildnote.ROWS), text)


class WhenItIsSilent(_Home):
    def test_with_room_on_the_disk(self):
        self.build("devel/app", 60)
        self.disk.return_value = (85, 130)
        self.assertIsNone(self.note())

    def test_when_the_account_holds_little(self):
        self.build("devel/app", 9)
        self.assertIsNone(self.note())

    def test_for_three_hours_after_a_note(self):
        self.build("devel/app", 60)
        self.assertTrue(self.note())
        self.assertIsNone(self.note(NOW + buildnote.AGAIN_S - 60))
        self.assertTrue(self.note(NOW + buildnote.AGAIN_S + 60))

    def test_a_folder_that_is_gone_does_not_count(self):
        self.build("devel/app", 60).rename(Path(self.home, "away"))
        self.assertIsNone(self.note())

    def test_without_a_measurement_or_with_a_broken_one(self):
        self.assertIsNone(buildnote.note(self.home, NOW, self.home))
        for broken in ("{", "[]", '{"targets": []}', '{"targets": {"/x": 3}}', '{"targets": {"/tmp": {"bytes": "x"}}}'):
            self.note()
            Path(self.home, ".claude/disk-guard/target-cap.json").write_text(broken)
            self.assertIsNone(buildnote.note(self.home, NOW, self.home), broken)


class TheDiskGuardMeasures(unittest.TestCase):
    def test_the_size_stays_in_the_state_file(self):
        with tempfile.TemporaryDirectory() as home:
            t = Path(home, "devel", "app", "target")
            (t / "debug" / "deps").mkdir(parents=True)
            (t / "CACHEDIR.TAG").write_text("Signature: 8a477f597d28d172789f06886806bc55\n")
            (t / ".rustc_info.json").write_text("{}")
            (t / "debug" / "deps" / "x").write_bytes(b"x" * 5000)
            tc.enforce(home, NOW, cap=GIB)
            self.assertEqual(tc.load_state(home)["targets"][str(t)]["bytes"], tc.target_size(str(t)))
            self.assertAlmostEqual(tc.load_state(home)["targets"][str(t)]["built"], time.time(), delta=60)
            with mock.patch.object(tc, "enforce_target", side_effect=OSError("unreadable")):
                tc.enforce(home, NOW + 7200, cap=GIB)
            self.assertGreaterEqual(tc.load_state(home)["targets"][str(t)]["bytes"], 5000)   # the last known size

    def test_both_mean_the_same_full_disk(self):
        self.assertEqual(buildnote.FULL_PCT, tc.FULL_PCT)


class TheHook(unittest.TestCase):
    def run_hook(self, command, home, event="PostToolUse"):
        """The real script and program; only the disk's level comes from the test."""
        payload = json.dumps({"hook_event_name": event, "tool_name": "Bash", "tool_input": {"command": command},
                              "cwd": home + "/app",
                              "tool_response": {"stdout": "cargo"}})
        return subprocess.run(["bash", str(HOOK)], input=payload, capture_output=True, text=True, timeout=30,
                              env=dict(os.environ, HOME=home, AIRULESET_TEST_DISK="93 64"))

    def test_after_a_cargo_command_claude_gets_the_note_once(self):
        with tempfile.TemporaryDirectory() as home:
            t = Path(home, "app", "target")
            t.mkdir(parents=True)
            (t.parent / ".git").mkdir()
            (t.parent / ".git" / "config").write_text('[remote "origin"]\n\turl = git@github.com:me/app.git\n')
            state = Path(home, ".claude/disk-guard/target-cap.json")
            state.parent.mkdir(parents=True)
            state.write_text(json.dumps({"targets": {str(t): {"bytes": 60 * GIB}}}))
            r = self.run_hook("git status", home)
            self.assertEqual((r.returncode, r.stdout), (0, ""), r.stderr)       # the word stood only in its output
            r = self.run_hook("cd app && cargo test --workspace", home, "PostToolUseFailure")
            self.assertEqual(r.returncode, 0, r.stderr)
            out = json.loads(r.stdout)["hookSpecificOutput"]
            self.assertEqual(out["hookEventName"], "PostToolUseFailure")
            self.assertIn("60 GB ~/app/target", out["additionalContext"])
            self.assertEqual(self.run_hook("cargo build", home).stdout, "")

    def test_it_runs_after_every_bash_command_also_a_failed_one(self):
        doc = json.loads((REPO / "settings" / "hooks.json").read_text())
        for event in ("PostToolUse", "PostToolUseFailure"):
            found = [h for g in doc.get("hooks", doc)[event] if g.get("matcher") == "Bash" for h in g["hooks"]
                     if "nudge-old-builds.sh" in h["command"]]
            self.assertEqual(len(found), 1, event)


if __name__ == "__main__":
    unittest.main()
