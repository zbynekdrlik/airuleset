"""#1651: a design in a house-stack project says what it takes from the stacks, and the owner sees it.

The owner, 1.1.2027: "zasa nevedel ze ma pouzivat stack projekty aby sa nerobilo vsetko 10krat nanovo"."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import cli_design_record as cdr  # noqa: E402
import test_block_commit_without_design as commit_tests  # noqa: E402
import test_post_record_design_comment as record_tests  # noqa: E402
from _hook_state_cleanup import hermetic_hook_env, new_hook_sid  # noqa: E402
from _stack_testlib import git_repo  # noqa: E402
from gates import stackparts as sp  # noqa: E402

PARTS = {"wstack-page", "av-ndi", "dlink"}
# wall-bridge#69, its design of 1.1.2027 as it was posted, shortened: it takes parts of the
# stacks, and nothing in it says so in one place
WALL_BRIDGE = """Triage: non-trivial

## Root cause

Not a bug: a missing function. wall-bridge only carries a picture that Arena has put together.

## Approaches

Approach 1 (chosen) — a program with scenes of its own, drawn by shared parts from vstack.
Approach 2 — the same with Direct3D 11 in wall-bridge. Rejected: letters and films would exist a second time.
Trade-off comparison: 1 needs the parts to be taken out of wall-songs first; 2 starts soonest and is written twice.

## Architektúra:

- Structure / topology: one service on songs-snv in the workspace that is here.
- Framework: axum + tokio and Leptos with wstack; wgpu through the shared parts of vstack.

Shared-benefit: wall-songs and wall-bridge use the same films, letters and card from vstack.
"""
LINE = ("Stack parts: taken: wstack-page, av-ndi; new in vstack: films, letters and layers, wall-songs has them today; "
        "at home: the scenes of this wall, no stack has them")
WITH_LINE = WALL_BRIDGE.replace("Shared-benefit: wall-songs and wall-bridge use the same films, letters and card from vstack.", LINE)
# the question as the owner got it in the chat
QUESTION = """**Otázka — projekt wall-bridge (posiela obraz na LED stenu v SNV):** Návrh náhrady Resolume Bridge je hotový.

• Áno, stavaj podľa toho (odporúčam) — platí to aj pre wgpu
• Najprv niečo zmeniť — napíš čo

❓ ASKED: Môžem náhradu Resolume Bridge postaviť podľa tohto návrhu?

⏳ WORKING: beží automatická kontrola návrhu v CI"""
OWNER_LINE = "Spoločné časti: stránka a ikona z wstack, NDI z vstack; filmy a písmo idú nové do vstack."


class TestTheLine(unittest.TestCase):
    def ok(self, text, **kw):
        return sp.classify(text, **dict(dict(house=True, trivial=False, parts=PARTS), **kw))

    def test_a_part_or_a_stack_has_to_be_named(self):
        for good in (LINE, "**Stack parts:** av-ndi", "Stack parts: none, astack has no such filter",
                     "Stack parts:\n- taken: dlink\n- at home: the lease table", "- Stack parts: the clock is dsync's"):
            self.assertEqual(self.ok(good), (True, "ok"), good)
        for bad in ("Stack parts:", "Stack parts: none, only this mixer has mic trims", "Stack parts: n/a",
                    "Stack parts: none\n\nThe rest speaks of vstack."):
            ok, why = self.ok(bad)
            self.assertFalse(ok, bad)
            self.assertIn("names no part and no stack", why)

    def test_the_old_line_is_not_enough_in_a_house_project(self):
        ok, why = self.ok("Shared-benefit: none; no other project has the drums of the hall.")
        self.assertFalse(ok)
        self.assertIn("rules/stack-parts.md", why)

    def test_a_trivial_fix_may_carry_either(self):
        self.assertTrue(self.ok("Shared-benefit: every PC that runs it", trivial=True)[0])
        self.assertTrue(self.ok(LINE, trivial=True)[0])
        self.assertFalse(self.ok("nothing", trivial=True)[0])

    def test_outside_the_house_stack_nothing_changes(self):
        self.assertTrue(self.ok("Shared-benefit: both clients", house=False)[0])
        self.assertFalse(self.ok(LINE, house=False)[0])

    def test_wall_bridges_design_of_that_night_is_refused_and_passes_with_the_line(self):
        ok, reasons = cdr.validate_body(WALL_BRIDGE, house=True)
        self.assertFalse(ok)
        self.assertEqual(len(reasons), 1, reasons)
        self.assertIn("`Stack parts:` line missing", reasons[0])
        self.assertEqual(cdr.validate_body(WITH_LINE, house=True), (True, []))
        self.assertEqual(cdr.validate_body(WALL_BRIDGE), (True, []))


class TestWhoseDesignItIs(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.tmp = Path(td.name)

    def test_the_repository_named_wins_over_the_folder(self):
        odoo = git_repo(self.tmp / "o", "https://github.com/zbynekdrlik/odoo-erp.git")
        self.assertTrue(sp.house_project(str(odoo), "zbynekdrlik/wall-bridge"))
        self.assertFalse(sp.house_project(str(odoo)))
        self.assertFalse(sp.house_project(str(odoo), "somebody/else"))

    def test_by_the_checkout(self):
        for name, house in (("wall-bridge", True), ("airuleset", False), ("nobody-registered-this", False)):
            repo = git_repo(self.tmp / name, "https://github.com/zbynekdrlik/%s.git" % name)
            self.assertIs(sp.house_project(str(repo)), house, name)

    def test_an_unreadable_registry_asks_for_the_old_line(self):
        self.assertFalse(sp.house_project(str(self.tmp), registry=str(self.tmp / "none.json")))
        self.assertFalse(sp.house_project(str(self.tmp), "zbynekdrlik/wall-bridge", registry=str(self.tmp / "none.json")))


class TestADesignPostedByHand(record_tests._Base):
    """`gh issue comment` without `design-record`: read back from GitHub and judged the same."""

    def post(self, body):
        return self.run_hook("gh issue comment 69 -R zbynekdrlik/wall-bridge --body-file d.md",
                             record_tests._comments_json([{"viewerDidAuthor": True, "createdAt": record_tests._iso(),
                                                           "body": body, "url": "https://x/69#1"}]))

    def test_it_is_recorded_only_with_the_line(self):
        os.environ["HOME"] = str(self.home)
        self.post(WALL_BRIDGE)
        self.assertIsNone(record_tests.dg.read_marker("wall-bridge", 69, "design"))
        self.assertIn(sp.LINE, record_tests.dg.read_reject_reason("wall-bridge", 69, kind="design"))
        self.post(WITH_LINE)
        self.assertIsNotNone(record_tests.dg.read_marker("wall-bridge", 69, "design"))


class TestTheCommitAfterARefusal(commit_tests._Base):
    def test_the_live_read_does_not_let_the_refused_design_through(self):
        self.set_design(41)
        self.assertEqual(self.run_hook(commit_tests.COMMIT_41).returncode, 0)
        shutil.rmtree(self.home / ".claude", True)
        os.environ["HOME"] = str(self.home)
        commit_tests.dg.write_reject_reason("airuleset", 41, sp.MISSING, kind="design")
        r = self.run_hook(commit_tests.COMMIT_41)
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn("Stack parts:", r.stderr)


class TestTheOwnerSeesIt(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.tmp = Path(td.name)
        self.env = hermetic_hook_env(self)
        self.wall = git_repo(self.tmp / "w", "https://github.com/zbynekdrlik/wall-bridge.git")
        self.sid = new_hook_sid(self, "test-1651-owner", ["*test-1651-owner-*"])

    def blocked(self, message, cwd=None, present=True):
        if present:
            Path("/tmp/claude-user-active-%s" % self.sid).write_text("x")
        r = subprocess.run(["bash", str(ROOT / "hooks/stop-check-question-quality.sh")], capture_output=True, text=True,
                           env=self.env, timeout=30, input=json.dumps(
                               {"last_assistant_message": message, "session_id": self.sid, "cwd": str(cwd or self.wall)}))
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)["reason"] if r.stdout.strip() else ""

    def test_the_design_of_that_night_goes_back_with_the_line_asked_for(self):
        self.assertIn("Spoločné časti:", self.blocked(QUESTION))

    def test_with_the_line_it_passes_also_for_an_owner_who_is_away(self):
        full = QUESTION.replace("je hotový.\n", "je hotový.\n\n" + OWNER_LINE + "\n")
        self.assertEqual(self.blocked(full), "")
        os.unlink("/tmp/claude-user-active-%s" % self.sid)
        self.assertEqual(self.blocked(full, present=False), "")

    def test_the_line_is_not_counted_into_the_introduction(self):
        long_line = OWNER_LINE + " " + "slovo " * 160
        self.assertEqual(self.blocked(QUESTION.replace("je hotový.\n", "je hotový.\n\n" + long_line + "\n"), present=False), "")

    def test_other_questions_and_other_projects_pass(self):
        other = git_repo(self.tmp / "o", "https://github.com/zbynekdrlik/odoo-erp.git")
        self.assertEqual(self.blocked(QUESTION, cwd=other), "")
        self.assertEqual(self.blocked(QUESTION.replace("postaviť podľa tohto návrhu", "vypnúť dnes večer")), "")

    def test_it_never_holds_a_session_for_good(self):
        answers = [bool(self.blocked(QUESTION)) for _ in range(4)]
        self.assertEqual(answers, [True, True, True, False])


class TestTheListComesByItself(unittest.TestCase):
    MARK = "Stack parts: what is written already"

    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.tmp = Path(td.name)
        self.env = hermetic_hook_env(self, TMPDIR=str(self.tmp))
        self.wall = git_repo(self.tmp / "w", "https://github.com/zbynekdrlik/wall-bridge.git")

    def hook(self, **payload):
        payload = dict({"session_id": "s1", "cwd": str(self.wall)}, **payload)
        r = subprocess.run(["bash", str(ROOT / "hooks/inject-situational-rule.sh")], input=json.dumps(payload),
                           capture_output=True, text=True, env=self.env, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)["hookSpecificOutput"]["additionalContext"] if r.stdout.strip() else ""

    def bash(self, command, **kw):
        return self.MARK in self.hook(tool_name="Bash", tool_input={"command": command}, **kw)

    def test_when_a_ticket_is_opened_and_once(self):
        self.assertTrue(self.bash("gh issue view 69"))
        self.assertFalse(self.bash("gh issue view 70"))

    def test_the_other_moments(self):
        for i, cmd in enumerate(("gh -R zbynekdrlik/wall-bridge issue view 69 --comments", "cargo new crates/wb-draw",
                                 "python3 ~/devel/airuleset/airuleset.py design-record --issue 69 --body-file d.md")):
            self.assertTrue(self.bash(cmd, session_id="m%d" % i), cmd)
        doc = str(self.wall / "docs/superpowers/specs/2027-01-01-design.md")
        self.assertIn(self.MARK, self.hook(session_id="doc", tool_name="Write", tool_input={"file_path": doc, "content": "x"}))

    def test_not_for_other_work_nor_in_an_odoo_project(self):
        self.assertFalse(self.bash("gh run view 5"))
        self.assertFalse(self.bash("git commit -m 'see gh issue view 69'"))
        odoo = git_repo(self.tmp / "o", "https://github.com/zbynekdrlik/odoo-erp.git")
        self.assertFalse(self.bash("gh issue view 69", cwd=str(odoo)))

    def test_a_lane_gets_its_own(self):
        self.assertTrue(self.bash("gh issue view 69", agent_id="lane1"))
        self.assertTrue(self.bash("gh issue view 69"))

    def test_after_a_compaction_it_comes_again(self):
        """The text is gone from the context then, and the sessions live for weeks."""
        self.assertTrue(self.bash("gh issue view 69"))
        self.hook(hook_event_name="SessionStart", source="resume")
        self.assertFalse(self.bash("gh issue view 69"))
        self.hook(hook_event_name="SessionStart", source="compact", session_id="another")
        self.assertFalse(self.bash("gh issue view 69"))
        self.hook(hook_event_name="SessionStart", source="compact")
        self.assertTrue(self.bash("gh issue view 69"))

    def test_the_compaction_reaches_the_hook(self):
        conf = json.loads((ROOT / "settings/hooks.json").read_text(encoding="utf-8"))
        compact = [h["command"] for m in conf.get("hooks", conf)["SessionStart"] if m.get("matcher") == "compact" for h in m["hooks"]]
        self.assertTrue(any("inject-situational-rule.sh" in c for c in compact), compact)


if __name__ == "__main__":
    unittest.main()
