"""#1522 — `stream-wait` does not wake a session for what that session wrote itself.

Of 318 wakes on dev1 in three days, 236 named only tickets the woken session had
just written on. The session's transcript tells its own comments, labels and closes
from everybody else's; whatever it cannot tell wakes as before. Here: a transcript in
a temporary folder and a scripted `gh`, no network.
"""

import io
import json
import os
import sys
import tempfile
import unittest
import unittest.mock
from contextlib import redirect_stderr
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import cli_own_writes as ow  # noqa: E402
import cli_stream_wait as sw  # noqa: E402
from gates import ghread  # noqa: E402
from test_stream_wait_1128 import Clock, ScriptedFetch, row  # noqa: E402

SLUG = "zbynekdrlik/airuleset"
SID = "0f0f0f0f-1111-2222-3333-444444444444"
LOOK = "2026-12-28T08:00:00Z"       # what the last look saw
WAIT = ("ops-wait",)


def used(command, ts="2026-12-28T08:05:00.100Z", cwd="/home/x/devel/airuleset", name="Bash"):
    return {"type": "assistant", "timestamp": ts, "cwd": cwd,
            "message": {"content": [{"type": "tool_use", "id": "t1", "name": name, "input": {"command": command}}]}}


def result(text, ts="2026-12-28T08:05:01.500Z", as_list=False):
    return {"type": "user", "timestamp": ts,
            "message": {"content": [{"type": "tool_result", "tool_use_id": "t1",
                                     "content": [{"type": "text", "text": text}] if as_list else text}]}}


def url(cid, n=7):
    return "https://github.com/%s/issues/%d#issuecomment-%d" % (SLUG, n, cid)


def comment(cid, at="2026-12-28T08:05:01Z", body="x"):
    return {"id": cid, "updated_at": at, "body": body}


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.comments, self.rc = {}, 0
        for patch in (unittest.mock.patch.dict(os.environ, {"CLAUDE_CODE_SESSION_ID": SID}),
                      unittest.mock.patch.object(ow.Path, "home", return_value=self.home),
                      unittest.mock.patch.object(ghread, "_run", side_effect=self.gh),
                      unittest.mock.patch.object(ghread, "canonical_slug", side_effect=self.slug)):
            patch.start()
            self.addCleanup(patch.stop)

    def gh(self, argv, *_a):
        self.asked = argv[2]
        n = int(argv[2].split("/issues/")[1].split("/")[0])
        return self.rc, json.dumps(self.comments.get(n, [])), "boom" if self.rc else ""

    @staticmethod
    def slug(directory, *_a):
        return SLUG if directory is None or "airuleset" in directory else "zbynekdrlik/other"

    def transcript(self, *entries, tail=""):
        folder = self.home / ".claude" / "projects" / "-home-x-devel-airuleset"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / (SID + ".jsonl")).write_text("".join(json.dumps(e) + "\n" for e in entries) + tail)

    def known(self, new, old=(LOOK, WAIT), n=7):
        self.err = io.StringIO()
        with redirect_stderr(self.err):
            return ow.known_changes({} if old is None else {n: old}, {} if new is None else {n: new}, "/r/airuleset")


class TestComments(Base):
    LATER = ("2026-12-28T08:05:01Z", WAIT)

    def test_a_comment_this_session_posted_is_known(self):
        self.comments = {7: [comment(501)]}
        self.transcript(used("gh issue comment 7 --body-file b.md"), result(url(501) + "\n"))
        self.assertEqual(self.known(self.LATER), {7})
        self.assertIn("issues/7/comments?since=" + LOOK, self.asked)

    def test_a_comment_this_session_read_is_known(self):
        self.comments = {7: [comment(501)]}
        self.transcript(result("[{\"url\": \"%s\"}]" % url(501), as_list=True))
        self.assertEqual(self.known(self.LATER), {7})

    def test_a_foreign_comment_is_not(self):
        self.comments = {7: [comment(777)]}
        self.transcript(used("gh issue comment 8 --body hi"), result(url(501, 8)))
        self.assertEqual(self.known(self.LATER), set())

    def test_a_foreign_comment_beside_an_own_one_is_not(self):
        self.comments = {7: [comment(501), comment(777, "2026-12-28T08:04:00Z")]}
        self.transcript(used("gh issue comment 7 --body hi"), result(url(501)))
        self.assertEqual(self.known(self.LATER), set())

    def test_a_comment_edited_after_the_session_saw_it_is_not(self):
        self.comments = {7: [comment(501, "2026-12-28T08:09:00Z")]}
        self.transcript(result(url(501)))
        self.assertEqual(self.known(("2026-12-28T08:09:00Z", WAIT)), set())

    def test_an_own_edit_of_a_comment_is_known_when_it_is_done(self):
        self.comments = {7: [comment(400, "2026-12-28T08:06:30Z")]}
        patch = used("gh api -X PATCH repos/%s/issues/comments/400 -F body=@b.md --silent" % SLUG)
        self.transcript(patch, result("", ts="2026-12-28T08:06:31Z"))
        self.assertEqual(self.known(("2026-12-28T08:06:30Z", WAIT)), {7})
        self.transcript(patch, result("", ts="2026-12-28T08:05:09Z"))
        self.assertEqual(self.known(("2026-12-28T08:06:30Z", WAIT)), set())
        self.transcript(used("gh api repos/%s/issues/comments/400" % SLUG), result("{}", ts="2026-12-28T08:06:31Z"))
        self.assertEqual(self.known(("2026-12-28T08:06:30Z", WAIT)), set())

    def test_what_the_last_look_saw_is_not_asked_about_again(self):
        self.comments = {7: [comment(400, LOOK), comment(501)]}
        self.transcript(result(url(501)))
        self.assertEqual(self.known(self.LATER), {7})

    def test_a_link_in_a_message_of_somebody_is_no_read(self):
        self.comments = {7: [comment(777)]}
        self.transcript({"type": "user", "timestamp": "2026-12-28T08:06:00Z",
                         "message": {"content": "peer: please read " + url(777)}})
        self.assertEqual(self.known(self.LATER), set())


class TestLabelsAndCloses(Base):
    AT = "2026-12-28T08:05:01Z"

    def test_an_own_relabel_is_known(self):
        self.transcript(used("cd /home/x/devel/airuleset; gh issue edit 7 --add-label needs-answer,prio:bounce"))
        self.assertEqual(self.known((self.AT, ("needs-answer", "ops-wait", "prio:bounce"))), {7})

    def test_a_foreign_label_beside_an_own_one_is_not(self):
        self.transcript(used("gh issue edit 7 --add-label needs-answer"))
        self.assertEqual(self.known((self.AT, ("needs-answer", "ops-wait", "prio:bounce"))), set())

    def test_a_foreign_relabel_with_an_own_comment_is_not(self):
        self.comments = {7: [comment(501)]}
        self.transcript(used("gh issue comment 7 --body hi"), result(url(501)))
        self.assertEqual(self.known((self.AT, ("ops-wait", "prio:bounce"))), set())

    def test_an_own_close_is_known_and_a_foreign_one_is_not(self):
        self.transcript(used("gh issue close 7 -R %s --comment 'done'" % SLUG))
        self.assertEqual(self.known(None), {7})
        self.transcript(used("gh issue close 8"))
        self.assertEqual(self.known(None), set())

    def test_the_comment_given_to_the_close_is_known_by_its_text(self):
        self.comments = {7: [comment(501, body="Done, 1.7.2 is live.\n")]}
        self.transcript(used("gh issue close 7 --comment 'Done, 1.7.2 is live.'"), result("Closed issue"))
        self.assertEqual(self.known(None), {7})
        self.comments = {7: [comment(501, body="Please do not close this.")]}
        self.assertEqual(self.known(None), set())
        self.comments = {7: [comment(501, body="")]}
        self.transcript(used("gh issue close 7"))
        self.assertEqual(self.known(None), set())

    def test_an_own_close_does_not_hide_a_foreign_comment(self):
        self.comments = {7: [comment(777)]}
        self.transcript(used("gh issue close 7"))
        self.assertEqual(self.known(None), set())

    def test_an_own_edit_of_the_description_is_known(self):
        self.transcript(used("gh issue edit 7 --body-file b.md"))
        self.assertEqual(self.known((self.AT, WAIT)), {7})

    def test_a_change_nobody_can_place_is_not(self):
        self.transcript(used("gh issue view 7"), result("title"))
        self.assertEqual(self.known((self.AT, WAIT)), set())

    def test_the_same_number_in_another_repository_is_not(self):
        for command, cwd in (("gh issue close 7 -R zbynekdrlik/other", "/home/x/devel/airuleset"),
                             ("cd /home/x/devel/dstack && gh issue close 7", "/home/x/devel/airuleset"),
                             ("cd $D && gh issue close 7", "/home/x/devel/airuleset"),
                             ("gh issue close 7", "/home/x/devel/dstack"), ("gh issue close 7", None)):
            with self.subTest(command=command, cwd=cwd):
                self.transcript(used(command, cwd=cwd))
                self.assertEqual(self.known(None), set())

    def test_words_about_a_command_are_no_command(self):
        for command in ("echo gh issue close 7", "git commit -m 'gh issue close 7'",
                        "cat > x.md <<'EOF'\ngh issue close 7\nEOF"):
            with self.subTest(command=command):
                self.transcript(used(command))
                self.assertEqual(self.known(None), set())

    def test_a_command_before_the_last_look_is_not_the_reason(self):
        self.transcript(used("gh issue close 7", ts="2026-12-28T07:30:00Z"))
        self.assertEqual(self.known(None), set())

    def test_a_ticket_that_came_in_always_wakes(self):
        self.comments = {7: [comment(501)]}
        self.transcript(used("gh issue edit 7 --remove-label autopilot-skip"), result(url(501)))
        self.assertEqual(self.known((self.AT, ()), old=None), set())


class TestUnsureWakes(Base):
    NEW = ("2026-12-28T08:05:01Z", WAIT)

    def test_no_transcript_no_session_id_or_a_failed_read(self):
        self.comments = {7: [comment(501)]}
        self.assertEqual(self.known(self.NEW), set())
        self.transcript(result(url(501)))
        with unittest.mock.patch.dict(os.environ):
            del os.environ["CLAUDE_CODE_SESSION_ID"]
            self.assertEqual(self.known(self.NEW), set())
        self.rc = 1
        self.assertEqual(self.known(self.NEW), set())
        self.assertIn("comments of #7 not read (boom)", self.err.getvalue())

    def test_an_answer_nobody_can_parse_is_logged_and_wakes(self):
        self.comments = {7: [{"id": 501}]}
        self.transcript(result(url(501)))
        self.assertEqual(self.known(self.NEW), set())
        self.assertIn("own writes unreadable (KeyError", self.err.getvalue())

    def test_a_half_written_last_line_and_odd_entries_do_no_harm(self):
        self.comments = {7: [comment(501)]}
        self.transcript(result(url(501)), {"type": "x", "timestamp": None, "m": url(1)}, ["issuecomment-1"],
                        {"type": "user", "timestamp": "2026-12-28T08:06:00Z", "message": {"content": [{"type": "tool_result", "content": None}, "issuecomment-2"]}},
                        tail='{"type": "user", "issuecomment-')
        self.assertEqual(self.known(self.NEW), {7})

    def test_only_the_end_of_a_big_transcript_is_read(self):
        self.comments = {7: [comment(501)]}
        self.transcript(result(url(501)), *[result("issuecomment- filler " * 20) for _ in range(20)])
        with unittest.mock.patch.object(ow, "TAIL_BYTES", 2000):
            self.assertEqual(self.known(self.NEW), set())


class TestTheWaiter(unittest.TestCase):
    A, B, C = ({7: row(7, t), 8: row(8, u)} for t, u in (("T1", "T1"), ("T2", "T1"), ("T2", "T2")))

    def run_wait(self, polls, known):
        clock, asked, err = Clock(), [], io.StringIO()

        def known_fn(old, new):
            asked.append((old, new))
            return known(old, new)
        with redirect_stderr(err):
            verdict, lines, stats = sw.wait_for_change(
                ScriptedFetch([(p, None) for p in polls]), 300, 3600, now_fn=clock.now, sleep_fn=clock.sleep,
                backoff_fn=lambda: 0, known_fn=known_fn)
        return verdict, lines, stats["polls"], asked, err.getvalue()

    def test_an_own_change_keeps_it_waiting_for_the_next_one(self):
        verdict, lines, polls, asked, err = self.run_wait([self.A, self.B, self.B, self.C], lambda o, n: {7})
        self.assertEqual((verdict, lines, polls), ("changed", ["#8 updated (new activity)"], 4))
        self.assertIn("own change of #7, still waiting", err)
        # the second question starts from the state after the own change
        self.assertEqual(asked[1][0], sw.fingerprint(self.B))

    def test_a_foreign_change_beside_an_own_one_wakes_and_is_the_only_one_named(self):
        verdict, lines, polls, _asked, _err = self.run_wait([self.A, self.C], lambda o, n: {7})
        self.assertEqual((verdict, lines, polls), ("changed", ["#8 updated (new activity)"], 2))

    def test_the_command_asks_about_this_repository(self):
        with tempfile.TemporaryDirectory() as tmp, \
                unittest.mock.patch.object(sw, "STATE_DIR", tmp), \
                unittest.mock.patch.object(sw, "_repo_root", return_value="/r"), \
                unittest.mock.patch.object(sw, "is_core", return_value=True), \
                unittest.mock.patch.object(sw, "idle_gate", return_value=([], [])), \
                unittest.mock.patch.object(sw, "in_flight", return_value=(None, [])), \
                unittest.mock.patch.object(sw, "wait_for_change", return_value=("heartbeat", [], {"polls": 1, "errors": 0, "holds": 0})) as wait, \
                unittest.mock.patch.object(ow, "known_changes", return_value={1}) as known, \
                unittest.mock.patch("sys.stdout", io.StringIO()):
            self.assertEqual(sw.run(unittest.mock.Mock(interval=300, max=60, left=False, track=None)), 0)
            self.assertEqual(wait.call_args.kwargs["known_fn"]("o", "n"), {1})
        known.assert_called_once_with("o", "n", "/r")


if __name__ == "__main__":
    unittest.main()
