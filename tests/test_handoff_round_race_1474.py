"""#1474 review — the Bounce-round is read again right before the RFR post.

`airuleset.py handoff` reads the round before its pre-flights. A BOUNCE verdict
posted in between makes the gate expect one round more than the RFR states and
fail it with BOUNCE-ROUND MISMATCH. `cli_quals._post_rfr` re-reads the round and
refuses the post when it grew; a lower re-read (a failed fetch reads round 1)
never blocks a hand-off.
"""
import argparse
import contextlib
import io
import os
import subprocess
import sys
import tempfile
import unittest
import unittest.mock as mk

_REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _REPO)
sys.path.insert(0, os.path.join(_REPO, "tests"))

import airuleset  # noqa: E402
import cli_quals  # noqa: E402
from test_handoff_body_file_stamp_1344 import BRANCH, SLUG, _body, _Proc  # noqa: E402


class _Run:
    def __init__(self):
        self.calls = []

    def __call__(self, argv, *a, **k):
        self.calls.append(argv)
        return subprocess.CompletedProcess(argv, 0, "", "")


class TestPostRfr(unittest.TestCase):
    def post(self, first, again, repo=SLUG, receipt=None):
        run = _Run()
        rounds = mk.MagicMock(return_value=again)
        r = cli_quals._post_rfr(7, repo, "/x/body.md", first, run, rounds,
                                receipt=receipt)
        return r, run.calls, rounds

    def test_a_refusal_removes_the_receipt(self):
        """Review 2: a receipt left behind lets the composer hook allow a manual
        `gh issue comment --body-file` of the very body the refusal stopped."""
        with tempfile.TemporaryDirectory() as td:
            receipt = os.path.join(td, "o-r-7.json")
            open(receipt, "w").close()
            self.post(2, 3, receipt=receipt)
            self.assertFalse(os.path.exists(receipt))
            open(receipt, "w").close()
            self.post(2, 2, receipt=receipt)
            self.assertTrue(os.path.exists(receipt))

    def test_a_failed_post_names_gh(self):
        def run(argv):
            return subprocess.CompletedProcess(argv, 1, "", "HTTP 502\n")
        r = cli_quals._post_rfr(7, SLUG, "/x/b.md", 1, run, mk.MagicMock(return_value=1))
        self.assertEqual(r.returncode, 1)
        self.assertEqual(r.stderr, "gh issue comment failed: HTTP 502")

    def test_an_unchanged_round_posts(self):
        r, calls, rounds = self.post(2, 2)
        self.assertEqual(r.returncode, 0)
        self.assertEqual(calls, [["gh", "issue", "comment", "7", "--body-file",
                                  "/x/body.md", "-R", SLUG]])
        self.assertEqual(rounds.call_args.kwargs.get("repo"), SLUG)

    def test_a_new_verdict_refuses_the_post(self):
        r, calls, _ = self.post(2, 3)
        self.assertEqual(r.returncode, 1)
        self.assertEqual(calls, [])
        self.assertIn("Bounce-round 2 is now 3", r.stderr)
        self.assertIn("run handoff again", r.stderr)

    def test_a_failed_re_read_never_blocks(self):
        r, calls, _ = self.post(3, 1)
        self.assertEqual(r.returncode, 0)
        self.assertEqual(len(calls), 1)

    def test_no_repo_posts_without_r(self):
        _, calls, _ = self.post(1, 1, repo=None)
        self.assertEqual(calls, [["gh", "issue", "comment", "7", "--body-file", "/x/body.md"]])


class TestBodyFilePath(unittest.TestCase):
    """The --body-file hand-off end to end, rounds read 2 then `again`."""

    def handoff(self, again):
        proc = _Proc()
        with tempfile.TemporaryDirectory() as td:
            src = os.path.join(td, "body.md")
            with open(src, "w") as f:
                f.write(_body())
            home = os.path.join(td, "home")
            os.makedirs(home)
            none = mk.MagicMock(return_value=None)
            with contextlib.ExitStack() as st:
                st.enter_context(mk.patch.dict(os.environ, {"HOME": home}))
                for name in ("_handoff_gk_preflight", "_handoff_guide_preflight",
                             "_handoff_agent_eval_preflight", "_handoff_spec_preflight",
                             "_handoff_prod_transfer_preflight", "gk_watch_issue"):
                    st.enter_context(mk.patch.object(airuleset, name, none))
                st.enter_context(mk.patch.object(
                    airuleset, "_handoff_epic_preflight", return_value=(None, {})))
                st.enter_context(mk.patch.object(
                    airuleset, "_handoff_clear_bounce", return_value=False))
                st.enter_context(mk.patch.object(
                    airuleset, "_stream_self_login", return_value="me"))
                st.enter_context(mk.patch.object(
                    airuleset, "_bounce_round", side_effect=[1, again]))
                st.enter_context(mk.patch("subprocess.run", proc))
                out = st.enter_context(contextlib.redirect_stdout(io.StringIO()))
                rc = airuleset._cmd_handoff_post_body_file(SLUG, 7, BRANCH, src)
            gdir = os.path.join(home, airuleset.HANDOFF_GATE_DIR)
            receipts = [n for n in os.listdir(gdir) if n.endswith(".json")]
        return rc, out.getvalue(), proc.posted, receipts

    def test_a_verdict_landing_mid_handoff_refuses(self):
        rc, out, posted, receipts = self.handoff(2)
        self.assertEqual(rc, 1, out)
        self.assertEqual(posted, [])
        self.assertEqual(receipts, [])
        self.assertIn("Bounce-round 1 is now 2", out)

    def test_an_unchanged_round_posts(self):
        rc, out, posted, receipts = self.handoff(1)
        self.assertEqual(rc, 0, out)
        self.assertEqual(len(posted), 1)
        self.assertEqual(len(receipts), 1)


HEAD = "0123456789abcdef0123456789abcdef01234567"


class _GitGh(_Proc):
    def __call__(self, argv, *a, **k):
        if argv[:3] == ["git", "rev-parse", "HEAD"]:
            return subprocess.CompletedProcess(argv, 0, HEAD + "\n", "")
        if argv[:2] == ["git", "ls-remote"]:
            return subprocess.CompletedProcess(
                argv, 0, "%s\trefs/heads/%s\n" % (HEAD, BRANCH), "")
        return super().__call__(argv, *a, **k)


class TestComposerPath(unittest.TestCase):
    """Review 2: the composer (`--self-review-file`) path, end to end."""

    def compose(self, rounds):
        proc = _GitGh()
        with tempfile.TemporaryDirectory() as td:
            table = os.path.join(td, "review.md")
            with open(table, "w") as f:
                f.write("| lens | verdict |\n")
            home = os.path.join(td, "home")
            os.makedirs(home)
            none = mk.MagicMock(return_value=None)
            args = argparse.Namespace(repo=SLUG, issue=7, branch=BRANCH,
                                      self_review_file=table,
                                      self_review_model="claude-opus-5-5")
            with contextlib.ExitStack() as st:
                st.enter_context(mk.patch.dict(os.environ, {"HOME": home}))
                for name in ("_handoff_gk_preflight", "_handoff_guide_preflight",
                             "_handoff_agent_eval_preflight", "_handoff_spec_preflight",
                             "_handoff_prod_transfer_preflight", "gk_watch_issue"):
                    st.enter_context(mk.patch.object(airuleset, name, none))
                for name, value in (("_handoff_epic_preflight", (None, {})),
                                    ("_handoff_clear_bounce", False),
                                    ("_stream_self_login", "me"),
                                    ("_validate_self_review_table", (True, "")),
                                    ("_load_lens_list", []),
                                    ("_repo_root", td)):
                    st.enter_context(mk.patch.object(airuleset, name, return_value=value))
                st.enter_context(mk.patch.object(airuleset, "_bounce_round",
                                                 side_effect=rounds))
                st.enter_context(mk.patch("cli_handoff_template.compose_body",
                                          return_value=("READY-FOR-REVIEW: x\n", None)))
                st.enter_context(mk.patch("subprocess.run", proc))
                out = st.enter_context(contextlib.redirect_stdout(io.StringIO()))
                rc = airuleset.cmd_handoff(args)
            gdir = os.path.join(home, airuleset.HANDOFF_GATE_DIR)
            receipts = [n for n in os.listdir(gdir) if n.endswith(".json")]
        return rc, out.getvalue(), proc.posted, receipts

    def test_a_grown_round_refuses_the_composed_post(self):
        rc, out, posted, receipts = self.compose([1, 2])
        self.assertEqual(rc, 1, out)
        self.assertEqual(posted, [])
        self.assertEqual(receipts, [])
        self.assertIn("Bounce-round 1 is now 2", out)

    def test_an_unchanged_round_posts_the_composed_body(self):
        rc, out, posted, receipts = self.compose([1, 1])
        self.assertEqual(rc, 0, out)
        self.assertEqual(posted, ["READY-FOR-REVIEW: x\n"])
        self.assertEqual(len(receipts), 1)


if __name__ == "__main__":
    unittest.main()
