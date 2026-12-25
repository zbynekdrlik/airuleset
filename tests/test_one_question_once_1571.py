"""#1571: a question to the owner and the ticket it was asked for are ONE thing in U.

dev1, 20. to 25.12.2026: ten times in eight projects the owner read "U 2" and got one question. The ticket
had its label, and the question named it by its address (`https://github.com/o/r/issues/9`) or not at all, so
it counted once more as a ping without a ticket. What is left over on both sides belongs together; a question
is counted alone only when no ticket is free for it, so U is never 0 while one of the two is open.
"""
import json
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path[:0] = [str(Path(__file__).resolve().parents[1]), str(Path(__file__).resolve().parent)]

import airuleset  # noqa: E402
import question_attribution as qa  # noqa: E402
import statusbar  # noqa: E402
import test_question_attribution_1218 as t1218  # noqa: E402

NAMELESS = "**Otázka — projekt smixer (mixér):** Skúšame prepnutie.\n• Áno\n• Nie\n❓ ASKED: Môžem zavrieť Ableton?"
ADDRESS = NAMELESS + "\nTiket: https://github.com/zbynekdrlik/smixer/issues/9 (prepnutie streamu)"
HERE = "/home/smixer/devel/smixer"


def entry(block, cwd=HERE, session="s-1"):
    return {"session": session, "cwd": cwd, "block": block, "question": " ".join(block.split())}


class TheAddressOfATicket(unittest.TestCase):
    COVER = qa.QuestionCover({9}, rows={5, 9, 37}, repo="Smixer")

    def test_the_address_in_this_repository_is_the_ticket(self):
        for text in (ADDRESS, NAMELESS + " (zbynekdrlik/smixer#9)", NAMELESS + " http://github.com/x/smixer/pull/9#x"):
            for cwd in (HERE, "/home/marek/devel/another-name"):
                self.assertEqual(qa.attribute(entry(text, cwd), self.COVER)[1:], (frozenset({9}),), (text, cwd))

    def test_an_address_of_a_ticket_without_a_label_leaves_the_question_to_itself(self):
        """As it was: moved to the ticket, it would show nowhere until the next good refresh."""
        self.assertEqual(qa.attribute(entry(ADDRESS), qa.QuestionCover((), rows={9}, repo="smixer")),
                         (qa.TICKETLESS, frozenset()))

    def test_the_repository_is_enough_to_find_the_tickets_to_look_up(self):
        self.assertEqual(qa.attribute(entry(ADDRESS), None, repo="smixer")[1], frozenset({9}))
        self.assertEqual(qa.attribute(entry(ADDRESS), None, repo="nstack")[1], frozenset())

    def test_a_ticket_of_another_repository_is_not_ours_with_the_same_number(self):
        """Also not where ours waits with a question of its own: the second question would show nowhere."""
        for text in ("https://github.com/zbynekdrlik/nstack/issues/9", "zbynekdrlik/nstack#9",
                     "zbynekdrlik/nstack#37"):
            for cwd in (HERE, "/home/nstack/devel/smixer"):
                self.assertEqual(qa.attribute(entry(NAMELESS + " " + text, cwd), self.COVER),
                                 (qa.TICKETLESS, frozenset()), text)

    def test_with_nothing_known_an_address_hides_no_question(self):
        """A folder that is no repository, no cache yet, `gh` down: the question is all the footer has."""
        for cover in (None, qa.QuestionCover({9}, rows={9})):
            self.assertEqual(qa.attribute(entry(ADDRESS), cover), (qa.TICKETLESS, frozenset()))
        self.assertEqual(qa.attribute(entry(NAMELESS + " #9"), None), (qa.COVERED, frozenset({9})))

    def test_a_bare_number_stays_what_it_was(self):
        for text in (" #9", " (#9)", "/#9", " tiket č.#9", " issue#9", " #9/#9", " „#9“.", " #9, #9"):
            self.assertEqual(qa.attribute(entry(NAMELESS + text), self.COVER)[1], frozenset({9}), text)


class WhatIsLeftOver(unittest.TestCase):
    """`standalone(entries, cover, counted)` -> (count on their own, counted with a ticket)."""

    def split(self, entries, label_u=(), counted=(), rows=(5, 9, 12)):
        alone, paired = qa.standalone(entries, qa.QuestionCover(label_u, rows=rows), counted)
        return [e["session"] for e in alone], [e["session"] for e in paired]

    def test_a_nameless_question_and_the_waiting_ticket_are_one(self):
        self.assertEqual(self.split([entry(NAMELESS)], {9}, {9}), ([], ["s-1"]))

    def test_with_no_ticket_waiting_it_counts(self):
        self.assertEqual(self.split([entry(NAMELESS)]), (["s-1"], []))

    def test_a_ticket_takes_one_question_only(self):
        two = [entry(NAMELESS), entry(NAMELESS, session="s-2")]
        alone, paired = self.split(two, {9}, {9})
        self.assertEqual((len(alone), len(paired)), (1, 1))
        self.assertEqual(self.split(two, {9, 12}, {9, 12}), ([], ["s-1", "s-2"]))

    def test_a_question_that_names_another_ticket_is_another_thing(self):
        for text in (" #8800", " #5 #12", " https://github.com/zbynekdrlik/nstack/issues/37", " o/nstack#37"):
            self.assertEqual(self.split([entry(NAMELESS + text)], {9}, {9}), (["s-1"], []), text)

    def test_a_ticket_with_a_question_of_its_own_is_not_free(self):
        named = entry(NAMELESS + " #9", session="named")
        self.assertEqual(self.split([entry(NAMELESS), named], {9}, {9}), (["s-1"], []))

    def test_a_ticket_this_footer_does_not_count_is_not_free(self):
        """Role windows (#1065): 9 waits in the other window, here the question must stay visible."""
        self.assertEqual(self.split([entry(NAMELESS)], {9}, ()), (["s-1"], []))

    def test_a_notice_of_a_tool_is_its_own_thing(self):
        notice = entry("disk je plný", session=qa.NOTICE_SESSION_PREFIX + "disk")
        self.assertEqual(self.split([notice, entry(NAMELESS)], {9}, {9}), ([notice["session"]], ["s-1"]))

    def test_unknown_counts_pair_nothing(self):
        self.assertEqual(self.split([entry(NAMELESS)], {9}, None), (["s-1"], []))
        self.assertEqual(qa.standalone([entry(NAMELESS)], None, None), ([entry(NAMELESS)], []))


def ticket(number, *labels):
    return {"number": number, "title": "ticket %d" % number, "createdAt": "", "labels": t1218._labels(*labels)}


class Box:
    """The real commands on a box with the repository `zbynekdrlik/smixer`, a fake `gh` that knows no comment
    on any ticket but the `asked` one, and a question map; `stream` = a box that has only its own slice of the
    tickets, `core` = a waiting ticket outside of it."""

    def __init__(self, case, rows, blocks, stream=False, asked=0, core=0):
        self.dirs = [TemporaryDirectory() for _ in range(3)]
        self.stream = "stream:%s" % airuleset._current_user() if stream else ""
        self.quals = "slice-quals" if stream else "core-quals"
        for d in self.dirs:
            case.addCleanup(d.cleanup)
        self.home, self.repo, self.bin = (d.name for d in self.dirs)
        for cmd in (["init", "-q"], ["remote", "add", "origin", "https://github.com/zbynekdrlik/smixer.git"]):
            subprocess.run(["git", *cmd], cwd=self.repo, check=True)
        if stream:
            Path(self.repo, "CLAUDE.md").write_text("<!-- airuleset:authority=fork-no-merge -->\n")
            rows = [{**r, "labels": r["labels"] + t1218._labels(self.stream)} for r in rows]
        t1218._gh(self.bin, rows, extra_cases=(
            "  *'issue view %d '*comments*) echo '{\"comments\": [{\"body\": \"❓ ASKED: A?\"}]}';;\n" % asked +
            "  *'issue view %d '*labels,state*) echo '{\"labels\": [{\"name\": \"needs-answer\"}], "
            "\"state\": \"OPEN\", \"title\": \"core\"}';;\n" % core +
            "  *'issue view'*comments*) echo '{\"comments\": []}';;\n"
            "  *'label list'*stream:*) echo '[{\"name\": \"%s\"}]';;\n" % self.stream))
        path = Path(self.home) / ".claude" / "discord-questions.json"
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps({"suppressed:s-%d" % i: {
            "session": "s-%d" % i, "cwd": self.repo, "ts": str(1000 + i), "asked": str(1000 + i),
            "question": " ".join(b.split()), "block": b, "suppressed": True} for i, b in enumerate(blocks)}))

    def fail(self):
        Path(self.bin, "gh").write_text("#!/usr/bin/env bash\nexit 1\n")

    def run(self, *argv):
        r = subprocess.run([sys.executable, str(Path(statusbar.__file__).parent / "airuleset.py"), *argv],
                           capture_output=True, text=True, cwd=self.repo,
                           env=t1218._env(self.home, self.bin, GH_APP_TOKEN_DIR=self.bin))
        assert r.returncode == 0, r.stderr
        return r.stdout

    def footer(self, refresh=True):
        if refresh:
            self.run("tickets-status", "--refresh", "--cwd", self.repo)
        return t1218._plain(statusbar.tickets_segment(self.repo, home=self.home, spawn=False))

    def waiting(self, *argv):
        out = self.run(self.quals, "--waiting", *argv)
        return t1218.CoreQualsAttribution._members(out), [ln for ln in out.splitlines() if ln.startswith("# names no")]


class NothingIsLost(unittest.TestCase):
    """What the two reviews of #1571 found: states in which the first version showed a question nowhere."""

    def test_no_repository_and_no_cache(self):
        with TemporaryDirectory() as home, TemporaryDirectory() as folder:
            t1218._seed_map(home, folder, ADDRESS)
            self.assertIn("U 1", t1218._plain(statusbar.tickets_segment(folder, home=home, spawn=False)))

    def test_two_questions_one_of_them_about_another_repository(self):
        box = Box(self, [ticket(9, "needs-answer")],
                  [NAMELESS + " #9", NAMELESS + " https://github.com/zbynekdrlik/nstack/issues/9"])
        self.assertIn("U 2", box.footer())
        self.assertEqual([m[3] for m in box.waiting()[0]], ["answer", "ping"])

    def test_a_failed_refresh_changes_nothing(self):
        box = Box(self, [ticket(5), ticket(9, "needs-answer")], [NAMELESS])
        self.assertIn("U 1", box.footer())
        box.fail()
        for _ in range(2):
            self.assertIn("U 1", box.footer())

    def test_a_draft_that_waits_its_turn_takes_no_question(self):
        """`queued` = the owner has not seen the draft, so the question is another thing."""
        box = Box(self, [ticket(9, "needs-acceptance")], [NAMELESS])
        self.assertIn("U 2", box.footer())
        self.assertEqual([m[3] for m in box.waiting()[0]], ["queued", "ping"])

    def test_the_other_role_window_keeps_it_in_the_footer_too(self):
        box = Box(self, [ticket(7, "infra", "needs-answer"), ticket(8)], [NAMELESS])
        box.footer()
        cache = statusbar.cache_dir(box.home) / (statusbar.cwd_key(box.repo) + ".json")
        d = json.loads(cache.read_text())     # what the refresh of a window with a role leaves (#1065): 7 is not its own
        self.assertEqual((d["question_cover_numbers"], d["question_pair_numbers"]), ([7], [7]))
        cache.write_text(json.dumps({**d, "user_waiting": 0, "user_waiting_numbers": [], "question_pair_numbers": []}))
        self.assertIn("U 1", box.footer(refresh=False))


class InTheFooterAndTheLists(unittest.TestCase):
    ROWS = [{"number": 5, "title": "work", "createdAt": "", "labels": []},
            {"number": 9, "title": "the switch", "createdAt": "", "labels": t1218._labels("needs-answer")}]

    def footer(self, block, rows):
        return t1218.CoreFooterAttribution("test_context_only_ping_counts_once_on_the_core_box")._render(block, rows)

    def quals(self, rows, *argv):
        run = t1218.CoreQualsAttribution("test_tracked_entry_lists_only_its_ticket")
        return run._run(NAMELESS, rows, *argv)

    def test_the_footer_says_one(self):
        self.assertRegex(self.footer(NAMELESS, self.ROWS), r"I 1\D.*U 1\b")

    def test_with_the_ticket_answered_the_question_still_shows(self):
        self.assertIn("U 1", self.footer(NAMELESS, self.ROWS[:1]))

    def test_waiting_lists_one_member_and_names_the_message_beside_it(self):
        out = self.quals(self.ROWS, "--waiting").stdout
        members = t1218.CoreQualsAttribution._members(out)
        self.assertEqual([m[0] for m in members], ["9"], out)
        beside = [ln for ln in out.splitlines() if ln.startswith("#") and "Môžem zavrieť Ableton" in ln]
        self.assertEqual(len(beside), 1, out)

    def test_waiting_lists_a_question_without_any_ticket_as_before(self):
        members = t1218.CoreQualsAttribution._members(self.quals(self.ROWS[:1], "--waiting").stdout)
        self.assertEqual([(m[0], m[3]) for m in members], [("-", "ping")])

    def test_the_ticket_is_not_called_unasked_beside_its_question(self):
        """`no-question!` tells the session to send the question: the owner would get it twice."""
        self.assertEqual([m[3] for m in Box(self, self.ROWS, [NAMELESS]).waiting()[0]], ["answer"])
        self.assertEqual([m[3] for m in Box(self, self.ROWS, []).waiting()[0]], ["answer no-question!"])
        two = [*self.ROWS, ticket(12, "needs-answer")]
        self.assertEqual([m[3] for m in Box(self, two, [NAMELESS]).waiting()[0]], ["answer no-question!"] * 2)
        # 12 was asked, its comment says so: the nameless question may be that one, so 9 stays flagged
        box = Box(self, two, [NAMELESS], asked=12)
        self.assertEqual([m[3] for m in box.waiting()[0]], ["answer no-question!", "answer"])
        other = Box(self, self.ROWS, [NAMELESS + " https://github.com/zbynekdrlik/nstack/issues/37"]).waiting()[0]
        self.assertEqual([m[3] for m in other], ["answer no-question!", "ping"])

    def test_a_stream_box_looks_up_a_ticket_named_by_its_address(self):
        """A waiting ticket outside the slice, which only the question makes this box's (#948)."""
        box = Box(self, self.ROWS, [NAMELESS + " zbynekdrlik/smixer#37"], stream=True, core=37)
        self.assertIn("U 2", box.footer())
        self.assertEqual([m[0] for m in box.waiting()[0]], ["9", "37"])

    def test_a_stream_box_does_the_same(self):
        box = Box(self, self.ROWS, [NAMELESS], stream=True)
        self.assertRegex(box.footer(), r"I 1\D.*U 1\b")
        members, beside = box.waiting()
        self.assertEqual(([m[0] for m in members], len(beside)), (["9"], 1))
        self.assertIn(" U=1 ", box.run("slice-quals", "--explain"))

    def test_the_proof_of_the_loop_names_it(self):
        out = Box(self, self.ROWS, [NAMELESS]).run("stream-wait", "--left")
        self.assertIn("U=1 ", out)
        self.assertIn("Môžem zavrieť Ableton", out)

    def test_explain_names_it_and_adds_nothing(self):
        out = self.quals(self.ROWS, "--explain").stdout
        self.assertIn("Môžem zavrieť Ableton", out)
        self.assertIn(" U=1 ", out)

    def test_explain_adds_nothing_for_it(self):
        self.assertNotIn("ticketless question ping", self.quals(self.ROWS, "--explain").stdout)
        self.assertIn("ticketless question ping", self.quals(self.ROWS[:1], "--explain").stdout)

    def test_the_other_role_window_keeps_it(self):
        rows = [{"number": 7, "title": "infra q", "createdAt": "", "labels": t1218._labels("infra", "needs-answer")},
                {"number": 8, "title": "flow", "createdAt": "", "labels": []}]
        members = t1218.CoreQualsAttribution._members(self.quals(rows, "--waiting", "--role", "review").stdout)
        self.assertEqual([m[3] for m in members], ["ping"])

    def test_the_owners_court_says_one(self):
        with TemporaryDirectory() as home, TemporaryDirectory() as repo:
            subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
            t1218._seed_map(home, repo, NAMELESS)
            cache = statusbar.cache_dir(home) / (statusbar.cwd_key(repo) + ".json")
            cache.parent.mkdir(parents=True, exist_ok=True)
            cache.write_text(json.dumps({"ts": 1000, "root": repo, "name": "smixer", "open": 1, "user_waiting": 1,
                                         "user_waiting_numbers": [9], "question_cover_numbers": [9],
                                         "question_cover_rows": [5, 9], "question_pair_numbers": [9]}))
            self.assertEqual(statusbar.owner_court(repo, home=home, now=1010), ({9}, 1, "smixer"))


if __name__ == "__main__":
    unittest.main()
