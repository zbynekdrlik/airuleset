"""#1522, second round: a wait has to be justified, not only looked at.

Owner, 28.12.2026: "ved keby sa to apon raz za 3dni preslo samo ci cez nudge alebo cez
goal, no to ze to ostava furt na mna a kazdy projekt hnije je zle!!!" In eight days the
owner asked 17 sessions by hand whether their waiting tickets can move, and most could:
each had a date ahead that the project had set itself, and the daily look asked only
whether that event had come. So three days after the label, or after the last
`Must-wait:` line, a ticket counts in I until somebody has asked whether it waits at all.
And `autopilot-skip` stays only with the owner's word on the ticket."""
import json
import sys
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import cli_deferred_return as skips  # noqa: E402
import cli_quals  # noqa: E402
import cli_stream_wait as waiter  # noqa: E402
import cli_ticket_state as state  # noqa: E402
from gates import opswait  # noqa: E402
from watchdog import close_released_job, triage_notice  # noqa: E402

DAY = 86400
NOW = 1798452000.0                                    # 2026-12-28T10:00:00Z
DATED = {"waiting_on": NOW - 3600, "own_target": "2026-12-31", "own_target_ts": NOW - 3600, "wait_targets": 1}
ASK = "whether it has to wait"


def _ages(**kw):
    return dict(DATED, **kw)


def _c(iso, body, login="me-bot"):
    return {"createdAt": iso, "author": {"login": login}, "body": body}


class TestThreeDays(unittest.TestCase):

    def test_a_date_ahead_and_a_fresh_line_do_not_spare_the_question(self):
        self.assertIn(ASK, opswait.unbacked_reason(_ages(wait_since=NOW - 3 * DAY - 1), NOW))
        self.assertIn("5 days", opswait.unbacked_reason(_ages(wait_since=NOW - 5 * DAY), NOW))

    def test_the_first_three_days_are_free(self):
        self.assertEqual(opswait.unbacked_reason(_ages(wait_since=NOW - 3 * DAY), NOW), "")

    def test_the_answer_counts_for_three_days(self):
        old = NOW - 20 * DAY
        self.assertEqual(opswait.unbacked_reason(_ages(wait_since=old, must_wait=NOW - 3 * DAY), NOW), "")
        self.assertIn(ASK, opswait.unbacked_reason(_ages(wait_since=old, must_wait=NOW - 3 * DAY - 1), NOW))

    def test_an_answer_from_an_earlier_wait_is_older_than_this_one(self):
        ages = _ages(wait_since=NOW - 1 * DAY, must_wait=NOW - 40 * DAY)
        self.assertEqual(opswait.unbacked_reason(ages, NOW), "")

    def test_a_wait_without_a_date_is_asked_the_same_way_however_long_it_lasts(self):
        """There was a second rule beside it: seven days without a date and it was over. An honest
        wait without a date could then not be kept, and a date had to be made up."""
        ages = {"waiting_on": NOW - 3600, "wait_since": NOW - 4 * DAY}
        self.assertIn(ASK, opswait.unbacked_reason(ages, NOW))
        for days in (8, 80):
            ages = {"waiting_on": NOW - 9 * DAY, "wait_since": NOW - days * DAY, "must_wait": NOW - 3600}
            self.assertEqual(opswait.unbacked_reason(ages, NOW), "")
        ages["must_wait"] = NOW - 4 * DAY
        ages["waiting_on"] = NOW - 3600
        self.assertIn("in W for 80 days", opswait.unbacked_reason(ages, NOW))

    def test_a_passed_date_is_named_before_the_question(self):
        self.assertIn("has passed", opswait.unbacked_reason(_ages(wait_since=NOW - 9 * DAY, own_target="2026-12-27"), NOW))

    def test_of_a_long_thread_only_what_is_proven(self):
        ages = {"waiting_on": None, "partial": True, "label_since": NOW - 30 * DAY, "wait_since": NOW - 30 * DAY}
        # the comments read go back four days, so an answer of the last three would be among them
        self.assertIn(ASK, opswait.unbacked_reason(dict(ages, read_from=NOW - 4 * DAY), NOW))
        self.assertIsNone(opswait.unbacked_reason(dict(ages, read_from=NOW - 2 * DAY), NOW))
        self.assertEqual(opswait.unbacked_reason(_ages(partial=True, wait_since=NOW - 30 * DAY, read_from=NOW - 2 * DAY), NOW), "")

    def test_an_unknown_begin_asks_nothing(self):
        self.assertEqual(opswait.unbacked_reason(dict(DATED), NOW), "")


class TestTheLine(unittest.TestCase):

    def _ages(self, *bodies):
        rows = [_c("2026-12-2%dT08:00:00Z" % i, b) for i, b in enumerate(bodies, 1)]
        return cli_quals._ages_from_comments(rows, "me-bot")

    def _must(self, *bodies):
        return self._ages(*bodies)["must_wait"]

    def test_the_newest_line_counts(self):
        line = "Look of today.\n\nMust-wait: the picture on a real phone — the crew brings one on Thursday"
        self.assertEqual(self._must(line, "nothing", "- **Must-wait:** the iPad - only the hall has one", "later"),
                         cli_quals._parse_iso_ts("2026-12-23T08:00:00Z"))

    def test_the_ways_sessions_write_it(self):
        for body in ("`Must-wait: the iPad — only the hall has one`", "Must-wait: the iPad, because only the hall has one",
                     "Must-wait (28.12.): the iPad — only the hall has one", "**Must-wait**: iPad — len v sále",
                     "- `Must-wait:` line 3 – Yamaha has not answered case 4411",
                     "The look of today is above (#68). Must-wait: the services until 17.1. — the hall gives no other day",   # wall-songs#1
                     "1. Must-wait: the iPad — only the hall has one", "- [ ] Must-wait: the iPad — only the hall has one",
                     "### Must-wait: the iPad — only the hall has one",
                     # the owner named, and still not the one who is waited for
                     "Must-wait: its account — the move runs on 28.12. (zbynekdrlik/airuleset#1187, that replaced #1184)",      # camera-box#1705
                     "Must-wait: the till — the owner decided on 23.12. that shops switch first; Webglobe has not moved the domain",
                     "Must-wait: the domain — the owner of the domain (Webglobe) has not replied to the mail of 27.12.",
                     "Must-wait: the shop — https://github.com/zbynekdrlik/devbridge/issues/9 waits for the courier, no parcel yet"):
            with self.subTest(body=body):
                self.assertIsNotNone(self._must(body))

    def test_what_is_no_answer(self):
        for body in ("Must-wait: yes", "Must-wait: <what is left> — <who outside us holds it, what you saw today>", "Must-wait:",
                     "> Must-wait: the iPad — only the hall has one", "```\nMust-wait: the iPad — only the hall has one\n```",
                     "Must-wait: the iPad —", "It must wait: the iPad — only the hall has one",
                     "> He wrote. Must-wait: the iPad — only the hall has one",
                     "The line `Must-wait: the iPad — only the hall has one` is missing"):
            with self.subTest(body=body):
                self.assertIsNone(self._must(body))

    def test_a_line_that_does_not_count_says_why(self):
        for body, why in (("Must-wait: yes", "two parts"),
                          ("Must-wait: the colours — the owner has not answered yet", "needs-answer"),
                          ("Must-wait: farby — čaká na majiteľa, kým rozhodne", "needs-answer"),
                          ("Must-wait: farby — majiteľ ešte neodpovedal", "needs-answer"),
                          ("Must-wait: the picture — the owner has to test it", "needs-answer"),
                          ("Must-wait: the picture — owner", "needs-answer"),
                          ("Must-wait: the name — until the owner decides", "needs-answer"),
                          ("Must-wait: krok 3 — naše vlastné poradie", "order of our own"),
                          ("Must-wait: step 3 — our own order, step 2 comes first", "order of our own")):
            with self.subTest(body=body):
                ages = self._ages(body)
                self.assertIsNone(ages["must_wait"])
                self.assertIn(why, ages["must_note"])
                reason = opswait.unbacked_reason(dict(ages, **_ages(wait_since=NOW - 9 * DAY)), NOW)
                self.assertIn("does not count", reason)
                self.assertIn(why, reason)

    def test_the_same_words_again_are_no_new_look(self):
        line = "Must-wait: the firmware — Yamaha has not answered case 4411"
        ages = self._ages(line, "look", line.replace("Yamaha", "yamaha") + " ")
        self.assertEqual(ages["must_wait"], cli_quals._parse_iso_ts("2026-12-21T08:00:00Z"))
        self.assertIn("word for word", ages["must_note"])
        ages = self._ages(line, line, line + ", asked again on 28.12.")
        self.assertEqual((ages["must_wait"], ages["must_note"]), (cli_quals._parse_iso_ts("2026-12-23T08:00:00Z"), ""))

    def test_fences(self):
        for text, left in (("a\n```\nb\n```\nc", "a\nc"), ("a\n```sh\nb\n~~~\nc\n  ```  \nd", "a\nd"), ("a\n```\nb", "a\n```\nb"),
                           ("````\n```\nb\n````\nc", "c"), ("```\na\n```\nb\n```\nc\n```\nd", "b\nd"), ("a `b` c", "a `b` c"), (None, "")):
            with self.subTest(text=text):
                self.assertEqual(opswait.strip_fences(text), left)

    def test_any_login_may_answer(self):
        rows = [_c("2026-12-21T08:00:00Z", "Must-wait: the iPad — only the hall has one", "other-bot")]
        self.assertIsNotNone(cli_quals._ages_from_comments(rows, "me-bot")["must_wait"])

    def test_a_long_run_of_blanks_is_read_quickly(self):
        import time
        t = time.monotonic()
        self.assertIsNone(self._must("Must-wait: a" + " " * 60000 + "b"))
        self.assertEqual(opswait.line_problem("a" + " " * 60000 + "b"), "shape")
        self.assertIsNone(cli_quals._comment_ops_wait_target("Ops-wait-target: a" + " " * 60000 + "b"))
        fences = "".join("%s\n" % ("`" * (3 + i % 200)) for i in range(600)) + "~~~x\n" * 9000
        self.assertIsNone(self._must(fences))
        self.assertLess(time.monotonic() - t, 2)


class TestWhereItShows(unittest.TestCase):

    def test_the_ticket_counts_in_i_and_says_what_to_ask(self):
        reason = opswait.unbacked_reason(_ages(wait_since=NOW - 4 * DAY), NOW)
        row = {"number": 5, "labels": [{"name": "ops-wait"}]}
        bucket, why = state.classify(row, state.Facts(wait_unbacked=reason))
        self.assertEqual(bucket, "I")
        self.assertIn("ops-wait", why)                       # the waiter shows the reason of these rows only
        self.assertIn(ASK, why)
        self.assertNotIn("no third-party wait", why)

    def _refuse(self, *lines):
        out = StringIO()
        with redirect_stdout(out):
            self.assertEqual(waiter._refuse(list(lines), []), 3)
        return out.getvalue()

    def test_the_refusal_prints_the_questions_once_and_only_then(self):
        row = "%d\tPhone picture (ops-wait: %s)"
        due = opswait.unbacked_reason(_ages(wait_since=NOW - 4 * DAY), NOW)
        text = self._refuse(row % (5, due), row % (6, due))
        self.assertEqual(text.count(opswait.QUESTIONS), 1)
        self.assertNotIn(opswait.QUESTIONS, self._refuse("7\tplain work"))

    def test_the_questions_are_the_five_that_moved_the_tickets(self):
        for part in ("waits for nobody", "our own choice", "proven today", "owner decide it now", "another open ticket",
                     "One ticket at a time", "Must-wait: <what is left> — <who outside us holds it, what you saw today>"):
            self.assertIn(part, opswait.QUESTIONS)

    def test_the_nudge_asks_the_same_and_fits(self):
        text = triage_notice.notice_text([(1000 + n, "x") for n in range(60)], [(2000 + n, "y") for n in range(60)])
        self.assertLessEqual(len(text), triage_notice.NUDGE_MAX_CHARS)
        for part in ("does it have to wait at all", "Must-wait: ", "Waiting-on: ", "#1000", "#2000"):
            self.assertIn(part, text)


def _issue(n, *comments, body=""):
    return {"number": n, "title": "t%d" % n, "body": body, "labels": [{"name": "autopilot-skip"}],
            "comments": [{"body": c} for c in comments]}


class TestSkip(unittest.TestCase):

    WORDS = (   # live shapes, 28.12.2026
        "ROZHODNUTÉ (owner 1.10.2026, verbatim): \"zatial nech je skip\"",
        "**ROZHODNUTÉ (owner, 23.12.2026, 23:37, in the chat):** \"odlozit\" = the move is postponed, without a date.",
        "Owner, 16.12.2026 (verbatim): \"nechat odlozenu\". The ticket stays postponed.",
        "## ROZHODNUTÉ: ticket zostáva odložený (majiteľ, 2026-08-12)",
        "ROZHODNUTÉ (Zbyněk, david1 session, 2.11.2026): „odložiť\". Layer 1 stays on PROD",
        "**DECIDED (owner, 25.11.2026): the modes rework is skipped for now.**",
        "Parked (david3, 22.12.2026) per the owner's ruling of 3.12.: no design or code until then",
        "Labeled `autopilot-skip` at /autopilot 2026-08-02: not autopilot-workable now (user decision)",
        "PONECHÁVAM skip. Dôvod: upgrade platformy je veľký projekt, ktorý owner zámerne plánuje.",       # odoo-erp#787
        "ROZHODNUTÉ (owner): neriešiť teraz", "ROZHODNUTÉ (Marek, 2.12.): on hold until the new rig",
        "ROZHODNUTÉ (owner, 28.12.2026): skip, picked at the start of /autopilot (airuleset #1522)")
    NONE = (
        "",
        "Question to the owner (18.12.2026, after the validity check of all 25 `autopilot-skip` tickets): six stay skipped",
        "ROZHODNUTÉ (gatekeeper, 2026-08-16): camera-QR lane ODLOŽENÁ — netreba ho",
        "ROZHODNUTÉ (owner, 1.12.2026): build it with the new library",
        "Parked with `autopilot-skip`: needs a design first",
        "ROZHODNUTÉ (owner): take it out of `autopilot-skip`, do it today",
        "ROZHODNUTÉ (owner, 1.12.2026): build it. " + "x" * 500 + " The old part is deferred.",
        "ROZHODNUTÉ (owner, 1.12.2026): build it now, the old service will stop",
        "blocked on upstream, not autopilot-workable now")

    def _run(self, issues, apply=True):
        calls = []

        def gh(argv):
            calls.append(argv)
            return type("R", (), {"returncode": 0, "stdout": json.dumps(issues) if argv[1] == "list" else "", "stderr": ""})()
        lines = skips.run("o/r", apply=apply, gh_fn=gh, today="2026-12-28")
        return lines, [c for c in calls if c[1] != "list"]

    def test_the_owners_word_keeps_it(self):
        for i, text in enumerate(self.WORDS):
            with self.subTest(text=text[:40]):
                self.assertEqual(self._run([_issue(i, "first", text, "last")]), ([], []))
                self.assertEqual(self._run([_issue(i, body=text)]), ([], []))

    def test_a_date_far_ahead_needs_the_owners_word(self):
        far = "Deferred-until: 2028-12-31"
        self.assertIn("remove-label", str(self._run([_issue(1, far)])[1]))
        self.assertEqual(self._run([_issue(1, "ROZHODNUTÉ (owner, 1.12.): odložiť\n" + far)]), ([], []))

    def test_the_same_comment_comes_twice_at_most(self):
        for already, comments in ((0, 1), (1, 1), (2, 0), (5, 0)):
            _lines, calls = self._run([_issue(1, *[skips._BACK_TEXT] * already)])
            self.assertEqual([sum(c[1] == kind for c in calls) for kind in ("edit", "comment")], [1, comments], already)

    def test_a_long_thread_is_read_to_its_end(self):
        """`gh issue list` gives the first 100 comments: odoo-erp#10101 has 181 and its date is in the last."""
        first = _issue(7, *["c"] * 100)
        whole = dict(first, comments=[{"body": "c"}] * 180 + [{"body": "Deferred-until: 2027-01-07"}])

        def run(rc, today="2026-12-28"):
            calls = []

            def gh(argv):
                calls.append(argv[1])
                out = json.dumps([first] if argv[1] == "list" else whole)
                return type("R", (), {"returncode": rc if argv[1] == "view" else 0, "stdout": out, "stderr": ""})()
            return skips.run("o/r", apply=True, gh_fn=gh, today=today), calls
        self.assertEqual(run(0), ([], ["list", "view"]))
        self.assertIn("edit", run(0, "2027-01-08")[1])
        lines, calls = run(1)
        self.assertNotIn("edit", calls)
        self.assertIn("not read", lines[0])

    def test_gh_runs_with_the_login_of_the_account(self):
        import airuleset
        with mock.patch.object(airuleset, "_gh_env", return_value={"GH_TOKEN": "t"}), \
                mock.patch.object(skips.subprocess, "run") as run:
            skips._default_gh(["issue", "list"])
        self.assertEqual(run.call_args.kwargs["env"], {"GH_TOKEN": "t"})

    def test_a_date_ahead_keeps_it(self):
        self.assertEqual(self._run([_issue(1, "Deferred-until: 2027-01-07")]), ([], []))

    def test_without_it_the_label_goes_and_the_ticket_says_why(self):
        for i, text in enumerate(self.NONE):
            with self.subTest(text=text[:40]):
                lines, calls = self._run([_issue(i, text)])
                self.assertEqual([c for c in calls if c[1] == "edit"], [["issue", "edit", str(i), "-R", "o/r", "--remove-label", "autopilot-skip"]])
                body = [c for c in calls if c[1] == "comment"][0][-1]
                self.assertIn("ROZHODNUTÉ (owner", body)           # how to put it back when the owner did say so
                self.assertIn("#%d " % i, lines[0])
                self.assertFalse(skips.owner_skip(_issue(9, body)))   # our own comment is not the owner's word

    def test_a_dry_run_only_names_it(self):
        lines, calls = self._run([_issue(4)], apply=False)
        self.assertEqual((len(lines), calls), (1, []))

    def test_a_refused_label_change_leaves_no_comment(self):
        calls = []

        def gh(argv):
            calls.append(argv)
            return type("R", (), {"returncode": int(argv[1] == "edit"), "stdout": json.dumps([_issue(4)]) if argv[1] == "list" else "",
                                  "stderr": "HTTP 403"})()
        lines = skips.run("o/r", apply=True, gh_fn=gh, today="2026-12-28")
        self.assertIn("FAILED", lines[0])
        self.assertNotIn("comment", [c[1] for c in calls])


class TestJob(unittest.TestCase):

    def test_a_project_box_runs_the_return_and_closes_nothing(self):
        for box, argv in (("workstation", ["--skips", "--apply"]), ("controller", ["--skips", "--apply"]),
                          ("shared-stream", ["close-released", "--apply"]), ("gk", ["close-released", "--apply"])):
            with self.subTest(box=box), mock.patch.object(close_released_job, "_box_class", return_value=box), \
                    mock.patch("watchdog.disk_guard_escalation.running_under_pytest", return_value=False), \
                    mock.patch.object(close_released_job, "fresh_roots", return_value=["/r"]), \
                    mock.patch("watchdog.user_unit.launch", return_value=(True, "")) as launch:
                self.assertEqual(close_released_job.run_job(NOW, {}), ["/r"])
                self.assertEqual(launch.call_args.args[2][-2:], argv)

    def test_skips_alone_never_reaches_the_closer(self):
        import cli_close_released as closer
        with mock.patch.object(skips, "run", return_value=["#4 back"]) as run, mock.patch.object(closer, "_slug", return_value="o/r"), \
                mock.patch.object(closer, "run_for") as close, redirect_stdout(StringIO()) as out:
            self.assertEqual(closer.cmd_close_released(mock.Mock(apply=True, rot=False, skips=True)), 0)
        close.assert_not_called()
        run.assert_called_once_with("o/r", apply=True)
        self.assertIn("#4 back", out.getvalue())

    def test_a_failed_read_is_a_failed_unit(self):
        import cli_close_released as closer
        for line, rc in (("deferred-return: gh issue list failed", 1), ("#4 return FAILED: HTTP 403", 1),
                         ("#4 not read, it stays as it is", 1), ("#4 returned to I — a login FAILED: 403, not read", 0)):
            with self.subTest(line=line), mock.patch.object(skips, "run", return_value=[line]), \
                    mock.patch.object(closer, "_slug", return_value="o/r"), redirect_stdout(StringIO()):
                self.assertEqual(closer.cmd_close_released(mock.Mock(apply=True, rot=False, skips=True)), rc)

    def test_the_command_knows_the_option(self):
        out = __import__("subprocess").run([sys.executable, str(Path(skips.__file__).with_name("airuleset.py")), "close-released", "--help"],
                                           capture_output=True, text=True).stdout
        self.assertIn("--skips", out)


class TestTheListPutsThemFirst(unittest.TestCase):

    def test_a_ticket_back_from_w_comes_before_new_work_and_is_marked(self):
        import cli_quals_cmd
        import cli_ticket_route
        import cli_ticket_rot
        rows = {n: {"number": n, "title": "t%d" % n, "createdAt": "2026-12-%02dT00:00:00Z" % n, "labels": labels}
                for n, labels in ((1, []), (2, [{"name": "ops-wait"}]), (3, []))}
        facts = state.TicketFacts(wait_unbacked={2: "it is 4 days in W"})
        buckets = state.bucketize(rows, facts, state.Box())
        cli_ticket_route.mark_rows(buckets, facts)
        with redirect_stdout(StringIO()) as out:
            cli_quals_cmd._print_issue_rows(buckets["I"])
        lines = [ln for ln in out.getvalue().splitlines() if not ln.startswith("#")]
        self.assertEqual([ln.split("\t")[0] for ln in lines], ["2", "1", "3"])
        self.assertTrue(lines[0].endswith("t2 [back from W: it is 4 days in W]"))       # the reason too, a line can be refused
        self.assertNotIn("back from W", lines[1] + lines[2])
        self.assertIn("One ticket at a time", cli_ticket_rot.asked_back(buckets["I"]))
        self.assertEqual(cli_ticket_rot.asked_back({1: rows[1]}), "")

    def test_a_rotting_fix_stays_before_it(self):
        import cli_ticket_rot
        ranks = [cli_ticket_rot.sort_rank(r) for r in ({"_rot": {"days": 3}, "_back": True}, {"_back": True}, {})]
        self.assertEqual(ranks, sorted(ranks))
        self.assertEqual(len(set(ranks)), 3)


if __name__ == "__main__":
    unittest.main()
