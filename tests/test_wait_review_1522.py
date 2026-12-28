"""#1522, third round: the owner's question about the whole list, asked by the waiter.

28.12.2026, 22:39, dstack: "w6 musia hnit?" -- one minute later its Claude found that three
of the six need not wait. Eight hours before it had written on four of them why they must.
Two waited for the next fault of their own kind, one for "their own projects' next releases".
So `stream-wait` puts the question itself before a project goes idle, about the whole list."""
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from test_core_wait_1522 import W, _Core

import cli_stream_wait as sw
from gates import opswait

HOUR = 3600
REVIEW = sw.review


class TestTheListIsAskedAbout(_Core):
    def setUp(self):
        super().setUp()
        self.dir = tempfile.mkdtemp(prefix="airuleset-1522w-")
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.now, self.lines = 1_798_500_000.0, {7: (self.now0(), "the vendor — a reply — its mail")}
        for name, value in (("STATE_DIR", self.dir), ("_now", lambda: self.now),
                            ("newest_waits", lambda numbers, root: {n: v for n, v in self.lines.items() if n in numbers}),
                            ("review", REVIEW)):
            p = mock.patch.object(sw, name, value)
            p.start()
            self.addCleanup(p.stop)
        self.out["ops_wait"] = W % (7, "ops-wait", "vendor reply")

    @staticmethod
    def now0():
        return 1_798_500_000.0 - 48 * HOUR

    def test_before_it_idles_and_a_relaunch_waits(self):
        rc, text = self._run()
        self.assertEqual((rc, self.waits), (3, []))
        for part in ("W 1", "#7 vendor reply", "the vendor — a reply", "yourself", "Another project of ours", "by peer",
                     "same last look", "stay separate", "church service", "finish the ticket", "start stream-wait again"):
            self.assertIn(part, text)
        self.assertEqual(self._run()[0], 0)
        self.assertEqual(len(self.waits), 1)

    def test_again_the_next_day(self):
        self._run()
        self.now += 19 * HOUR
        self.assertEqual(self._run()[0], 0)
        self.now += 2 * HOUR
        self.assertEqual(self._run()[0], 3)

    def test_a_wait_written_since_then_is_asked_about_the_same_day(self):
        self._run()
        self.now += 5 * HOUR
        self.lines[7] = (self.now, "zbynek-nb — the next long Wi-Fi hold — the journal")
        rc, text = self._run()
        self.assertEqual(rc, 3)
        self.assertIn("the next long Wi-Fi hold", text)

    def test_a_line_written_as_the_answer_does_not_ask_again(self):
        self._run()
        self.lines[7] = (self.now + 3 * HOUR, "the vendor — the corrected event — its mail")
        self.now += 5 * HOUR
        self.assertEqual(self._run()[0], 0)

    def test_a_list_that_cannot_be_read_does_not_use_up_the_question(self):
        with mock.patch.object(sw, "newest_waits", lambda numbers, root: None):
            self.assertEqual(self._run()[0], 0)
        self.assertEqual(self._run()[0], 3)

    def test_a_rate_hold_asks_nothing_and_does_not_use_it_up(self):
        with mock.patch.object(sw, "_default_backoff", lambda: 60):
            self.assertEqual(self._run()[0], 0)
        self.assertEqual(self._run()[0], 3)

    def test_a_stream_is_asked_about_its_own_list(self):
        asked = []
        with mock.patch.object(sw, "_gate_part", lambda flags, label, core=False: asked.append((label, core)) or []):
            self.assertEqual(REVIEW("/r", False), [])
        self.assertEqual(asked, [("ops-wait", False)])

    def test_a_clock_that_ran_ahead_does_not_silence_it(self):
        self.now += 7 * 24 * HOUR
        self._run()
        self.now -= 7 * 24 * HOUR
        self.assertEqual(self._run()[0], 3)

    def test_nothing_waits_nothing_is_asked(self):
        self.out["ops_wait"] = ""
        self.assertEqual(self._run()[0], 0)

    def test_work_comes_first_and_does_not_use_up_the_question(self):
        self.out["list_dispatchable"] = "5\tfix the thing"
        self.assertNotIn("W 1", self._run()[1])
        self.out["list_dispatchable"] = ""
        self.assertIn("W 1", self._run()[1])

    def test_a_client_who_may_stay_silent_is_not_in_it(self):
        self.out["ops_wait"] = W % (7, "ops-wait tacit-wait", "vendor reply")
        self.assertEqual(self._run()[0], 0)

    def test_a_folder_that_cannot_be_written_never_blocks_the_wait(self):
        blocked = os.path.join(self.dir, "file")
        Path(blocked).write_text("")
        with mock.patch.object(sw, "STATE_DIR", os.path.join(blocked, "x")):
            self.assertEqual(self._run()[0], 0)

    def test_the_proof_command_is_never_held_up(self):
        self.out["explain"] = "# explain: I=0 M=0 U=0 W=1 gk=0 count=0"
        rc, text = self._run(left=True)
        self.assertEqual(rc, 0)
        self.assertIn("I=0 U=0 W=1", text)


class TestAProjectOfOursNeedsItsTicket(unittest.TestCase):
    def problem(self, line):
        return opswait.must_waits("Must-wait: " + line)[0][1]

    def test_without_a_ticket_it_is_no_reason(self):
        for line in ("the rest of the devices — their own projects' next releases (camera-box, songplayer), today still 1.3.0",
                     "v1.5.1 on the bridges — dcontroller installs its own bridges, both read v1.4.0 today",
                     "the bridge — the project dasio, asked today", "Win+K — songplayer's next release, today 1.3.0",
                     "the start — dcontroller's session installs it", "the name — next release of camera-box",
                     "the bridge — our dcontroller, asked today", "the bridge — zbynekdrlik/dcontroller, asked today",
                     "zvuk — náš projekt dcontroller, dnes 1.4", "zvuk — projektu dcontroller, dnes 1.4",
                     "the rest of #543 — dcontroller installs its bridges",          # its own number is no ticket of theirs
                     "the bridges (dstack#543) — dcontroller installs its own bridges",
                     "https://github.com/zbynekdrlik/dstack/issues/543 — dcontroller installs its own bridges",
                     "the bridge — the dcontroller release", "the bridge — next dcontroller release, today 1.4",
                     "the bridge — a release of dcontroller", "the bridge — dcontroller's Claude installs it",
                     "the bridge — `dcontroller` installs its own bridges", "the rest — the other projects' next releases",
                     "the rest — six projects of ours", "the rest — our own projects (camera-box, songplayer)",
                     "the rest — each project's next release"):
            with self.subTest(line=line):
                self.assertIn("its ticket", self.problem(line))

    def test_with_its_ticket_it_counts(self):
        for line in ("v1.5.1 on the bridges — dcontroller installs them (dcontroller#259), both read v1.4.0 today",
                     "the token — camera-box, https://github.com/zbynekdrlik/camera-box/issues/1717, read today"):
            with self.subTest(line=line):
                self.assertEqual(self.problem(line), "")

    def test_people_and_events_with_a_project_beside_them_count(self):
        for line in ("the proof on dsg — PP's sound team switches LV1 on, dcontroller shows it off today",
                     "a whole service with the songs — Poprad's team plays it on 30.12.2026",
                     "the text — Patrik, asked today through devbridge",
                     "the look — presenters at the service of 31.12.2026", "the look — the presenter reads it on Sunday",
                     "the account — TUKE, mail sent today", "the fix — OBS upstream merges it", "the bug — Resolume support answers",
                     "the date — their project manager, asked today", "the paper — other project partners confirm",
                     "the step of the clock at 03:00 — the nightly run of `dsync` on every machine",
                     "the text for the store managers — sn-patrik has it since 25.12., no answer to the reminder of 07:18",
                     "the lamp — tally light supplier sends it", "the belt packs — intercom supplier, mail sent today",
                     "the look — our presenter reads it on Sunday", "the fix — obs upstream merges it",
                     "the songs — songplayer operators in Poprad play it on 30.12.2026"):
            with self.subTest(line=line):
                self.assertEqual(self.problem(line), "")

    def test_a_good_line_beside_it_does_not_cover_it(self):
        both = [(5.0, rest, problem) for rest, problem in opswait.must_waits(
            "Must-wait: the notebooks — with their owners, off today\nMust-wait: the devices — their own projects' next releases")]
        said, note = opswait.newest_must_wait(both)
        self.assertIsNone(said)
        self.assertIn("its ticket", note)
        again = [(9.0, rest, problem) for _ts, rest, problem in both[:1]]
        self.assertEqual(opswait.newest_must_wait(both + again), (9.0, ""))       # it never counted, so it is no repeat

    def test_the_ticket_says_it_also_when_the_wait_line_is_old(self):
        ages = {"waiting_on": 0.0, "wait_since": 0.0, "must_wait": None, "must_note": "a project of ours holds it: name its ticket"}
        self.assertIn("name its ticket", opswait.unbacked_reason(ages, 5 * 86400.0))

    def test_the_names_are_those_of_the_house(self):
        names = opswait.own_projects()
        for name in ("dcontroller", "camera-box", "dstack", "odoo-erp"):
            self.assertIn(name, names)
        for name in ("sn-patrik", "david1", "gatekeeper"):              # a link to a person or a stream has no repository
            self.assertNotIn(name, names)
        with mock.patch.object(opswait, "_NAME_FILES", ("/nowhere.json",)):
            self.assertEqual(opswait.own_projects(), frozenset())


class TestWhatIsRead(unittest.TestCase):
    def test_the_newest_valid_line_of_each_ticket(self):
        comments = [{"createdAt": "2026-12-26T10:00:00Z", "body": "Waiting-on: the vendor — a reply — its mail"},
                    {"createdAt": "2026-12-28T10:00:00Z", "body": "Waiting-on: PP's team — LV1 on at the service — the list"},
                    {"createdAt": "2026-12-28T11:00:00Z", "body": "nothing new"}]
        with mock.patch.object(sw, "_wait_comments", lambda numbers, root: {7: (comments, [], False), 8: ([], [], False)}):
            got = sw.newest_waits({7, 8}, "/r")
        self.assertEqual(got[7][1], "PP's team — LV1 on at the service — the list")
        self.assertAlmostEqual(got[7][0], 1_798_452_000.0)
        self.assertNotIn(8, got)

    def test_a_line_repeated_word_for_word_is_as_old_as_the_first(self):
        line = "Waiting-on: the vendor — a reply — its mail"
        comments = [{"createdAt": "2026-12-26T10:00:00Z", "body": line}, {"createdAt": "2026-12-28T10:00:00Z", "body": "pushed\n" + line}]
        with mock.patch.object(sw, "_wait_comments", lambda numbers, root: {7: (comments, [], False)}):
            self.assertAlmostEqual(sw.newest_waits({7}, "/r")[7][0], 1_798_452_000.0 - 48 * HOUR)

    def test_an_unreadable_list_is_none(self):
        with mock.patch.object(sw, "_wait_comments", side_effect=ValueError("no")), mock.patch("sys.stderr"):
            self.assertIsNone(sw.newest_waits({7}, "/r"))
        with mock.patch.object(sw, "_wait_comments", lambda numbers, root: {}), mock.patch("sys.stderr"):
            self.assertIsNone(sw.newest_waits({7}, "/r"))


if __name__ == "__main__":
    unittest.main()
