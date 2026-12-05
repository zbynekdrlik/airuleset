"""#1427 — an owner-deferred question (`autopilot-skip` + a `Deferred-until:` line)
returns to U by itself on its date: `autopilot-skip` -> `needs-decision` plus a
comment, run after the close-released pass (Job 56)."""
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import cli_deferred_return as dr   # noqa: E402


def _issue(n, comments=(), body="", labels=("autopilot-skip",)):
    return {"number": n, "title": "t%d" % n, "body": body,
            "labels": [{"name": x} for x in labels],
            "comments": [{"body": c} for c in comments]}


class FakeGh:
    def __init__(self, issues):
        self.issues, self.calls = issues, []

    def __call__(self, argv):
        self.calls.append(argv)
        out = json.dumps(self.issues) if argv[:2] == ["issue", "list"] else ""
        return type("R", (), {"returncode": 0, "stdout": out, "stderr": ""})()


class TestDue(unittest.TestCase):

    def test_newest_line_wins_and_the_date_decides(self):
        rows = [_issue(1, ["Deferred-until: 2026-12-17 (then back to U)"]),
                _issue(2, ["Deferred-until: 2026-12-01", "Deferred-until: 2026-12-30"]),
                _issue(3, [], body="Deferred-until: 2026-12-05"),
                _issue(4, ["no date here"])]
        self.assertEqual([n for n, _d, _t in dr.due(rows, "2026-12-17")], [1, 3])
        self.assertEqual([n for n, _d, _t in dr.due(rows, "2026-12-04")], [])

    def test_the_line_may_sit_inside_a_sentence(self):
        # live odoo-erp #10384: "... moved to autopilot-skip. Deferred-until: 2026-12-17 (then back to U)"
        rows = [_issue(9, ["Owner deferred it; parked with Deferred-until: 2026-12-17 (then back to U)."])]
        self.assertEqual([n for n, _d, _t in dr.due(rows, "2026-12-17")], [9])

    def test_a_skip_without_a_date_is_never_touched(self):
        self.assertEqual(dr.due([_issue(5, ["plain skip"])], "2099-01-01"), [])

    def test_a_bad_date_is_ignored(self):
        self.assertEqual(dr.due([_issue(6, ["Deferred-until: 2026-13-45"])], "2099-01-01"), [])


class TestRun(unittest.TestCase):

    def test_apply_swaps_labels_and_comments(self):
        gh = FakeGh([_issue(7, ["Deferred-until: 2026-12-17"])])
        lines = dr.run("owner/repo", apply=True, gh_fn=gh, today="2026-12-17")
        edits = [c for c in gh.calls if c[:2] == ["issue", "edit"]]
        self.assertEqual(edits, [["issue", "edit", "7", "-R", "owner/repo",
                                  "--remove-label", "autopilot-skip",
                                  "--add-label", "needs-decision"]])
        self.assertTrue(any(c[:2] == ["issue", "comment"] for c in gh.calls))
        self.assertIn("#7", lines[0])

    def test_dry_run_changes_nothing(self):
        gh = FakeGh([_issue(8, ["Deferred-until: 2026-12-01"])])
        lines = dr.run("owner/repo", apply=False, gh_fn=gh, today="2026-12-17")
        self.assertEqual([c for c in gh.calls if c[:2] != ["issue", "list"]], [])
        self.assertIn("would return", lines[0])

    def test_close_released_runs_the_pass(self):
        import inspect
        import cli_close_released
        self.assertIn("cli_deferred_return", inspect.getsource(cli_close_released.cmd_close_released))


if __name__ == "__main__":
    unittest.main()
