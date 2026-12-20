"""#1474 review — the Bounce-round is read again right before the RFR post.

`airuleset.py handoff` reads the round before its pre-flights. A BOUNCE verdict
posted in between makes the gate expect one round more than the RFR states and
fail it with BOUNCE-ROUND MISMATCH. `cli_quals._post_rfr` re-reads the round and
refuses the post when it grew; a lower re-read (a failed fetch reads round 1)
never blocks a hand-off.
"""
import contextlib
import inspect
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
    def post(self, first, again, repo=SLUG):
        run = _Run()
        rounds = mk.MagicMock(return_value=again)
        r = cli_quals._post_rfr(7, repo, "/x/body.md", first, run, rounds)
        return r, run.calls, rounds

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
        return rc, out.getvalue(), proc.posted

    def test_a_verdict_landing_mid_handoff_refuses(self):
        rc, out, posted = self.handoff(2)
        self.assertEqual(rc, 1, out)
        self.assertEqual(posted, [])
        self.assertIn("Bounce-round 1 is now 2", out)

    def test_an_unchanged_round_posts(self):
        rc, out, posted = self.handoff(1)
        self.assertEqual(rc, 0, out)
        self.assertEqual(len(posted), 1)


class TestComposerPath(unittest.TestCase):
    def test_the_composer_posts_through_the_re_check(self):
        src = inspect.getsource(airuleset.cmd_handoff)
        self.assertIn("_post_rfr(", src)
        self.assertNotIn('"issue", "comment"', src)


if __name__ == "__main__":
    unittest.main()
