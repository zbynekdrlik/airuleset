"""#1522 — `stream-wait` does not wake a session for what that session wrote itself.

Of 318 wakes on dev1 in three days, 236 named only tickets the woken session had
just written on. The session's transcript tells its own comments, labels and closes
from everybody else's; whatever it cannot tell wakes as before. Here: a transcript in
a temporary folder and a scripted `gh`, no network.
"""

import io
import itertools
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

import cli_gh_rate_cost  # noqa: E402
import cli_own_writes as ow  # noqa: E402
import cli_stream_wait as sw  # noqa: E402
from gates import ghread  # noqa: E402
from test_stream_wait_1128 import Clock, ScriptedFetch, row  # noqa: E402

SLUG = "zbynekdrlik/airuleset"
SID = "0f0f0f0f-1111-2222-3333-444444444444"
DAY = "2026-12-28T%sZ"
LOOK = DAY % "08:00:00"       # what the last look saw
WAIT = ("ops-wait",)
HOME, OTHER = "/home/x/devel/airuleset", "/home/x/devel/dstack"
_ids = itertools.count(1)


def call(command, output="", start="08:05:00.100", end="08:05:01.500", cwd=HOME, **more):
    """A Bash call and its result, as the two transcript entries they are."""
    name = "toolu_%d" % next(_ids)
    return [{"type": "assistant", "timestamp": DAY % start, "cwd": cwd,
             "message": {"content": [{"type": "text", "text": "x"},
                                     {"type": "tool_use", "id": name, "name": "Bash", "input": {"command": command}}]}},
            {"type": "user", "timestamp": DAY % end,
             "message": {"content": [dict({"type": "tool_result", "tool_use_id": name, "content": output}, **more)]}}]


def url(cid, n=7):
    return "https://github.com/%s/issues/%d#issuecomment-%d\n" % (SLUG, n, cid)


def comment(cid, clock="08:05:01", body="x"):
    return {"id": cid, "updated_at": DAY % clock, "body": body}


def at(clock, *labels):
    return (DAY % clock, labels or WAIT)


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.comments, self.issues, self.rc, self.asked, self.edits = {}, {}, 0, [], None
        for patch in (unittest.mock.patch.dict(os.environ, {"CLAUDE_CODE_SESSION_ID": SID}),
                      unittest.mock.patch.object(ow.Path, "home", return_value=self.home),
                      unittest.mock.patch.object(ghread, "_run", side_effect=self.gh),
                      unittest.mock.patch.object(cli_gh_rate_cost, "record_query_cost"),
                      unittest.mock.patch.object(ghread, "_gh_env", return_value={"GH_CONFIG_DIR": "house"}),
                      unittest.mock.patch.object(ghread, "canonical_slug", side_effect=self.slug)):
            patch.start()
            self.addCleanup(patch.stop)

    def gh(self, argv, _cwd, _timeout, env, _runner):
        self.asked.append(argv[2])
        if env != {"GH_CONFIG_DIR": "house"}:
            return 4, "", "no login"
        if argv[2] == "graphql":
            self.assertIn('repository(owner:"Zbynekdrlik",name:"airuleset")', argv[4])
            answer = {"data": {"repository": {"i%d" % n: i for n, i in self.issues.items() if "issue(number:%d)" % n in argv[4]}}}
        else:
            answer = self.comments.get(int(argv[2].split("/issues/")[1].split("/")[0]), [])
        return self.rc, json.dumps(answer), "boom" if self.rc else ""

    @staticmethod
    def slug(directory, *_a):
        return "Zbynekdrlik/airuleset" if directory is None or "airuleset" in directory else "zbynekdrlik/other"

    def transcript(self, *calls, tail="", head=""):
        folder = self.home / ".claude" / "projects" / "-home-x-devel-airuleset"
        folder.mkdir(parents=True, exist_ok=True)
        entries = [e for c in calls for e in (c if isinstance(c, list) else [c])]
        (folder / (SID + ".jsonl")).write_text(head + "".join(json.dumps(e) + "\n" for e in entries) + tail)

    def github(self, n, stamp, labels, state="OPEN"):
        self.issues[n] = {"state": state, "updatedAt": stamp, "userContentEdits": self.edits and {"nodes": [{"editedAt": DAY % e} for e in self.edits]},
                          "labels": {"nodes": [{"name": lb} for lb in labels]}}

    def own(self, new, old=(LOOK, WAIT), n=7, now=None):
        if new is not None:
            self.github(n, *(now or new))
        self.err = io.StringIO()
        with redirect_stderr(self.err):
            got = ow.own_changes({n: old}, {} if new is None else {n: new}, "/r/airuleset")
        self.assertIn(got, (set(), {n}))
        return bool(got)

    def left(self, clock="08:05:01", state="CLOSED", labels=WAIT):
        self.github(7, DAY % clock, labels, state)


class TestComments(Base):
    POST = "gh issue comment 7 --body-file b.md"

    def test_a_comment_this_session_posted(self):
        self.comments = {7: [comment(400, "08:00:00"), comment(501)]}
        self.transcript(call(self.POST, url(501)))
        self.assertTrue(self.own(at("08:05:02")))
        self.assertIn("issues/7/comments?since=" + LOOK, self.asked[-1])
        self.transcript(call("python3 airuleset.py design-record --issue 7 --body-file d.md", "posted " + url(501)))
        self.assertTrue(self.own(at("08:05:01")))

    def test_a_comment_posted_with_gh_api(self):
        """#1672: streamer's own plan ended its waiter, and the owner got the check's page of English."""
        self.comments = {7: [comment(501)]}
        path = "repos/%s/issues/7/comments" % SLUG
        for command in ("S=/tmp/x; cd /r\ngh api %s -F body=@$S/plan.md --jq .html_url\ncat > mk.py <<'EOF'\nx\nEOF" % path, "gh api -X POST %s -f body='hi'" % path,
                        "gh api \\\n  %s \\\n  --field body=@b.md" % path, "gh api --method POST %s --input b.json" % path, "gh api -F body=@b.md \"repos/$R/issues/$n/comments\"",
                        "gh api %s -f \"body=$B\"" % path, "gh api %s --raw-field 'body=hi'" % path, "gh api %s -f body=\"$(cat b.md)\"" % path):
            self.transcript(call(command, url(501)))
            self.assertTrue(self.own(at("08:05:01")), command)
        for command in ("gh api %s --jq .[-1].html_url" % path, "gh api '%s?per_page=9' --jq '.[]|.html_url+.body'; curl -f body=x" % path,
                        "python3 send.py --url \"$(gh api %s --jq .[-1].html_url)\" --input m.json" % path,
                        "gh api repos/%s/issues/8 -X PATCH -f body=\"$(gh api %s --jq .[-1].html_url)\" -f title=x" % (SLUG, path)):
            self.transcript(call(command, url(501)))
            self.assertFalse(self.own(at("08:05:01")), command)

    def test_a_foreign_comment_wakes_alone_and_beside_an_own_one(self):
        self.comments = {7: [comment(777)]}
        self.transcript(call("gh issue comment 8 --body hi", url(501, 8)))
        self.assertFalse(self.own(at("08:05:01")))
        self.comments = {7: [comment(501), comment(777, "08:04:00")]}
        self.transcript(call(self.POST, url(501)))
        self.assertFalse(self.own(at("08:05:01")))

    def test_a_comment_only_read_or_linked_wakes(self):
        self.comments = {7: [comment(777)]}
        for command in ("gh issue view 7 --json comments --jq '.comments[].url'", "gh issue view 7 --comments"):
            self.transcript(call(command, "the verdict is at " + url(777)))
            self.assertFalse(self.own(at("08:05:01")))
        # read in the call that posted, but written by somebody else before it
        self.comments = {7: [comment(777, "08:03:00"), comment(501)]}
        self.transcript(call(self.POST + "; gh issue view 7 --json comments", url(501) + url(777)))
        self.assertFalse(self.own(at("08:05:01")))

    def test_an_own_comment_somebody_edited_later_wakes(self):
        self.comments = {7: [comment(501, "08:09:00")]}
        self.transcript(call(self.POST, url(501)))
        self.assertFalse(self.own(at("08:09:00")))

    def test_a_call_that_also_waited_explains_nothing(self):
        # ten minutes: what happened on the ticket in that time is not all this session's
        self.comments = {7: [comment(501, "08:05:01"), comment(777, "08:10:00")]}
        self.transcript(call(self.POST + "; ./wait-ci; gh issue view 7 --json comments", url(501) + url(777), end="08:15:00"))
        self.assertFalse(self.own(at("08:10:00")))

    def test_an_answer_read_back_in_the_call_that_posted_wakes(self):
        self.comments = {7: [comment(501, "08:05:01"), comment(777, "08:05:40")]}
        for post in ("gh api repos/%s/issues/7/comments -F body=@q.md" % SLUG, self.POST):
            self.transcript(call(post + "; sleep 60; gh api repos/%s/issues/7/comments --jq .[].html_url" % SLUG, url(501) + url(777), end="08:06:03"))
            self.assertFalse(self.own(at("08:05:40")), post)
        # two posted, two written
        self.transcript(call(self.POST + "; sleep 30; " + self.POST, url(501) + url(777), end="08:05:45"))
        self.assertTrue(self.own(at("08:05:40")))

    def test_an_own_edit_of_a_comment(self):
        self.comments = {7: [comment(400)]}
        self.transcript(call("gh api -X PATCH repos/%s/issues/comments/400 -F body=@b.md --silent" % SLUG))
        self.assertTrue(self.own(at("08:05:01")))
        self.transcript(call("curl -X PATCH https://api.github.com/repos/%s/issues/comments/400 -d @b.json" % SLUG))
        self.assertTrue(self.own(at("08:05:01")))
        self.transcript(call("gh api repos/%s/issues/comments/400" % SLUG))
        self.assertFalse(self.own(at("08:05:01")))

    def test_more_than_one_page_wakes(self):
        self.comments = {7: [comment(501)] * ow.PAGE}
        self.transcript(call(self.POST, url(501)))
        self.assertFalse(self.own(at("08:05:01")))
        self.assertIn("more comments than one page", self.err.getvalue())


class TestLabelsAndCloses(Base):
    def test_an_own_relabel(self):
        self.transcript(call("cd %s; gh issue edit 7 --add-label needs-answer,x --remove-label ops-wait" % HOME))
        self.assertTrue(self.own(at("08:05:01", "needs-answer", "x")))
        self.assertFalse(self.own(at("08:05:01", "needs-answer", "prio:bounce", "x")))

    def test_the_ticket_stands_as_the_own_writes_left_it(self):
        # what somebody else turned back before the last own comment
        self.comments = {7: [comment(501, "08:15:00")]}
        post = call("gh issue comment 7 --body hi", url(501), start="08:15:00", end="08:15:01")
        new = at("08:15:00")
        self.transcript(call("gh issue edit 7 --add-label needs-answer"), post)
        self.assertFalse(self.own(new))
        self.transcript(call("gh issue edit 7 --remove-label ops-wait"), post)
        self.assertFalse(self.own(new))
        self.transcript(call("gh issue close 7"), post)
        self.assertFalse(self.own(new))
        self.transcript(call("gh issue close 7"), call("gh issue reopen 7"),
                        call("gh issue edit 7 --add-label x --remove-label ops-wait"),
                        call("gh issue edit 7 --remove-label x --add-label ops-wait"), post)
        self.assertTrue(self.own(new))

    def test_a_foreign_edit_of_the_description_wakes(self):
        self.comments = {7: [comment(501, "08:15:00")]}
        self.edits = ["08:10:00"]
        post = call("gh issue comment 7 --body hi", url(501), start="08:15:00", end="08:15:01")
        self.transcript(post)
        self.assertFalse(self.own(at("08:15:00")))
        self.transcript(call("gh issue edit 7 --title x", start="08:10:00", end="08:10:01"), post)
        self.assertFalse(self.own(at("08:15:00")))
        self.transcript(call("gh issue edit 7 --body-file b.md", start="08:10:00", end="08:10:01"), post)
        self.assertTrue(self.own(at("08:15:00")))
        self.transcript(call("gh issue edit 7 --body-file b.md"), post)      # an own edit, five minutes earlier
        self.assertFalse(self.own(at("08:15:00")))
        self.edits = ["08:15:00", "08:10:00"]       # an own one after it: did it see the line that came in?
        both = call("gh issue edit 7 --body-file b.md; gh issue comment 7 --body hi", url(501), start="08:15:00", end="08:15:01")
        self.transcript(both)
        self.assertFalse(self.own(at("08:15:00")))
        self.edits = ["08:15:00"]
        self.assertTrue(self.own(at("08:15:00")))
        self.edits = ["08:00:00"]                   # the last look saw it
        self.transcript(post)
        self.assertTrue(self.own(at("08:15:00")))

    def test_what_github_shows_now_counts_not_the_older_search(self):
        self.transcript(call("gh issue edit 7 --title x"))
        self.assertTrue(self.own(at("08:05:01")))
        self.assertFalse(self.own(at("08:05:01"), now=at("08:20:00")))              # and then somebody
        self.assertFalse(self.own(at("08:05:01"), now=at("08:05:01", "ops-wait", "x")))
        self.assertFalse(self.own(at("08:05:01"), now=(LOOK, WAIT)))                # an answer from before the change

    def test_the_direction_of_a_label_counts(self):
        self.transcript(call("gh issue edit 7 --remove-label prio:bounce"))
        self.assertFalse(self.own(at("08:05:01", "ops-wait", "prio:bounce")))
        self.transcript(call("gh issue edit 7 --add-label ops-wait"))
        self.assertFalse(self.own(at("08:05:01", "x"), old=(LOOK, ("ops-wait", "x"))))

    def test_an_own_write_explains_nothing_that_came_after_it(self):
        self.transcript(call("gh issue edit 7 --body-file b.md --add-label ops-wait", start="08:00:00", end="08:00:01"))
        self.assertTrue(self.own(at("08:00:02")))
        self.assertFalse(self.own(at("12:00:00")))
        self.assertFalse(self.own(at("12:00:00", "x"), old=(LOOK, ("ops-wait", "x"))))
        self.comments = {7: [comment(501, "08:00:01")]}
        self.transcript(call("gh issue comment 7 --body hi", url(501), start="08:00:00", end="08:00:01"))
        self.assertTrue(self.own(at("08:00:02")))
        self.assertFalse(self.own(at("08:30:00")))

    def test_a_foreign_relabel_beside_an_own_comment_wakes(self):
        self.comments = {7: [comment(501)]}
        self.transcript(call("gh issue comment 7 --body hi", url(501)))
        self.assertFalse(self.own(at("08:05:01", "ops-wait", "prio:bounce")))

    def test_an_own_close(self):
        self.left()
        self.transcript(call("gh issue close 7 -R %s --reason completed" % SLUG))
        self.assertTrue(self.own(None))
        self.left("08:30:00")                       # something happened on it after that
        self.assertFalse(self.own(None))
        self.left()
        for command in ("gh issue close 8", "gh issue edit 7 --body-file b.md", "gh issue close 8 -c 7",
                        "gh issue close 8 --comment 'see 7'", "gh issue close 7 --help"):
            with self.subTest(command=command):
                self.transcript(call(command))
                self.assertFalse(self.own(None))

    def test_a_ticket_relabelled_out_of_the_set(self):
        self.left(state="OPEN", labels=("ops-wait", "autopilot-skip"))
        self.transcript(call("gh issue edit 7 --add-label autopilot-skip"))
        self.assertTrue(self.own(None))
        self.transcript(call("gh issue edit 7 --title x"))
        self.assertFalse(self.own(None))
        self.left(state="OPEN")                     # out of the set, and GitHub shows nothing that explains it
        self.assertFalse(self.own(None))

    def test_the_usual_ways_to_write_the_command(self):
        for command in ("gh issue edit 7 --title x 2>&1 | tail -1", "gh issue edit 7 --title=x > /dev/null 2>&1", "gh issue edit 7 -t x &>/tmp/o",
                        "cat > b.md <<EOF\ngh issue close 7\nEOF\ngh issue edit 7 --body-file b.md", "x=$(date); gh issue edit 7 -t \"$x (a)\"",
                        "cd ~/airuleset && gh issue edit 7 --title x || exit 1", "# don't\ngh issue edit 7 --title 'x'", "gh issue edit 7 --title \"a \\\"b\\\" #c\" # it's", "gh issue edit 6 7 --title x"):
            with self.subTest(command=command):
                self.transcript(call(command))
                self.assertTrue(self.own(at("08:05:01")))

    def test_an_own_close_that_somebody_took_back_wakes(self):
        self.transcript(call("gh issue close 7"))
        self.assertFalse(self.own(at("08:07:00")))

    def test_the_comment_given_to_the_close_is_known_by_its_text(self):
        self.left()
        self.transcript(call("gh issue close 7 --comment 'Done, 1.7.2 is live.'", "Closed issue"))
        for body, own in (("Done, 1.7.2 is live.\n", True), ("Please do not close this.", False), ("", False)):
            with self.subTest(body=body):
                self.comments = {7: [comment(501, body=body)]}
                self.assertEqual(self.own(None), own)
        # the same words, but not written by that call
        self.comments = {7: [comment(501, "08:03:00", "Done, 1.7.2 is live.")]}
        self.assertFalse(self.own(None))
        self.comments = {7: [comment(501, body="")]}
        self.transcript(call("gh issue close 7"))
        self.assertFalse(self.own(None))

    def test_a_refused_command_did_nothing(self):
        self.left()
        self.transcript(call("gh issue close 7", "BLOCKED by a hook", is_error=True))
        self.assertFalse(self.own(None))

    def test_a_change_nobody_can_place_wakes(self):
        self.transcript(call("gh issue view 7", "title"))
        self.assertFalse(self.own(at("08:05:01")))

    def test_a_command_before_the_last_look_is_not_the_reason(self):
        # #8, quiet since long, changed as well: its longer span is not the one of #7
        self.transcript(call("gh issue edit 7 --add-label prio:bounce", start="07:30:00", end="07:30:01"),
                        call("gh issue comment 7 --body hi", url(501)))
        self.comments = {7: [comment(501)], 8: []}
        self.github(7, *at("08:05:01", "ops-wait", "prio:bounce"))
        self.github(8, *at("08:05:01"))
        got = ow.own_changes({7: (LOOK, WAIT), 8: at("05:00:00")},
                             {7: at("08:05:01", "ops-wait", "prio:bounce"), 8: at("08:05:01")}, "/r/airuleset")
        self.assertEqual(got, set())

    def test_two_own_changes_each_in_its_own_span(self):
        self.transcript(call("gh issue edit 8 --add-label x", start="06:00:00", end="06:00:01"), call("gh issue edit 7 --title x"))
        self.github(7, *at("08:05:01"))
        self.github(8, *at("06:00:01", "ops-wait", "x"))
        got = ow.own_changes({7: (LOOK, WAIT), 8: at("05:00:00")},
                             {7: at("08:05:01"), 8: at("06:00:01", "ops-wait", "x")}, "/r/airuleset")
        self.assertEqual(got, {7, 8})


class TestWhoseTicketItIs(Base):
    def test_the_same_number_in_another_repository_wakes(self):
        self.left()
        for command, cwd in (("gh issue close 7 -R zbynekdrlik/other", HOME), ("gh issue close 7 -Rzbynekdrlik/other", HOME),
                             ("gh issue close https://github.com/zbynekdrlik/other/issues/7", HOME),
                             ("cd %s && gh issue close 7" % OTHER, HOME), ("cd $D && gh issue close 7", HOME),
                             ("(cd ../dstack && gh issue close 7 --reason completed)", HOME),
                             ("{ cd ../dstack; gh issue close 7; }", HOME), ("if cd ../dstack; then :; fi; gh issue close 7", HOME),
                             ("x=$(cd ../dstack; gh issue close 7 ; )", HOME), ("pushd ../dstack; cd %s; gh issue close 7" % HOME, HOME),
                             ("pushd ../dstack; gh issue close 7", HOME), ("export GH_REPO=a/b; gh issue close 7", HOME),
                             ("gh issue close 7", OTHER), ("gh issue close 7", None)):
            with self.subTest(command=command, cwd=cwd):
                self.transcript(call(command, cwd=cwd))
                self.assertFalse(self.own(None))
        self.transcript(call("(cd ../dstack; gh issue close 7 -R ZbynekDrlik/airuleset; true)"))
        self.assertTrue(self.own(None))

    def test_words_about_a_command_are_no_command(self):
        self.left()
        for command in ("echo gh issue close 7", "git commit -m 'gh issue close 7'", "ssh box 'gh issue close 7'",
                        "for n in 7; do gh issue close $n; done", "cat > x.md <<'EOF'\ngh issue close 7\nEOF",
                        "cat <<'EOF' > x.md\ngh issue close 7\nEOF", "cat > x.md <<\\EOF\ngh issue close 7\nEOF",
                        "# later; gh issue close 7", "true # later; gh issue close 7",
                        "git commit -m \"fix\n#1522 done\"\ngh issue comment 9 --body \"Plan:\ngh issue close 7\nend\"",
                        "gh issue comment 9 --body \"Next \\\"release\\\" step:\ngh issue close 7\nend\"",
                        "true # don't\ngh issue comment 9 --body 'Plan:\ngh issue close 7\nend'"):
            with self.subTest(command=command):
                self.transcript(call(command))
                self.assertFalse(self.own(None))

    def test_a_subagent_in_the_same_file_is_not_this_session(self):
        self.left()
        self.transcript([dict(e, isSidechain=True) for e in call("gh issue close 7")])
        self.assertFalse(self.own(None))


class TestUnsureWakes(Base):
    def setUp(self):
        super().setUp()
        self.comments = {7: [comment(501)]}
        self.post = call("gh issue comment 7 --body-file b.md", url(501))
        self.new = at("08:05:01")

    def test_no_transcript_no_session_id_or_a_failed_read(self):
        self.assertFalse(self.own(self.new))
        self.transcript(self.post)
        self.assertTrue(self.own(self.new))
        with unittest.mock.patch.dict(os.environ):
            del os.environ["CLAUDE_CODE_SESSION_ID"]
            self.assertFalse(self.own(self.new))
        self.rc = 1
        self.assertFalse(self.own(self.new))
        self.assertIn("own writes unreadable (ValueError: graphql: boom)", self.err.getvalue())

    def test_an_answer_nobody_can_parse_is_logged(self):
        self.transcript(self.post)
        for answer, name in (([{"id": 501}], "KeyError"), ([None], "TypeError")):
            self.comments = {7: answer}
            self.assertFalse(self.own(self.new))
            self.assertIn("own writes unreadable (" + name, self.err.getvalue())

    def test_odd_entries_do_no_harm(self):
        odd = {"type": "x", "timestamp": DAY % "08:04:00", "message": "gh issue"}
        self.transcript(odd, dict(odd, timestamp=None), dict(odd, message={"content": ["gh issue", {"type": "tool_result"}]}),
                        "gh issue", dict(odd, message={"content": [{"type": "tool_use", "name": "Bash", "input": None}]}),
                        self.post, head='{"half gh issue\n["gh issue"]\n', tail='{"type": "user", "gh issue')
        self.assertTrue(self.own(self.new))

    def test_only_the_end_of_a_big_transcript_is_read(self):
        self.transcript(self.post, *[call("gh issue view 9", "filler " * 40) for _ in range(20)])
        with unittest.mock.patch.object(ow, "TAIL_BYTES", 4000):
            self.assertFalse(self.own(self.new))
        self.assertTrue(self.own(self.new))

    def test_a_ticket_that_came_in_or_very_many_changes_wake_without_a_read(self):
        self.transcript(self.post)
        self.assertEqual(ow.own_changes({}, {7: self.new}, "/r/airuleset"), set())
        many = range(1, ow.MAX_CHANGED + 2)
        self.assertEqual(ow.own_changes({n: (LOOK, WAIT) for n in many}, {n: self.new for n in many}, "/r/airuleset"), set())
        self.assertEqual(self.asked, [])


class TestTheWaiter(unittest.TestCase):
    A, B, C = ({7: row(7, t), 8: row(8, u)} for t, u in (("T1", "T1"), ("T2", "T1"), ("T2", "T2")))

    def run_wait(self, polls, own):
        clock, asked, err, kept = Clock(), [], io.StringIO(), []

        def own_fn(old, new):
            asked.append((old, new, list(kept)))
            return own
        with redirect_stderr(err):
            verdict, lines, stats = sw.wait_for_change(
                ScriptedFetch([(p, None) for p in polls]), 300, 3600, now_fn=clock.now, sleep_fn=clock.sleep,
                backoff_fn=lambda: 0, own_fn=own_fn, record_fn=kept.append)
        self.assertEqual(kept[-1], sw.fingerprint(polls[-1]))
        return verdict, lines, stats["polls"], asked, err.getvalue()

    def test_an_own_change_keeps_it_waiting_for_the_next_one(self):
        verdict, lines, polls, asked, err = self.run_wait([self.A, self.B, self.B, self.C], {7})
        self.assertEqual((verdict, lines, polls), ("changed", ["#8 updated (new activity)"], 4))
        self.assertIn("own change of #7, still waiting", err)
        # the second question starts from the state after the own change
        self.assertEqual(asked[1][0], sw.fingerprint(self.B))
        # and a waiter killed over a question has not yet kept what it asked about
        self.assertNotIn(sw.fingerprint(self.C), asked[1][2])

    def test_a_foreign_change_beside_an_own_one_wakes_and_is_the_only_one_named(self):
        verdict, lines, polls, _asked, _err = self.run_wait([self.A, self.C], {7})
        self.assertEqual((verdict, lines, polls), ("changed", ["#8 updated (new activity)"], 2))

    def test_an_own_change_keeps_it_waiting_only_while_the_box_is_idle(self):
        # an answered question goes back into I, a closed blocker frees what waited for it
        old, new, idle = {1: ("T1", ()), 2: ("T1", ())}, {1: ("T2", ()), 2: ("T1", ())}, {"count": 0, "U": 1, "W": 2, "M": 0}

        def ask(new=new, max_s=21600):
            with redirect_stderr(io.StringIO()) as err:
                got = sw.own_and_idle(old, new, "/r", True, max_s)
            return got, err.getvalue()
        with unittest.mock.patch.object(ow, "own_changes", return_value={1}) as own, \
                unittest.mock.patch.object(sw, "_default_backoff", return_value=0) as backoff, \
                unittest.mock.patch.object(sw, "explained", return_value=([], idle)) as told, \
                unittest.mock.patch.object(sw, "idle_gate", return_value=([], [])) as gate:
            self.assertEqual(ask(), ({1}, ""))
            own.assert_called_once_with(old, new, "/r")
            gate.assert_called_once_with("/r", core=True)
            for work in ((["9\tanswered"], []), ([], ["9\tbounce"])):
                gate.return_value = work
                self.assertEqual(ask()[0], set())
            gate.return_value = ([], [])
            told.return_value = (None, None)            # unreadable is not idle here
            self.assertEqual(ask()[0], set())
            told.return_value = ([], dict(idle, P=1))   # a PR in CI is looked at after 15 minutes
            self.assertEqual(ask()[0], set())
            self.assertEqual(ask(max_s=sw.IN_CI_MAX_S)[0], {1})
            told.return_value = ([], idle)
            backoff.return_value = 60
            self.assertEqual(ask()[0], set())
            backoff.return_value = 0
            gate.side_effect = TimeoutError("120 s")
            self.assertEqual(ask(), (set(), "stream-wait: own change not checked (TimeoutError: 120 s)\n"))
            gate.reset_mock()
            self.assertEqual(ask(new={1: ("T2", ()), 2: ("T2", ())})[0], {1})       # somebody else's change ends it anyway
            gate.assert_not_called()

    def test_the_command_asks_it(self):
        with tempfile.TemporaryDirectory() as tmp, \
                unittest.mock.patch.object(sw, "STATE_DIR", tmp), \
                unittest.mock.patch.object(sw, "_repo_root", return_value="/r"), \
                unittest.mock.patch.object(sw, "is_core", return_value=True), \
                unittest.mock.patch.object(sw, "in_flight", return_value=(None, [])), \
                unittest.mock.patch.object(sw, "idle_gate", return_value=([], [])), \
                unittest.mock.patch.object(sw, "review", return_value=[]), \
                unittest.mock.patch.object(sw, "own_and_idle", return_value={1}) as ask, \
                unittest.mock.patch.object(sw, "wait_for_change", return_value=("heartbeat", [], {"polls": 1, "errors": 0, "holds": 0})) as wait, \
                unittest.mock.patch("sys.stdout", io.StringIO()):
            self.assertEqual(sw.run(unittest.mock.Mock(interval=300, max=60, left=False, track=None)), 0)
            self.assertEqual(wait.call_args.kwargs["own_fn"]("o", "n"), {1})
        ask.assert_called_once_with("o", "n", "/r", True, 60)


if __name__ == "__main__":
    unittest.main()
