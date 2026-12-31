"""#1522: a project account's autopilot holds until I, U and W are all 0. With
only U and W left it keeps ONE background `stream-wait`, which refuses to wait
while a W ticket is owed a push or waits on a ticket that is already closed.
"""
import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import airuleset  # noqa: E402
import cli_quals  # noqa: E402
import cli_quals_cmd  # noqa: E402
import cli_stream_wait as sw  # noqa: E402
import notify  # noqa: E402
import question_attribution  # noqa: E402

W = "%d\t2026-12-01T10:00:00Z\timplement\t%s\t%s"
LIST = "# columns: number  created  action  title"


class _Core(unittest.TestCase):
    """A full-authority box; `self.out` = {flag: printed text} of core-quals."""

    def setUp(self):
        self.out = {"list_dispatchable": "", "ops_wait": "",
                    "explain": "# explain: I=0 M=0 U=0 W=0 gk=0 count=0"}
        self.refs, self.waits, self.refreshed, self.looks = {}, [], [], set()

        def core(args):
            text = self.out[next(k for k in self.out if getattr(args, k, False))]
            if text is None:
                raise SystemExit(1)
            print(text)

        def wait(fetch, interval, max_s, **kw):
            self.waits.append((interval, max_s))
            return "heartbeat", [], {"polls": 1, "errors": 0, "holds": 0}
        for target, name, value in (
                (airuleset, "resolve_authority", lambda **k: "full"),
                (airuleset, "_repo_root", lambda: "/r"),
                (cli_quals_cmd, "cmd_core_quals", core),
                (sw, "closed_blockers", lambda numbers, root: dict(self.refs)),
                (sw, "looks_due", lambda numbers, root: set(self.looks)),
                (sw, "review", lambda root, core: []),               # tests/test_wait_review_1522.py
                (sw, "wait_for_change", wait), (sw, "_refresh_facts", self.refreshed.append), (sw, "_default_backoff", lambda: 0),
                (sw, "close_owed_rows", mock.Mock(side_effect=AssertionError("a stream's job")))):
            p = mock.patch.object(target, name, value)
            p.start()
            self.addCleanup(p.stop)

    def _run(self, **kw):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = sw.run(SimpleNamespace(**dict({"interval": 300, "max": None, "left": False}, **kw)))
        return rc, out.getvalue() + err.getvalue()


class Waiting(_Core):
    def test_only_u_and_w_left_waits_up_to_six_hours(self):
        self.out["ops_wait"] = W % (7, "ops-wait", "vendor reply")
        rc, _text = self._run()
        self.assertEqual((rc, self.waits), (0, [(300, 6 * 3600)]))

    def test_work_in_i_refuses(self):
        self.out["list_dispatchable"] = "5\tfix the thing"
        rc, text = self._run()
        self.assertEqual((rc, self.waits), (3, []))
        self.assertIn("#5 fix the thing", text)

    def test_a_push_that_is_due_refuses_and_says_what_counts(self):
        self.out["ops_wait"] = "\n".join((W % (7, "ops-wait stale!", "vendor reply"),
                                          W % (8, "ops-wait no-target!", "fresh"),
                                          "# W-summary: total=2"))
        rc, text = self._run()
        self.assertEqual((rc, self.waits), (3, []))
        self.assertIn("#7 vendor reply", text)
        self.assertNotIn("#8", text)
        self.assertIn("still waiting", text)          # is named as not a push

    def test_a_dated_wait_nobody_looked_at_refuses_and_asks_for_a_look_only(self):
        """25.12.2026: of 17 dated waits three had ended one to three days before, and
        nobody had looked, because the date freed them from it (owner 22.12.: daily)."""
        self.out["ops_wait"] = "\n".join((W % (7, "ops-wait", "event of 27.12."), W % (8, "ops-wait", "fresh")))
        self.looks = {7}
        rc, text = self._run()
        self.assertEqual((rc, self.waits), (3, []))
        line = [ln for ln in text.splitlines() if "#7" in ln][0]
        self.assertIn("look", line)
        self.assertIn("nobody has to be asked", line)
        self.assertNotIn("push", line)
        self.assertNotIn("#8", text)

    def test_a_look_never_breaks_the_silence_after_a_last_reminder(self):
        """A cited comment inside the tacit window would end the window (review)."""
        self.looks = {7}
        self.out["ops_wait"] = W % (7, "acceptance tacit-wait", "sent draft")
        self.assertEqual(self._run()[0], 0)
        self.out["ops_wait"] = W % (7, "acceptance tacit-close?", "sent draft")
        rc, text = self._run()
        self.assertEqual(rc, 3)
        self.assertNotIn("look", text)

    def test_a_closed_blocker_says_what_clears_it(self):
        self.out["ops_wait"] = W % (7, "ops-wait", "the hub")
        self.refs = {7: ["zbynekdrlik/fohmixer#317"]}
        rc, text = self._run()
        self.assertEqual(rc, 3)
        self.assertIn("zbynekdrlik/fohmixer#317", text)
        self.assertIn("without that number", text)
        self.assertIn("<third party, not a session> — <event> — <check>", text)   # another line is passed over

    def test_an_unanswered_acceptance_refuses_an_old_ticket_alone_does_not(self):
        """`converge!` goes by the ticket's age: a push never clears it, so it is no debt
        (fleet-backup#42 was parked for a few hours and would refuse forever, review)."""
        self.out["ops_wait"] = W % (7, "acceptance tacit-close?", "vendor reply")
        rc, text = self._run()
        self.assertEqual((rc, self.waits), (3, []))
        self.assertIn("close it", text)
        self.out["ops_wait"] = W % (7, "ops-wait converge!", "vendor reply")
        self.assertEqual(self._run()[0], 0)

    def test_a_release_that_is_out_adds_to_a_due_push_only(self):
        """odoo-erp#9632 waits for tonight's window: main had the version since morning and no
        push cleared `unpark?`, so the waiter refused all day (review)."""
        self.out["ops_wait"] = W % (7, "ops-wait unpark?", "live on PROD")
        self.assertEqual(self._run()[0], 0)
        self.out["ops_wait"] = W % (7, "ops-wait stale! unpark?", "live on PROD")
        rc, text = self._run()
        self.assertEqual(rc, 3)
        self.assertIn("read PROD", text)

    def test_a_pr_in_ci_is_named_and_looked_at_soon(self):
        """The end of a CI run changes no ticket, so the waiter would sleep six hours (review)."""
        self.out["explain"] = "8\tP\tits PR is open\tThe fix\n# explain: I=0 M=0 U=0 W=0 gk=0 P=1 count=0"
        rc, text = self._run()
        self.assertEqual((rc, self.waits), (0, [(300, 900)]))
        self.assertIn("#8 The fix", text)
        self.out["explain"] = "8\tM\tmerged\tThe fix\n# explain: I=0 M=1 U=0 W=0 gk=0 count=0"
        self.assertEqual((self._run()[0], self.waits[-1]), (0, (300, 3600)))

    def test_facts_are_read_again_before_a_labelled_ticket_refuses(self):
        """A ticket dated a minute ago was refused with "it waits 11 days" (review)."""
        row = "5\tI\tops-wait: it waits 11 days\tWebterm\n# explain: I=1 M=0 U=0 W=0 gk=0 count=1"
        self.out.update(list_dispatchable="5\tWebterm", explain=row)

        def refresh(root):
            self.refreshed.append(root)
            self.out.update(list_dispatchable="", explain="# explain: I=0 M=0 U=0 W=1 gk=0 count=0")
        with mock.patch.object(sw, "_refresh_facts", refresh):
            self.assertEqual(self._run()[0], 0)
        self.assertEqual(self.refreshed, ["/r"])

    def test_the_refusal_says_why_a_labelled_ticket_is_work_again(self):
        """Without the reason the natural reaction is one more comment (review)."""
        self.out["list_dispatchable"] = "5\tWebterm\n6\tfix the thing"
        self.out["explain"] = ("5\tI\tops-wait: it waits 9 days\tWebterm\n6\tI\tno parking label: workable\tfix"
                               "\n7\tC\tlive\tClose me\n# explain: I=2 M=0 U=0 W=0 gk=0 C=1 count=3")
        rc, text = self._run()
        self.assertEqual(rc, 3)
        self.assertIn("#5 Webterm (ops-wait: it waits 9 days)", text)
        self.assertIn("#6 fix the thing\n", text)
        self.assertIn("#7 Close me (live)", text)          # an owed close-out is work too

    def test_a_gatekeeper_window_looks_every_hour(self):
        """Its early reviews are due within an hour of a push and no ticket changes then."""
        with mock.patch.object(sw, "window_role", lambda: "review"):
            self.assertEqual(self._run()[0], 0)
        self.assertEqual(self.waits, [(300, 3600)])

    def test_a_blocker_that_is_already_closed_refuses(self):
        self.out["ops_wait"] = W % (7, "ops-wait", "vendor reply")
        self.refs = {7: ["camera-box#1567"]}
        rc, text = self._run()
        self.assertEqual((rc, self.waits), (3, []))
        self.assertIn("camera-box#1567", text)

    def test_unreadable_lists_wait_anyway(self):
        self.out = dict.fromkeys(self.out)
        self.assertEqual(self._run()[0], 0)
        self.assertEqual(len(self.waits), 1)


class Left(_Core):
    """One read of all buckets: three lists read one after another once lost a ticket that
    moved from W to I in between (review)."""

    def _left(self, totals, rows=""):
        self.out["explain"] = rows + "# explain: " + totals
        return self._run(left=True)

    def test_the_three_numbers(self):
        self.assertEqual(self._left("I=3 M=0 U=2 W=1 gk=0 C=1 count=4"), (0, "I=4 U=2 W=1\n"))
        self.assertEqual(self.waits, [])

    def test_all_empty(self):
        self.assertEqual(self._left("I=0 M=0 U=0 W=0 gk=0 count=0"), (0, "I=0 U=0 W=0\n"))

    def test_a_pr_in_ci_or_not_yet_live_is_not_the_end(self):
        """The branch check can still show the run before it."""
        self.assertEqual(self._left("I=0 M=2 U=0 W=0 gk=0 P=1 count=0"), (0, "I=0 U=0 W=0 P=1 M=2\n"))

    def test_a_question_without_a_ticket_is_named(self):
        """Only its own line tells the loop which old question keeps U above 0."""
        rc, text = self._left("I=0 M=0 U=1 W=0 gk=0 count=0",
                              "-\tU\tticketless question ping, no ticket to label (#512)\tdelete the old box?\n")
        self.assertEqual(rc, 0)
        self.assertIn("I=0 U=1 W=0\n", text)
        self.assertIn("delete the old box?", text)

    def test_a_failed_read_is_never_a_zero(self):
        for bad in (None, "", "unmeasurable:meta", "# explain: I=0 U=0"):
            self.out["explain"] = bad
            rc, text = self._run(left=True)
            self.assertEqual(rc, 1, bad)
            self.assertNotIn("=0", text)


class Track(_Core):
    """A question asked in the chat and kept on a ticket counted twice: once by the ticket's
    label, once as a question without a ticket."""

    ASKED = {"q1": {"cwd": "/r/.claude/worktrees/w", "session": "s", "question": "Otázka — projekt intercom: kto smie dnu?"},
             "q2": {"cwd": "/r", "session": "s", "question": "Otázka — projekt dstack: prepojiť?"},
             "q3": {"cwd": "/other", "session": "s", "question": "projekt intercom inde"},
             "q4": {"cwd": "/r", "session": "notice:x", "question": "oznam o intercom"}}

    def _track(self, number, words, labels=("needs-decision",)):
        path = self.enterContext(tempfile.TemporaryDirectory()) + "/q.json"
        with open(path, "w") as f:
            json.dump(self.ASKED, f)
        with mock.patch.object(notify, "_questions_path", lambda: path), \
                mock.patch.object(sw, "open_labels", lambda n, root: labels and [{"name": x} for x in labels]):
            rc, text = self._run(track=[number, words])
        saved = notify.load_questions(path)
        return rc, text, {} if saved == self.ASKED else saved

    def test_the_question_counts_with_its_ticket_from_then_on(self):
        rc, _text, saved = self._track("1372", "projekt intercom")
        self.assertEqual(rc, 0)
        self.assertEqual(question_attribution.attribute(saved["q1"], question_attribution.QuestionCover({1372}, {1372})),
                         (question_attribution.TRACKED, frozenset({1372})))
        self.assertEqual({k: v for k, v in saved.items() if k != "q1"}, {k: v for k, v in self.ASKED.items() if k != "q1"})

    def test_words_that_fit_none_or_several_change_nothing(self):
        for words in ("projekt neexistuje", "Otázka", ""):
            rc, text, saved = self._track("1372", words)
            self.assertEqual((rc, saved), (2, {}), words)
            self.assertIn("exactly one", text)

    def test_a_ticket_that_does_not_wait_for_the_owner_would_hide_the_question(self):
        for labels in (None, (), ("ops-wait",)):
            rc, text, saved = self._track("1372", "projekt intercom", labels)
            self.assertEqual((rc, saved), (2, {}), labels)
            self.assertIn("#1372", text)

    def test_left_names_the_command(self):
        self.out["explain"] = "-\tU\tticketless question ping\tprojekt intercom\n# explain: I=0 M=0 U=1 W=0 gk=0 count=0"
        self.assertIn("stream-wait --track", self._run(left=True)[1])


class WindowRole(_Core):
    def test_a_gatekeeper_window_counts_its_own_tickets(self):
        seen = []
        with mock.patch.object(sw, "window_role", lambda: "infra"), \
                mock.patch.object(cli_quals_cmd, "cmd_core_quals",
                                  lambda args: seen.append(args.role) or print("# explain: I=0 M=0 U=0 W=0 count=0")):
            self._run(left=True)
        self.assertEqual(set(seen), {"infra"})


class Blockers(unittest.TestCase):
    ROWS = [{"number": 7, "comments": [
        {"createdAt": "2026-12-01T00:00:00Z", "body": "Waiting-on: dstack — dstack#1 — its ticket"},
        {"createdAt": "2026-12-09T00:00:00Z",
         "body": "Waiting-on: camera-box — zbynekdrlik/camera-box#1567 is done, see #7 — its ticket"}]},
        {"number": 8, "comments": [{"createdAt": "2026-12-09T00:00:00Z", "body":
                                    "Waiting-on: obs — obs#1 and dstack#2 — their tickets"}]},
        {"number": 9, "comments": [{"createdAt": "2026-12-09T00:00:00Z", "body": "Waiting-on: Marcel — calls — phone"}]}]

    def test_the_newest_line_names_the_blockers(self):
        self.assertEqual(sw.named_blockers(self.ROWS, "zbynekdrlik/vstack"),
                         {7: [("zbynekdrlik/camera-box", 1567)],
                          8: [("zbynekdrlik/obs", 1), ("zbynekdrlik/dstack", 2)]})

    def test_only_when_every_blocker_is_closed(self):
        states = {("zbynekdrlik/camera-box", 1567): "CLOSED", ("zbynekdrlik/obs", 1): "CLOSED",
                  ("zbynekdrlik/dstack", 2): "OPEN"}
        named = sw.named_blockers(self.ROWS, "zbynekdrlik/vstack")
        self.assertEqual(sw.all_closed(named, states), {7: ["zbynekdrlik/camera-box#1567"]})
        self.assertEqual(sw.all_closed(named, {}), {})          # not visible to this account
        merged = dict.fromkeys(states, "MERGED")                # merged is not yet live
        self.assertEqual(sw.all_closed(named, merged), {})

    def test_reads_the_newest_comments_and_a_date_hides_no_closed_blocker(self):
        """`gh issue list --json comments` returns the OLDEST 100 (review: odoo-erp 9258)."""
        def waits_of(_quals, _root, waits):
            line = "Waiting-on: camera-box — camera-box#1567 — its ticket"
            for n, extra in ((7, ""), (8, "\nOps-wait-target: service by 2099-01-01")):
                waits[n] = ([{"createdAt": "2026-12-09T00:00:00Z", "body": line + extra}], None, True)
        asked = []

        def run(cmd, *a, **k):
            asked.append(cmd[-1])
            return 0, json.dumps({"data": {"r0": {"issueOrPullRequest": {"state": "CLOSED"}}}}), ""
        with mock.patch("cli_quals._ops_wait_prefetch_comments", waits_of), \
                mock.patch.object(sw, "_own_quals", lambda root: ["q"]), \
                mock.patch("gates.ghread.canonical_slug", lambda root: "zbynekdrlik/vstack"), \
                mock.patch("gates.ghread._run", run):
            self.assertEqual(sw.closed_blockers({7, 8, 9}, "/r"),
                             dict.fromkeys((7, 8), ["zbynekdrlik/camera-box#1567"]))
        self.assertEqual(len(asked), 1)


class Looks(unittest.TestCase):
    """`looks_due`: the dated waits without a word of ours for a day."""

    def due(self, *comments, login="me", now="2026-12-25T12:00:00Z"):
        def waits_of(_quals, _root, waits):
            waits[7] = ([{"createdAt": at, "author": {"login": who}, "body": body}
                         for at, who, body in comments], None, False)
        with mock.patch("cli_quals._ops_wait_prefetch_comments", waits_of), \
                mock.patch.object(sw, "_own_quals", lambda root: ["q"]), \
                mock.patch.object(airuleset, "_stream_self_login", lambda: login), \
                mock.patch.object(sw.time, "time", lambda: cli_quals._parse_iso_ts(now)):
            return sw.looks_due({7}, "/r")

    WAIT = "Waiting-on: camera-box — the service is over — the calendar\nOps-wait-target: service by 2026-12-28"

    def test_a_day_without_a_look_is_due_on_a_weekend_too(self):
        self.assertEqual(self.due(("2026-12-24T11:00:00Z", "me", self.WAIT)), {7})
        self.assertEqual(self.due(("2026-12-24T13:00:00Z", "me", self.WAIT)), set())
        self.assertEqual(self.due(("2026-12-25T11:00:00Z", "me", self.WAIT), now="2026-12-26T12:00:00Z"), {7})

    def test_a_plain_look_without_a_link_clears_it(self):
        self.assertEqual(self.due(("2026-12-22T11:00:00Z", "me", self.WAIT),
                                  ("2026-12-25T09:00:00Z", "me", "Looked: still switched off.")), set())

    def test_a_word_of_somebody_else_is_no_look_of_ours(self):
        old = ("2026-12-22T11:00:00Z", "me", self.WAIT)
        other = ("2026-12-25T09:00:00Z", "peer", "it is live")
        self.assertEqual(self.due(old, other), {7})
        self.assertEqual(self.due(old, other, login=None), set())     # who we are is unknown: no refusal

    def test_a_wait_without_a_date_ahead_is_the_push_of_the_tag(self):
        self.assertEqual(self.due(("2026-12-22T11:00:00Z", "me", "Waiting-on: vendor — reply — mail")), set())
        passed = self.WAIT.replace("2026-12-28", "2026-12-24")
        self.assertEqual(self.due(("2026-12-22T11:00:00Z", "me", passed)), set())

    def test_an_unreadable_list_never_refuses(self):
        def broken(*_a, **_k):
            raise OSError("no gh")
        with mock.patch("cli_quals._ops_wait_prefetch_comments", broken), \
                mock.patch.object(sw, "_own_quals", lambda root: ["q"]), redirect_stderr(io.StringIO()):
            self.assertEqual(sw.looks_due({7}, "/r"), set())
        self.assertEqual(sw.looks_due(set(), "/r"), set())


if __name__ == "__main__":
    unittest.main()
