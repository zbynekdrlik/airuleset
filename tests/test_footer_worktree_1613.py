"""The footer of a session in a worktree shows the numbers of its project (issue 1613)."""
import json
import sys
import tempfile
import time
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import airuleset  # noqa: E402
import cli_ticket_facts  # noqa: E402
import cli_ticket_rot  # noqa: E402
import statusbar  # noqa: E402
from gates import bounce_unhandled  # noqa: E402

PROJECT = "/home/x/devel/shop"
TREE = PROJECT + "/.claude/worktrees/i7"


class TestFooterInAWorktree(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = tmp.name
        self.store = statusbar.cache_dir(self.home)
        self.store.mkdir(parents=True)

    def write(self, folder):
        (self.store / (statusbar.cwd_key(folder) + ".json")).write_text(json.dumps({
            "ts": time.time(), "root": PROJECT, "name": "shop", "open": 3,
            "user_waiting": 5, "user_waiting_numbers": [1, 2, 3, 4, 5], "ops_wait": 2}))

    def test_a_worktree_never_seen_before_shows_the_projects_numbers(self):
        self.write(PROJECT)
        for folder in (TREE, TREE + "/src/deep", TREE + "/.claude/worktrees/agent-1"):
            with self.subTest(folder=folder):
                shown = statusbar.tickets_segment(folder, home=self.home, spawn=False)
                self.assertIn("U 5", shown)
                self.assertIn("W 2", shown)
                self.assertEqual(statusbar.obligation_count(folder, home=self.home)[0], 3)

    def test_another_project_and_a_plain_subfolder_keep_their_own(self):
        self.write(PROJECT)
        for folder in ("/home/x/devel/shop2/.claude/worktrees/i7", PROJECT + "/.claude",
                       PROJECT + "/.claude/worktrees-old/i7", "/home/x/devel/shop2"):
            with self.subTest(folder=folder):
                self.assertNotIn("U 5", statusbar.tickets_segment(folder, home=self.home, spawn=False))

    def test_the_check_of_returned_tickets_reads_the_same_file(self):
        for path in (bounce_unhandled._cache_path, bounce_unhandled._ack_state_path):
            self.assertEqual(path(TREE, self.home), path(PROJECT, self.home))
        self.assertEqual(bounce_unhandled._cache_path(TREE, self.home),
                         str(self.store / (statusbar.cwd_key(PROJECT) + ".json")))

    def test_the_facts_of_the_tickets_are_the_projects_too(self):
        """The footer writes them for the project, `stream-wait` and `core-quals` read them from the worktree."""
        self.assertEqual(cli_ticket_facts.cache_path(TREE, self.home), cli_ticket_facts.cache_path(PROJECT, self.home))
        self.assertNotEqual(cli_ticket_facts.cache_path(PROJECT + "2", self.home), cli_ticket_facts.cache_path(PROJECT, self.home))
        cli_ticket_facts.refresh(TREE, "x/shop", [], gh_fn=lambda *a, **kw: None, home=self.home, released_fn=lambda *a: {})
        kept = json.loads(cli_ticket_facts.cache_path(PROJECT, self.home).read_text(encoding="utf-8"))
        self.assertEqual(kept["root"], PROJECT)         # the sweep drops the facts of a folder that is gone

    def test_the_rows_that_rot_are_read_from_the_worktree_too(self):
        (self.store / "shop.json").write_text(json.dumps({"root": PROJECT, "ts": time.time(), "rot_numbers": [5]}))
        self.assertEqual(cli_ticket_rot.rot_numbers_for(PROJECT, self.home), [5])
        self.assertEqual(cli_ticket_rot.rot_numbers_for(TREE, self.home), [5])

    def test_the_refresh_reads_the_project_not_the_worktree(self):
        """Its root is kept with the numbers: a removed worktree would take them along."""
        asked = []
        with mock.patch.object(airuleset, "_repo_root", side_effect=lambda cwd, runner=None: asked.append(cwd) or ""), \
                mock.patch.object(statusbar, "cache_dir", lambda home=None: self.store), \
                mock.patch("builtins.print"):
            airuleset.cmd_tickets_status(types.SimpleNamespace(cwd=TREE, refresh=True, explain=False))
        self.assertEqual(asked, [PROJECT])
        self.assertTrue((self.store / (statusbar.cwd_key(PROJECT) + ".json")).exists())


if __name__ == "__main__":
    unittest.main()
