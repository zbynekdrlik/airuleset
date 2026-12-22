"""#1250 — a client ACCEPTANCE question waits for a current, passing Spec-trace.

The odoo-erp half (odoo-erp 9249) makes every stream RFR carry a `Spec-trace:`
block (one row per requirement of the initial spec: quote / reading / PASS,
FAIL or OUT #N / evidence). Nothing tied the CLIENT acceptance question to that
trace, so a stream could still ask the client „sedí to?" about a narrowed
reading (the catering default trap). This file locks:

  * `gates.spec.spec_trace_rows` -- the rows half of odoo-erp's grammar
    (`scripts/handoff_gate/checks_spec_trace.py`): block detection outside
    fences, header-aware and header-less result cells, `n/a — <reason>`, an
    OUT row with no `#N` follow-up counted as unmet (as the original does),
    linear time on adversarial whitespace;
  * `gates.spec.trace_verdict` -- read from the READY-FOR-REVIEW comments only
    (a gk verdict quoting a trace line is not a trace): the NEWEST RFR decides;
    its `n/a` pointer to an earlier RFR is followed once; a newest RFR without
    a trace while an older one has it is `stale` (review round 1: a git
    "last commit" clock read every PR merge commit as newer than the RFR);
  * `gates.spec.is_acceptance_question` + `acceptance_refs`;
  * `gates.spec_question.acceptance_check` -- the runner, ENFORCED since
    21.12.2026 (decision log line, a bad verdict = rc 2, fail-open with the
    cause logged, `ENFORCE = False` still the log-only kill switch);
  * the hook wiring in `hooks/stop-check-question-quality.sh`, driven for real
    with a fake `gh`, inside the hook's 5 s budget.
"""
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from _hook_state_cleanup import new_hook_sid  # noqa: E402

from gates import spec  # noqa: E402
from gates import spec_question  # noqa: E402

GATE = ROOT / "hooks" / "stop-check-question-quality.sh"

TRACE_PASS = """READY-FOR-REVIEW: #4242 — offer by mail

Spec-trace:
Zdroje: https://erp.example/odoo/project/28/tasks/2043, #7111
| id | požiadavka | čítanie | výsledok | dôkaz |
|---|---|---|---|---|
| R1 | „ponuku poslať na mail" | mail bez zákazníka | PASS | test_offer_mail |
| R2 | „aj súkromná osoba" | firma AJ osoba | PASS | test_prospect_company |
"""

TRACE_FAIL = TRACE_PASS.replace("| PASS | test_prospect_company |",
                                "| FAIL | — |")

TRACE_HEADERLESS = """Spec-trace:
Zdroje: #7111
| R1 | „záloha voliteľná" | default Žiadna | FAIL — default trap |
"""

GK_VERDICT = """## Gatekeeper review verdict: ACCEPT — #4242

Spec-trace: požiadavka klienta „vidieť seba" → PASS; nič nezúžené.
"""

ACCEPT_MSG = """Návrh správy klientovi do úlohy — akceptácia funkcie #4242:

> Dobrý deň, ponuka sa už dá poslať e-mailom aj bez registrovaného zákazníka.
> Sedí to? stačí 👍
> ZbynekAI 3

**Otázka — projekt odoo-erp (Granč, klientsky Odoo systém):** funkcia ponuky je
nasadená, toto je akceptačná správa klientovi.

- Poslať (odporúčam) — odíde tak, ako je
- Upraviť — napíš zmeny

❓ NEEDS YOU: môžem poslať klientovi túto akceptačnú správu k #4242?"""

DESIGN_MSG = """**Otázka — projekt airuleset (správa pravidiel):** ide o poradie testov.

- A (odporúčam) — najprv unit testy
- B — najprv E2E

❓ NEEDS YOU: ktoré poradie testov zvolíme pre #4242?"""


def _c(body, created, cid=1):
    return {"id": cid, "body": body, "created_at": created}


class TraceRows(unittest.TestCase):
    def test_header_table_reads_each_result(self):
        kind, rows = spec.spec_trace_rows(TRACE_FAIL)
        self.assertEqual("rows", kind)
        self.assertEqual(["PASS", "FAIL"], rows)

    def test_headerless_whole_cell_result(self):
        self.assertEqual(("rows", ["FAIL"]), spec.spec_trace_rows(TRACE_HEADERLESS))

    def test_na_with_reason(self):
        kind, reason = spec.spec_trace_rows(
            "Spec-trace: n/a — CI helper, no client requirement")
        self.assertEqual("na", kind)
        self.assertIn("CI helper", reason)

    def test_no_block_is_none(self):
        self.assertIsNone(spec.spec_trace_rows("just a comment, PASS everywhere"))

    def test_bare_word_without_colon_is_prose(self):
        self.assertIsNone(spec.spec_trace_rows(
            "the Spec-trace is coming later\n| R1 | x | PASS |"))

    def test_block_inside_fence_is_ignored(self):
        self.assertIsNone(spec.spec_trace_rows("```\n" + TRACE_PASS + "```\n"))

    def test_out_of_office_is_not_a_result(self):
        self.assertEqual(("rows", []), spec.spec_trace_rows(
            "Spec-trace:\nZdroje: #1\n| R1 | OUT of office note | x |\n"))

    def test_out_without_followup_is_unmet_like_the_original(self):
        body = ("Spec-trace:\nZdroje: #1\n| id | požiadavka | výsledok | dôkaz |\n"
                "|---|---|---|---|\n| R1 | q | OUT — later | ev |\n")
        self.assertEqual(("rows", ["FAIL"]), spec.spec_trace_rows(body))
        self.assertEqual(("rows", ["OUT"]),
                         spec.spec_trace_rows(body.replace("OUT — later", "OUT #77")))
        self.assertEqual(("rows", ["OUT"]), spec.spec_trace_rows(
            body.replace("OUT — later", "OUT zbynekdrlik/devbridge#110")))

    def test_linear_on_adversarial_whitespace(self):
        pad = " " * 10000
        body = ("\n".join([pad + "x"] * 10) + "\n- " + pad + "Spec-tracex\n"
                "Spec-trace:\nZdroje: #1\n| R1 | q | PASS" + pad + "x |\n")
        t0 = time.monotonic()
        spec.spec_trace_rows(body)
        self.assertLess(time.monotonic() - t0, 1.0)


class Verdict(unittest.TestCase):
    def test_a_ticket_without_rfr_has_nothing_to_accept(self):
        for comments in ([], [_c(TRACE_PASS.replace("READY-FOR-REVIEW", "Note"),
                                 "2027-01-01T00:00:00Z")]):
            self.assertEqual("no-rfr", spec.trace_verdict(comments)[0])

    def test_fail_row(self):
        v, detail = spec.trace_verdict([_c(TRACE_FAIL, "2027-01-01T00:00:00Z")])
        self.assertEqual("fail-row", v)
        self.assertIn("FAIL", detail)

    def test_ok(self):
        self.assertEqual("ok", spec.trace_verdict(
            [_c(TRACE_PASS, "2027-06-01T00:00:00Z")])[0])

    def test_gk_verdict_quoting_a_trace_line_is_not_a_trace(self):
        comments = [_c(TRACE_PASS, "2027-06-01T00:00:00Z", 1),
                    _c(GK_VERDICT, "2027-07-01T00:00:00Z", 2)]
        self.assertEqual("ok", spec.trace_verdict(comments)[0])

    def test_newest_rfr_decides(self):
        comments = [_c(TRACE_PASS, "2027-05-01T00:00:00Z", 1),
                    _c(TRACE_FAIL, "2027-07-01T00:00:00Z", 2)]
        self.assertEqual("fail-row", spec.trace_verdict(comments)[0])

    def test_newest_rfr_without_trace_is_stale(self):
        comments = [_c(TRACE_PASS, "2027-05-01T00:00:00Z", 1),
                    _c("READY-FOR-REVIEW: #4242 round 2, no trace",
                       "2027-07-01T00:00:00Z", 2)]
        self.assertEqual("stale", spec.trace_verdict(comments)[0])

    def test_na_pointer_to_an_earlier_rfr_is_followed(self):
        ptr = ("READY-FOR-REVIEW: #4242 follow-up\n\n"
               "Spec-trace: n/a — the trace is in RFR issuecomment-11\n")
        ok = [_c(TRACE_PASS, "2027-05-01T00:00:00Z", 11),
              _c(ptr, "2027-07-01T00:00:00Z", 12)]
        self.assertEqual("ok", spec.trace_verdict(ok)[0])
        bad = [_c(TRACE_FAIL, "2027-05-01T00:00:00Z", 11),
               _c(ptr, "2027-07-01T00:00:00Z", 12)]
        self.assertEqual("fail-row", spec.trace_verdict(bad)[0])

    def test_short_na_reason_counts_as_missing(self):
        v, _ = spec.trace_verdict(
            [_c("READY-FOR-REVIEW\nSpec-trace: n/a — x", "2027-01-01T00:00:00Z")])
        self.assertEqual("missing", v)

    def test_block_without_any_result_row_is_missing(self):
        v, _ = spec.trace_verdict(
            [_c("READY-FOR-REVIEW\nSpec-trace:\nZdroje: #1\n", "2027-01-01T00:00:00Z")])
        self.assertEqual("missing", v)

    def test_na_with_reason_is_ok(self):
        v, _ = spec.trace_verdict(
            [_c("READY-FOR-REVIEW\nSpec-trace: n/a — CI helper, no client requirement",
                "2027-06-01T00:00:00Z")])
        self.assertEqual("ok", v)


class AcceptanceShape(unittest.TestCase):
    def test_client_acceptance_message_is_acceptance(self):
        self.assertTrue(spec.is_acceptance_question(ACCEPT_MSG))

    def test_plain_design_question_is_not(self):
        self.assertFalse(spec.is_acceptance_question(DESIGN_MSG))

    def test_ascii_spelling_counts(self):
        self.assertTrue(spec.is_acceptance_question(
            "Navrh spravy klientovi na akceptaciu #12:\n\n> sedi to?\n> ZbynekAI 3\n"))

    def test_other_client_phrasings_count(self):
        self.assertTrue(spec.is_acceptance_question(
            "Text klientovi k #10015:\n\n> Prosím overte, či vám to vyhovuje.\n"
            "> ZbynekAI 1\n"))
        self.assertTrue(spec.is_acceptance_question(
            "Správa klientovi k #10015:\n\n> Nech potvrdí, či to funguje.\n"
            "> — ZbynekAI 1\n"))

    def test_owner_questions_without_a_client_draft_are_not(self):
        for text in ("je to akceptovateľné riešenie, alebo to sprav inak? #1250",
                     "navrhujem zmeniť akceptačné kritériá testu #993 — súhlasíš?",
                     "the context of #12 akceptácia is unclear"):
            with self.subTest(text=text):
                self.assertFalse(spec.is_acceptance_question(text))

    def test_refs_keep_bare_numbers_only(self):
        block = ("akceptácia #4242, PR #77, PR: #1234, PRs #14, pull #78, `#4321`, "
                 "zbynekdrlik/odoo-erp#9249, https://x/y#55, #4243, #4244, #4245")
        self.assertEqual([4242, 4243, 4244], spec.acceptance_refs(block))


class ReviewRound2(unittest.TestCase):
    """Round-2 review: the RFR matcher is odoo-erp's readiness matcher, the
    pointer follow reads every id, nested lists keep their depth, the block
    scan is linear in the number of block starts, the acceptance shape needs
    our own signed draft."""

    def test_phrase_form_handoff_is_an_rfr(self):
        newer = TRACE_PASS.replace("READY-FOR-REVIEW: #4242 — offer by mail",
                                   "Fixed the mail path.") + \
            "\nReady for gatekeeper cross-fork review.\n"
        v = spec.trace_verdict([_c(TRACE_FAIL, "2027-05-01T00:00:00Z", 1),
                                _c(newer, "2027-07-01T00:00:00Z", 2)])
        self.assertEqual(("ok", 2), (v[0], v.comment_id))

    def test_quoted_marker_and_gatekeeper_comments_are_not_rfrs(self):
        quoted = "> READY-FOR-REVIEW: x\n\nPrevzaté, pozriem."
        gk = "**GATEKEEPER review**\nREADY-FOR-REVIEW seen"
        v = spec.trace_verdict([_c(TRACE_PASS, "2027-05-01T00:00:00Z", 1),
                                _c(quoted, "2027-07-01T00:00:00Z", 2),
                                _c(gk, "2027-08-01T00:00:00Z", 3)])
        self.assertEqual(("ok", 1), (v[0], v.comment_id))

    def test_pointer_follow_reads_every_id(self):
        ptr = ("READY-FOR-REVIEW: follow-up\n\nSpec-trace: n/a — verdikt "
               "issuecomment-99, trace v RFR issuecomment-11\n")
        v = spec.trace_verdict([_c(TRACE_FAIL, "2027-05-01T00:00:00Z", 11),
                                _c(ptr, "2027-07-01T00:00:00Z", 12)])
        self.assertEqual("fail-row", v[0])

    def test_nested_list_keeps_its_depth(self):
        body = ("  - Spec-trace: summary\n    - detail\n"
                "    | požiadavka | výsledok | dôkaz |\n    |---|---|---|\n"
                "    | a | FAIL | x |\n")
        self.assertEqual(("rows", ["FAIL"]), spec.spec_trace_rows(body))

    def test_many_block_starts_parse_in_linear_time(self):
        t0 = time.monotonic()
        spec.spec_trace_rows(" Spec-trace: x\n" * 5000)
        self.assertLess(time.monotonic() - t0, 1.0)

    def test_quotes_without_our_signature_are_not_acceptance(self):
        for text in (
                "klientka napísala:\n> Prosím ešte pridať stĺpec.\n"
                "Potvrdíš, že to otvorím ako nový ticket? #9393",
                "ty si napísal:\n> sprav to takto\nPotvrdzuješ variant A pre #1250?",
                "klient píše:\n> Toto nevyhovuje.\n#9393 — opraviť?",
                "```\n> /tmp/x\n```\npotvrdenie #12"):
            with self.subTest(text=text[:30]):
                self.assertFalse(spec.is_acceptance_question(text))

    def test_slash_joined_refs(self):
        self.assertEqual([9393, 9392], spec.acceptance_refs("akceptácia #9393/#9392"))


def _wait_for(path, needle, secs=10.0):
    """Poll a file written by the detached check (it outlives the hook)."""
    end = time.monotonic() + secs
    while time.monotonic() < end:
        if path.exists() and needle in path.read_text():
            return True
        time.sleep(0.1)
    return False


class ReviewRound3(unittest.TestCase):
    """Round-3 review: odoo-erp's chained block bodies, no 400-line cap, a RED
    case for every round-2 indent / matcher change, the matched word logged."""

    TABLE = ("| id | požiadavka | výsledok | dôkaz |\n|---|---|---|---|\n")

    def test_two_labelled_blocks_chain_like_odoo_erp(self):
        body = ("**Spec-trace (A):**\nZdroje: #1\n" + self.TABLE + "| R1 | a | PASS | t |\n\n"
                "**Spec-trace (B):**\n" + self.TABLE + "| R2 | b | FAIL | — |\n")
        self.assertEqual(("rows", ["PASS", "FAIL"]), spec.spec_trace_rows(body))

    def test_long_table_keeps_its_last_row(self):
        rows = "".join("| R%d | q | PASS | t |\n" % i for i in range(450))
        body = "Spec-trace:\nZdroje: #1\n" + self.TABLE + rows + "| R450 | q | FAIL | — |\n"
        kind, res = spec.spec_trace_rows(body)
        self.assertEqual(451, len(res))
        self.assertEqual("FAIL", res[-1])

    def test_many_labelled_starts_stay_linear(self):
        t0 = time.monotonic()
        spec.spec_trace_rows("**Spec-trace (x):**\n" * 5000)
        self.assertLess(time.monotonic() - t0, 1.0)

    def test_tab_indented_fence_hides_the_block(self):
        self.assertIsNone(spec.spec_trace_rows("\t```\n" + TRACE_FAIL + "\t```\n"))

    def test_indented_heading_ends_the_body(self):
        body = ("Spec-trace:\nZdroje: #1\n" + self.TABLE + "| R1 | a | PASS | t |\n"
                "  ## Next section\n" + self.TABLE + "| R2 | b | FAIL | — |\n")
        self.assertEqual(("rows", ["PASS"]), spec.spec_trace_rows(body))

    def test_indented_list_block_ends_at_a_blank_line(self):
        body = ("  - Spec-trace: summary\n\n"
                "| h | výsledok | dôkaz |\n|---|---|---|\n| a | FAIL | x |\n")
        self.assertEqual(("rows", []), spec.spec_trace_rows(body))

    def test_gatekeeper_action_request_is_not_an_rfr(self):
        req = ("GATEKEEPER-ACTION: deploy please\n\n- READY-FOR-REVIEW round 3 — 123\n\n"
               "Spec-trace:\nZdroje: #1\n" + self.TABLE + "| R | a | FAIL | — |\n")
        v = spec.trace_verdict([_c(TRACE_PASS, "2027-05-01T00:00:00Z", 1),
                                _c(req, "2027-07-01T00:00:00Z", 2)])
        self.assertEqual(("ok", 1), (v[0], v.comment_id))

    def test_acceptance_word_is_reported(self):
        self.assertEqual("potvrd", spec.acceptance_word(
            "Text:\n> Dobrý deň.\n> ZbynekAI 3\n❓ Potvrď odoslanie?"))
        self.assertEqual("sedi to", spec.acceptance_word(ACCEPT_MSG.replace(
            "akceptácia", "x").replace("akceptačná", "x")))
        self.assertIsNone(spec.acceptance_word(DESIGN_MSG))


class RunnerCauses(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="airuleset-1250-cause-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.log = self.tmp / "log"

    def _check(self, err):
        def run(argv):
            if argv[0] == "gh":
                return 127, "", err
            return 0, "https://github.com/o/r.git\n", ""
        spec_question.acceptance_check(ACCEPT_MSG, str(self.tmp), runner=run,
                                       log_path=str(self.log))
        return self.log.read_text()

    def test_timeout_is_named(self):
        line = self._check("Command '['gh', 'api', " + "x" * 300 + "]' timed out after 2.4 seconds")
        self.assertIn("timed out after", line)

    def test_long_error_keeps_its_tail(self):
        line = self._check("HTTP 502 " + "y" * 300 + " END-OF-ERROR")
        self.assertIn("END-OF-ERROR", line)

    def test_log_names_the_matched_word(self):
        def run(argv):
            if argv[0] == "gh":
                return 0, json.dumps(_c(TRACE_PASS, "2099-01-01T00:00:00Z")), ""
            return 0, "https://github.com/o/r.git\n", ""
        spec_question.acceptance_check(ACCEPT_MSG, str(self.tmp), runner=run,
                                       log_path=str(self.log))
        self.assertIn("word=akceptac", self.log.read_text())


class ReviewRound4(unittest.TestCase):
    """Round-4 review: parity edges of the port and teeth for every branch."""

    HDR = "| Požiadavka | Výsledok | Dôkaz |\n|---|---|---|\n"

    def test_unicode_indent_is_not_an_indent(self):
        body = ("READY-FOR-REVIEW\n\n Spec-trace:\n"
                "| Požiadavka | Výklad | Výsledok | Dôkaz |\n|---|---|---|---|\n"
                "| a | b | PASS | x |\n")
        self.assertEqual("missing", spec.trace_verdict([_c(body, "2027-01-01T00:00:00Z")])[0])

    def test_result_column_from_a_later_header_like_odoo_erp(self):
        a = "Spec-trace:\n| a | fail | x |\n" + self.HDR + "| b | PASS | y |\n"
        self.assertEqual(("rows", ["FAIL", "PASS"]), spec.spec_trace_rows(a))
        b = ("Spec-trace:\n| Požiadavka | Dôkaz |\n|---|---|\n| a | fail |\n| b | PASS |\n"
             "| q | Výsledok |\n|---|---|\n")
        self.assertEqual(("rows", ["FAIL", "PASS"]), spec.spec_trace_rows(b))

    def test_line_start_word_without_colon_is_prose(self):
        self.assertIsNone(spec.spec_trace_rows("Spec-trace is coming later\n| R1 | x | PASS |"))

    def test_field_line_captioning_a_trace_table_keeps_the_body(self):
        body = "Spec-trace:\nZdroje: #1\nTabuľka:\n" + self.HDR + "| a | FAIL | x |\n"
        self.assertEqual(("rows", ["FAIL"]), spec.spec_trace_rows(body))

    def test_field_line_before_a_non_trace_table_ends_the_body(self):
        body = ("Spec-trace:\nZdroje: #1\nCI:\n| job | výsledok | dôkaz |\n|---|---|---|\n"
                "| a | FAIL | x |\n")
        self.assertEqual(("rows", []), spec.spec_trace_rows(body))

    def test_table_bearing_block_wins_over_an_earlier_bare_one(self):
        body = ("Spec-trace: summary below\n\nNote: x\n\n**Spec-trace (full):**\n"
                + self.HDR + "| a | FAIL | x |\n")
        self.assertEqual(("rows", ["FAIL"]), spec.spec_trace_rows(body))

    def test_list_budget_exhaustion_never_hides_a_later_table(self):
        chain = "".join("%s- Spec-trace: x\n" % ("  " * i) for i in range(300))
        body = chain + "\n- Spec-trace:\n  " + self.HDR.replace("\n|", "\n  |") + \
            "  | a | FAIL | x |\n\nSpec-trace: n/a — long enough reason here\n"
        self.assertEqual("FAIL", spec.spec_trace_rows(body)[1][-1])

    def test_rfrs_are_ordered_by_creation_not_by_list_order(self):
        v = spec.trace_verdict([_c(TRACE_FAIL, "2027-07-01T00:00:00Z", 2),
                                _c(TRACE_PASS, "2027-05-01T00:00:00Z", 1)])
        self.assertEqual(("fail-row", 2), (v[0], v.comment_id))

    def test_refs_are_deduplicated(self):
        self.assertEqual([4242, 7], spec.acceptance_refs("#4242 a #4242 b #07"))

    def test_multi_space_word_is_normalised(self):
        self.assertEqual("sedi to", spec.acceptance_word(
            "> Sedí   to?\n> ZbynekAI 3\n"))

    def test_enforce_and_the_detached_hook_call_agree(self):
        hook = GATE.read_text(encoding="utf-8")
        detached = "--sid \"$SID\" <<<\"$MSG\" >/dev/null 2>&1 & )" in hook
        self.assertEqual(not spec_question.ENFORCE, detached,
                         "the ENFORCE flip must make the hook call synchronous")


class RunnerRound4(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="airuleset-1250-r4-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.log = self.tmp / "log"

    def test_comments_come_from_the_canonical_repo_of_a_fork_clone(self):
        calls = []

        def run(argv):
            calls.append(argv)
            if argv[0] == "gh":
                return 0, json.dumps(_c(TRACE_PASS, "2099-01-01T00:00:00Z")), ""
            if "upstream" in argv:
                return 0, "git@github.com:canon/repo.git\n", ""
            if "origin" in argv:
                return 0, "https://github.com/fork/repo.git\n", ""
            return 1, "", ""
        spec_question.acceptance_check(ACCEPT_MSG, str(self.tmp), runner=run,
                                       log_path=str(self.log))
        gh = [a for a in calls if a[0] == "gh"]
        self.assertTrue(gh and "repos/canon/repo/issues/4242/" in gh[0][2], gh)

    def test_spent_budget_logs_the_remaining_refs_unreadable(self):
        msg = ACCEPT_MSG.replace("k #4242?", "k #4242, #4243?")
        clock = iter([0.0, 0.0, 5.0, 5.0, 5.0, 5.0])

        def run(argv):
            if argv[0] == "gh":
                return 0, json.dumps(_c(TRACE_PASS, "2099-01-01T00:00:00Z")), ""
            return 0, "https://github.com/o/r.git\n", ""
        with mock.patch.object(spec_question.time, "monotonic", lambda: next(clock)):
            spec_question.acceptance_check(msg, str(self.tmp), runner=run,
                                           log_path=str(self.log))
        log = self.log.read_text()
        self.assertIn("#4242 verdict=ok", log)
        self.assertIn("#4243 verdict=unreadable", log)
        self.assertIn("read budget spent", log)


class Runner(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="airuleset-1250-run-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.log = self.tmp / "spec-trace-gate.log"

    def _runner(self, comments, gh_rc=0):
        calls = []

        def run(argv):
            calls.append(argv)
            if argv[0] == "gh":
                if gh_rc:
                    return gh_rc, "", "HTTP 502: Bad Gateway"
                return 0, "\n".join(json.dumps(c) for c in comments), ""
            if "remote" in argv or "config" in argv:
                return 0, "https://github.com/o/r.git\n", ""
            return 1, "", ""
        return run, calls

    def _check(self, msg, runner, block=None):
        return spec_question.acceptance_check(
            msg, str(self.tmp), block=block, sid="s-1", runner=runner,
            log_path=str(self.log))

    def test_missing_trace_logs_with_context_but_never_blocks(self):
        """ENFORCE = False (the kill switch) logs every verdict, never blocks."""
        run, calls = self._runner([_c("READY-FOR-REVIEW no trace", "2027-01-01T00:00:00Z")])
        with mock.patch.object(spec_question, "ENFORCE", False):
            rc, msg = self._check(ACCEPT_MSG, run)
        self.assertEqual(0, rc)
        self.assertIn("#4242", msg)
        line = self.log.read_text()
        for token in ("#4242 verdict=missing", "mode=warn", "sid=s-1", "slug=o/r"):
            self.assertIn(token, line)
        self.assertTrue(any(a[0] == "gh" and "repos/o/r/issues/4242/comments" in a[2]
                            for a in calls), calls)

    def test_unparsable_gh_line_is_unreadable_not_missing(self):
        """A garbled line may be the RFR that carries the trace: judging the
        rest as `missing` would block on a read error."""
        good = json.dumps(_c("READY-FOR-REVIEW no trace", "2027-01-01T00:00:00Z"))

        def run(argv):
            if argv[0] == "gh":
                return 0, good + '\n{"id": 7, "body": "READY-FOR-REVIEW\n', ""
            return 0, "https://github.com/o/r.git\n", ""
        rc, _ = self._check(ACCEPT_MSG, run)
        self.assertEqual(0, rc)
        self.assertIn("#4242 verdict=unreadable", self.log.read_text())
        self.assertIn("unparsable", self.log.read_text())

    def test_no_git_history_read(self):
        run, calls = self._runner([_c(TRACE_PASS, "2099-01-01T00:00:00Z")])
        self._check(ACCEPT_MSG, run)
        self.assertFalse([a for a in calls if "log" in a], calls)

    def test_passing_trace_logs_ok_and_names_the_comment(self):
        run, _ = self._runner([_c(TRACE_PASS, "2099-01-01T00:00:00Z", 555)])
        rc, msg = self._check(ACCEPT_MSG, run)
        self.assertEqual((0, ""), (rc, msg))
        line = self.log.read_text()
        self.assertIn("#4242 verdict=ok", line)
        self.assertIn("comment=555", line)

    def test_non_acceptance_question_reads_nothing(self):
        run, calls = self._runner([])
        self.assertEqual((0, ""), self._check(DESIGN_MSG, run))
        self.assertEqual([], calls)
        self.assertFalse(self.log.exists())

    def test_refs_come_from_the_block_first(self):
        run, calls = self._runner([])
        block = "**Otázka — projekt x:** akceptácia #5151\n\n❓ NEEDS YOU: poslať?"
        self._check("Report: fixed #9999 and #8888.\n\n> Sedí to?\n> ZbynekAI 3\n\n" + block, run,
                    block=block)
        self.assertIn("#5151 ", self.log.read_text())
        self.assertNotIn("#9999", self.log.read_text())

    def test_gh_failure_is_logged_with_its_cause_and_fails_open(self):
        run, _ = self._runner([], gh_rc=1)
        rc, msg = self._check(ACCEPT_MSG, run)
        self.assertEqual(0, rc)
        line = self.log.read_text()
        self.assertIn("#4242 verdict=unreadable", line)
        self.assertIn("502", line)

    def test_enforce_flag_turns_a_bad_verdict_into_a_block(self):
        run, _ = self._runner([_c(TRACE_FAIL, "2099-01-01T00:00:00Z")])
        with mock.patch.object(spec_question, "ENFORCE", True):
            rc, msg = self._check(ACCEPT_MSG, run)
        self.assertEqual(2, rc)
        self.assertIn("FAIL", msg)
        self.assertIn("mode=enforce", self.log.read_text())

    def test_enforce_is_on_after_the_soak(self):
        self.assertTrue(spec_question.ENFORCE)

    def test_rotation_race_keeps_the_line(self):
        self.log.write_text("x" * (spec_question._LOG_MAX + 10))
        real = os.replace

        def lost_race(src, dst):
            real(src, dst)
            raise FileNotFoundError(src)
        with mock.patch.object(spec_question.os, "replace", lost_race):
            spec_question._log(str(self.log), "LINE-1250")
        self.assertIn("LINE-1250", self.log.read_text())


class HookBudget(unittest.TestCase):
    """The enforced check runs inside the Stop hook: its reads share the hook's
    timeout with every check before it (`--hook-start` = the hook's own start)."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="airuleset-1250-budget-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.log = self.tmp / "spec-trace-gate.log"

    def _runner(self):
        calls = []

        def run(argv):
            calls.append(argv)
            if argv[0] == "gh":
                return 0, json.dumps(_c(TRACE_PASS, "2099-01-01T00:00:00Z")), ""
            return 0, "https://github.com/o/r.git\n", ""
        return run, calls

    def test_hook_timeout_matches_the_installed_hook(self):
        cfg = json.loads((ROOT / "settings" / "hooks.json").read_text(encoding="utf-8"))
        found = [h.get("timeout") for grp in cfg["hooks"]["Stop"] for h in grp["hooks"]
                 if "stop-check-question-quality.sh" in h.get("command", "")]
        self.assertEqual([spec_question._HOOK_TIMEOUT_S], found)

    def test_notifier_waits_as_long_as_the_gate_may_decide(self):
        """Stop hooks run in parallel: notify-discord-pending.sh reads the
        question gate's block marker after its settle, and waits while the gate
        holds its pending marker -- for longer than the gate hook can run, so a
        live read is always waited for and only a killed hook's stale marker
        is not. The read keeps most of the hook budget, the rest stays for the
        shape checks after it."""
        src = (ROOT / "hooks" / "notify-discord-pending.sh").read_text(encoding="utf-8")
        age = re.search(r'\$\{ND_PENDING_MAX_AGE:-([0-9]+)\}', src)
        self.assertTrue(age, "the notifier no longer waits on the gate's pending marker")
        self.assertGreater(int(age.group(1)), spec_question._HOOK_TIMEOUT_S)
        # ... and short enough that settle + the longest wait + one send still
        # fit the notifier's own timeout (else a stale wait loses real pings)
        settle = re.search(r'sleep "\$\{ND_BLOCK_SETTLE:-([0-9]+)\}"', src)
        send = (ROOT / "hooks" / "notify-discord-send.sh").read_text(encoding="utf-8")
        curl_max = max(int(x) for x in re.findall(r"curl -s --max-time ([0-9]+)", send))
        cfg = json.loads((ROOT / "settings" / "hooks.json").read_text(encoding="utf-8"))
        nd_timeout = [h.get("timeout") for grp in cfg["hooks"]["Stop"] for h in grp["hooks"]
                      if "notify-discord-pending.sh" in h.get("command", "")]
        self.assertEqual(1, len(nd_timeout))
        own = 4     # the notifier's own bash, jq and gh start-ups on a loaded box
        self.assertLessEqual(int(settle.group(1)) + int(age.group(1)) + curl_max + own,
                             nd_timeout[0])
        self.assertGreaterEqual(spec_question._HOOK_TAIL_S, 0.75)
        self.assertGreaterEqual(spec_question._HOOK_TIMEOUT_S - spec_question._HOOK_TAIL_S,
                                3.5, "too little left for a paginated read under load")

    def test_decision_line_carries_the_hook_relative_time(self):
        """`t=+<s>s` = seconds since the hook started when the verdict was
        logged: how close the reads run to the hook timeout, on any box."""
        run, _ = self._runner()
        spec_question.acceptance_check(
            ACCEPT_MSG, str(self.tmp), runner=run, log_path=str(self.log),
            hook_start=time.time() - 1.0)
        m = re.search(r"#4242 verdict=ok .* t=\+([0-9]+\.[0-9]{2})s$",
                      self.log.read_text().strip())
        self.assertTrue(m, self.log.read_text())
        self.assertTrue(1.0 <= float(m.group(1)) < 3.0, m.group(1))

    def test_one_good_ticket_is_enough(self):
        """A question about #4242 that also mentions an older, never delivered or
        long closed ticket is a question about #4242."""
        def run(argv):
            if argv[0] != "gh":
                return 0, "https://github.com/o/r.git\n", ""
            body = TRACE_PASS if "/4242/" in " ".join(argv) else "READY-FOR-REVIEW no trace"
            return 0, json.dumps(_c(body, "2099-01-01T00:00:00Z")), ""
        for block, want in (("#4242, súvisí s #4300", 0), ("#4300", 2), ("#4300 a #4242", 0)):
            with self.subTest(block=block):
                rc, _ = spec_question.acceptance_check(
                    ACCEPT_MSG, str(self.tmp), block=block, runner=run, log_path=str(self.log))
                self.assertEqual(want, rc)

    def test_a_delivery_older_than_the_trace_rule_passes(self):
        """The handover text asks for a trace since 11.12.2026."""
        def run(argv):
            return 0, json.dumps(_c("READY-FOR-REVIEW no trace", "2026-12-10T10:00:00Z")) if argv[0] == "gh" \
                else "https://github.com/o/r.git\n", ""
        rc, _ = spec_question.acceptance_check(ACCEPT_MSG, str(self.tmp), runner=run, log_path=str(self.log))
        self.assertEqual(0, rc)
        self.assertIn("#4242 verdict=before-rule", self.log.read_text())

    def test_a_line_separator_in_a_comment_is_no_line_end(self):
        row = json.dumps(_c("READY-FOR-REVIEW no\x85trace", "2099-01-01T00:00:00Z"), ensure_ascii=False)
        rows, cause = spec_question._read_comments(4242, "o/r", str(self.tmp), lambda argv: (0, row + "\n", ""), 5)
        self.assertEqual((1, ""), (len(rows or []), cause))

    def test_no_hook_start_no_time_field(self):
        run, _ = self._runner()
        spec_question.acceptance_check(
            ACCEPT_MSG, str(self.tmp), runner=run, log_path=str(self.log))
        self.assertNotIn(" t=+", self.log.read_text())

    def test_spent_hook_budget_reads_nothing(self):
        run, calls = self._runner()
        rc, _ = spec_question.acceptance_check(
            ACCEPT_MSG, str(self.tmp), runner=run, log_path=str(self.log),
            hook_start=time.time() - 10)
        self.assertEqual(0, rc)
        self.assertFalse([a for a in calls if a[0] == "gh"], calls)
        self.assertIn("#4242 verdict=unreadable", self.log.read_text())
        self.assertIn("read budget spent", self.log.read_text())

    def test_read_timeout_is_what_the_hook_has_left(self):
        seen = []

        def fake_read(n, slug, cwd, runner, timeout):
            seen.append(timeout)
            return [_c(TRACE_PASS, "2099-01-01T00:00:00Z")], ""
        run, _ = self._runner()
        spent = spec_question._HOOK_TIMEOUT_S - spec_question._HOOK_TAIL_S - 1.0
        with mock.patch.object(spec_question, "_read_comments", fake_read):
            spec_question.acceptance_check(
                ACCEPT_MSG, str(self.tmp), runner=run, log_path=str(self.log),
                hook_start=time.time() - spent)
        left = spec_question._HOOK_TIMEOUT_S - spec_question._HOOK_TAIL_S - spent
        self.assertEqual(1, len(seen), seen)
        self.assertLessEqual(seen[0], left)
        self.assertGreater(seen[0], left - 0.5)
        self.assertLess(seen[0], spec_question._BUDGET_S)

    def test_fresh_hook_keeps_the_full_read_budget(self):
        seen = []

        def fake_read(n, slug, cwd, runner, timeout):
            seen.append(timeout)
            return [_c(TRACE_PASS, "2099-01-01T00:00:00Z")], ""
        run, _ = self._runner()
        with mock.patch.object(spec_question, "_read_comments", fake_read):
            spec_question.acceptance_check(
                ACCEPT_MSG, str(self.tmp), runner=run, log_path=str(self.log),
                hook_start=time.time())
        self.assertGreater(seen[0], spec_question._BUDGET_S - 0.5)
        self.assertLessEqual(seen[0], spec_question._BUDGET_S)

    def test_hook_start_reads_the_locale_comma(self):
        # bash's $EPOCHREALTIME uses the locale's decimal point (sk_SK: a comma)
        self.assertEqual(1734750000.5, spec_question._hook_start("1734750000,5"))
        self.assertEqual(1734750000.25, spec_question._hook_start("1734750000.25"))
        for bad in ("", "x", None, "nan", "inf", "-1"):
            self.assertIsNone(spec_question._hook_start(bad), bad)

    def test_capped_retry_logs_a_skip_and_reads_nothing(self):
        run, calls = self._runner()
        rc, _ = spec_question.acceptance_check(
            ACCEPT_MSG, str(self.tmp), runner=run, log_path=str(self.log), capped=True)
        self.assertEqual(0, rc)
        self.assertFalse([a for a in calls if a[0] == "gh"], calls)
        self.assertIn("#- verdict=skipped mode=enforce retry cap", self.log.read_text())

    def test_unexpected_error_is_logged_not_silent(self):
        def boom(*_a, **_k):
            raise RuntimeError("boom-1250")
        with mock.patch.object(spec_question, "acceptance_check", boom), \
                mock.patch.object(spec_question, "_default_log_path",
                                  lambda: str(self.log)), \
                mock.patch.object(sys, "stdin", mock.Mock(read=lambda: ACCEPT_MSG)), \
                mock.patch.object(sys, "stderr", mock.Mock()):
            rc = spec_question.main(["--acceptance", "--cwd", str(self.tmp), "--sid", "s-9"])
        self.assertEqual(0, rc)
        line = self.log.read_text()
        self.assertIn("verdict=error", line)
        self.assertIn("boom-1250", line)
        self.assertIn("sid=s-9", line)


class HookWiring(unittest.TestCase):
    """Drives the real Stop hook with a fake `gh` on PATH and a git repo whose
    origin names o/r."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="airuleset-1250-hook-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.home = self.tmp / "home"
        self.home.mkdir()
        self.repo = self.tmp / "repo"
        self.repo.mkdir()
        g = ["git", "-C", str(self.repo)]
        subprocess.run(g + ["init", "-q"], check=True)
        subprocess.run(g + ["remote", "add", "origin", "https://github.com/o/r.git"],
                       check=True)
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        self.comments = self.tmp / "comments.ndjson"
        self.delay = self.tmp / "delay"
        self.state = self.tmp / "state"      # the #1027 open-state read, OPEN by default
        self.probe = self.tmp / "probe"      # the gate's pending marker, seen by the read
        self.seen = self.tmp / "seen"
        self.seen_view = self.tmp / "seen-view"   # the same, at the #1027 read
        gh = self.bin / "gh"
        gh.write_text("#!/bin/bash\n"
                      "[ -s %s ] && sleep \"$(cat %s)\"\n"
                      "case \"$*\" in\n"
                      "  *issues/4242/comments*) [ -e \"$(cat %s)\" ] && echo present >> %s"
                      " || echo absent >> %s; cat %s ;;\n"
                      "  *'issue view 4242'*) [ -e \"$(cat %s)\" ] && echo present >> %s"
                      " || echo absent >> %s; [ -s %s ] && cat %s"
                      " || echo '{\"state\":\"OPEN\"}' ;;\n"
                      "  *) exit 1 ;;\n"
                      "esac\n" % (self.delay, self.delay, self.probe, self.seen,
                                  self.seen, self.comments, self.probe, self.seen_view,
                                  self.seen_view, self.state, self.state))
        gh.chmod(gh.stat().st_mode | stat.S_IXUSR)

    def _run(self, msg, comments, delay="", retries=None, present=False, hook_timeout="60"):
        """`hook_timeout`: a loaded box starts bash and python in more than the
        real 5 s, so only the tests about that budget keep it (None)."""
        self.comments.write_text("\n".join(json.dumps(c) for c in comments))
        self.delay.write_text(delay)
        sid = new_hook_sid(self, "test-1250", ["*test-1250-*"])
        self.pending = Path("/tmp/airuleset-question-quality-pending-%s" % sid)
        self.probe.write_text(str(self.pending))
        if retries is not None:
            Path("/tmp/airuleset-question-quality-block-%s" % sid).write_text(retries)
        if present:
            Path("/tmp/claude-user-active-%s" % sid).write_text("")
        payload = {"last_assistant_message": msg, "session_id": sid,
                   "cwd": str(self.repo)}
        env = {**os.environ, "HOME": str(self.home),
               "PATH": "%s:%s" % (self.bin, os.environ.get("PATH", ""))}
        if hook_timeout:
            env["AIRULESET_QQ_HOOK_TIMEOUT_S"] = hook_timeout
        return subprocess.run(["bash", str(GATE)], input=json.dumps(payload),
                              text=True, capture_output=True, env=env, timeout=60)

    def _log(self):
        p = self.home / ".claude" / "spec-trace-gate.log"
        return p.read_text() if p.exists() else ""

    def _logged_at(self):
        """The verdict line's hook-relative time (`t=+<s>s`)."""
        m = re.search(r" t=\+([0-9]+\.[0-9]+)s$", self._log().strip())
        self.assertTrue(m, self._log())
        return float(m.group(1))

    def _read_cut_at(self):
        """The gh timeout the check gave its read, from the decision line (0.0
        when the budget was spent before it): load-proof, unlike a wall time."""
        log = self._log()
        if "read budget spent" in log:
            return 0.0
        m = re.search(r"timed out after ([0-9.]+) seconds", log)
        self.assertTrue(m, log)
        return float(m.group(1))

    def test_acceptance_without_trace_is_logged_before_the_hook_returns(self):
        r = self._run(ACCEPT_MSG, [_c("READY-FOR-REVIEW no trace", "2099-01-01T00:00:00Z")])
        self.assertEqual(0, r.returncode, r.stderr)
        self.assertIn('"block"', r.stdout)
        self.assertNotIn("Spec-trace", r.stderr)
        self.assertIn("#4242 verdict=missing mode=enforce", self._log())

    def test_draft_above_the_question_head_is_seen(self):
        r = self._run(ACCEPT_MSG, [_c(TRACE_FAIL, "2099-01-01T00:00:00Z")])
        self.assertEqual(0, r.returncode, r.stderr)
        self.assertTrue(_wait_for(self.home / ".claude" / "spec-trace-gate.log",
                                  "#4242 verdict=fail-row"), self._log())

    def test_slow_gh_is_cut_by_the_read_deadline(self):
        t0 = time.monotonic()
        r = self._run(ACCEPT_MSG, [], delay="10", hook_timeout=None)
        took = time.monotonic() - t0
        self.assertEqual(0, r.returncode, r.stderr)
        self.assertNotIn('"block"', r.stdout)
        self.assertLess(took, 10)
        self.assertIn("#4242 verdict=unreadable mode=enforce", self._log())
        self.assertLessEqual(self._read_cut_at(), spec_question._BUDGET_S + 0.05)
        # the hook passes its start: the verdict time includes the cut read
        # (the deadline itself is pinned by the slow-siblings test's cut bound)
        self.assertGreaterEqual(self._logged_at(), self._read_cut_at())

    def test_enforced_workaround_block_still_fires_with_a_slow_gh(self):
        msg = ("Správa klientovi k #4242:\n\n> Dobrý deň, zatiaľ to spravte ručne. "
               "Sedí to?\n> ZbynekAI 3\n\n**Otázka — projekt odoo-erp (Granč):** "
               "poslať túto správu klientovi?\n\n- Poslať\n- Upraviť\n\n"
               "❓ NEEDS YOU: môžem poslať klientovi túto správu k #4242?")
        r = self._run(msg, [_c(TRACE_PASS, "2099-01-01T00:00:00Z")], delay="2")
        self.assertEqual(2, r.returncode, (r.stdout, r.stderr))
        self.assertIn("workaround", r.stderr.lower() + r.stdout.lower())
        # The slow trace read adds no latency to the #1027 block: it never runs.
        self.assertFalse(self.seen.exists(), self.seen.exists() and self.seen.read_text())
        self.assertEqual("", self._log())

    # --- the 21.12.2026 ENFORCE flip: the check runs synchronously and blocks.
    def _block_reason(self, r):
        self.assertEqual(0, r.returncode, r.stderr)
        self.assertTrue(r.stdout.strip(), "no Stop decision on stdout: %r, gate log: %r"
                        % (r.stderr, self._log()))
        out = json.loads(r.stdout)
        self.assertEqual("block", out.get("decision"), out)
        return out.get("reason", "")

    def test_acceptance_without_trace_blocks_the_stop(self):
        r = self._run(ACCEPT_MSG, [_c("READY-FOR-REVIEW no trace", "2099-01-01T00:00:00Z")])
        reason = self._block_reason(r)
        self.assertIn("Spec-trace", reason)
        self.assertIn("#4242", reason)
        self.assertIn("#4242 verdict=missing mode=enforce", self._log())

    def test_a_question_before_any_delivery_passes_and_is_logged(self):
        r = self._run(ACCEPT_MSG, [_c("Design: one paragraph", "2099-01-01T00:00:00Z")])
        self.assertEqual((0, ""), (r.returncode, r.stdout.strip()), r.stderr)
        self.assertIn("#4242 verdict=no-rfr mode=enforce", self._log())

    def test_decision_is_marked_pending_while_the_trace_is_read(self):
        """notify-discord-pending.sh waits on this marker, so a block that lands
        after its settle still suppresses the rejected draft's ping."""
        r = self._run(ACCEPT_MSG, [_c("READY-FOR-REVIEW no trace", "2099-01-01T00:00:00Z")])
        self._block_reason(r)
        self.assertEqual("present\n", self.seen.read_text())
        self.assertFalse(self.pending.exists())
        self.assertTrue(Path("/tmp/airuleset-question-quality-block-%s"
                             % self.pending.name.rsplit("pending-", 1)[1]).exists())

    def test_passing_question_clears_the_pending_marker(self):
        self._run(ACCEPT_MSG, [_c(TRACE_PASS, "2099-01-01T00:00:00Z")])
        self.assertEqual("present\n", self.seen.read_text())
        self.assertFalse(self.pending.exists())

    def test_fail_row_blocks_the_stop(self):
        r = self._run(ACCEPT_MSG, [_c(TRACE_FAIL, "2099-01-01T00:00:00Z")])
        self.assertIn("FAIL", self._block_reason(r))
        self.assertIn("#4242 verdict=fail-row mode=enforce", self._log())

    def test_stale_trace_blocks_the_stop(self):
        r = self._run(ACCEPT_MSG, [_c(TRACE_PASS, "2099-01-01T00:00:00Z", 1),
                                   _c("READY-FOR-REVIEW round 2", "2099-02-01T00:00:00Z", 2)])
        self.assertIn("#4242", self._block_reason(r))
        self.assertIn("#4242 verdict=stale mode=enforce", self._log())

    def test_passing_trace_lets_the_question_through(self):
        r = self._run(ACCEPT_MSG, [_c(TRACE_PASS, "2099-01-01T00:00:00Z", 77)])
        self.assertEqual(0, r.returncode, r.stderr)
        self.assertNotIn('"block"', r.stdout)
        self.assertIn("#4242 verdict=ok mode=enforce comment=77", self._log())

    def test_unreadable_ticket_fails_open_with_its_cause_logged(self):
        msg = ACCEPT_MSG.replace("#4242", "#4243")      # the fake gh fails for 4243
        r = self._run(msg, [])
        self.assertEqual(0, r.returncode, r.stderr)
        self.assertNotIn('"block"', r.stdout)
        self.assertIn("#4243 verdict=unreadable mode=enforce", self._log())
        self.assertIn("gh rc=1", self._log())

    def test_workaround_block_fires_before_the_trace_read(self):
        """The #1027 check runs first: its block costs no trace read at all."""
        r = self._run(ACCEPT_MSG.replace("> Sedí to?", "> Zatiaľ to spravte ručne. Sedí to?"),
                      [_c("READY-FOR-REVIEW no trace", "2099-01-01T00:00:00Z")], delay="2")
        self.assertEqual(2, r.returncode, (r.stdout, r.stderr))
        self.assertIn("workaround", r.stderr.lower())
        log = self.home / ".claude" / "spec-trace-gate.log"
        self.assertFalse(_wait_for(log, "verdict=", secs=3.5), self._log())

    def test_shape_checks_run_before_the_trace_read(self):
        """The local shape checks never wait behind the gh read: a question
        with no briefing is blocked for that, with no trace read at all."""
        msg = ACCEPT_MSG.replace("**Otázka — projekt odoo-erp (Granč, klientsky Odoo "
                                 "systém):** funkcia", "Funkcia")
        self.assertNotEqual(ACCEPT_MSG, msg)
        r = self._run(msg, [_c(TRACE_PASS, "2099-01-01T00:00:00Z")])
        self.assertIn("briefing", self._block_reason(r))
        self.assertFalse(self.seen.exists(), self.seen.exists() and self.seen.read_text())
        self.assertEqual("", self._log())

    def test_present_user_still_gets_the_trace_block(self):
        """An untraced acceptance question is wrong whoever is at the terminal."""
        r = self._run(ACCEPT_MSG, [_c("READY-FOR-REVIEW no trace", "2099-01-01T00:00:00Z")],
                      present=True)
        self.assertIn("#4242", self._block_reason(r))

    def test_pending_marker_covers_the_whole_question_gate(self):
        """Held from the hook's start, not only around the trace read: the
        sibling checks run first and can be slow too (the #1027 gh read here),
        and their blocks must also land before the notifier stops waiting."""
        r = self._run(ACCEPT_MSG.replace("> Sedí to?", "> Zatiaľ to spravte ručne. Sedí to?"),
                      [_c("READY-FOR-REVIEW no trace", "2099-01-01T00:00:00Z")])
        self.assertEqual(2, r.returncode, (r.stdout, r.stderr))
        self.assertEqual("present\n", self.seen_view.read_text())
        self.assertFalse(self.pending.exists())

    def test_slow_siblings_and_gh_stay_inside_the_hook_budget(self):
        """#1027 reads gh first (2.5 s here, the ticket is CLOSED so it passes);
        the trace read gets only what is left of the hook's 5 s budget."""
        self.state.write_text('{"state":"CLOSED"}')
        msg = ACCEPT_MSG.replace("> Sedí to?", "> Zatiaľ to spravte ručne. Sedí to?")
        r = self._run(msg, [_c("READY-FOR-REVIEW no trace", "2099-01-01T00:00:00Z")],
                      delay="2.5", hook_timeout=None)
        self.assertEqual(0, r.returncode, (r.stdout, r.stderr))
        self.assertNotIn('"block"', r.stdout)
        self.assertIn("#4242 verdict=unreadable mode=enforce", self._log())
        self.assertLessEqual(self._read_cut_at(), spec_question._HOOK_TIMEOUT_S
                             - spec_question._HOOK_TAIL_S - 2.5)

    def test_retry_cap_lets_the_question_through_and_logs_it(self):
        r = self._run(ACCEPT_MSG, [_c("READY-FOR-REVIEW no trace", "2099-01-01T00:00:00Z")],
                      retries="3")
        self.assertEqual(0, r.returncode, r.stderr)
        self.assertNotIn('"block"', r.stdout)
        self.assertIn("verdict=skipped mode=enforce retry cap", self._log())
        self.assertNotIn("#4242 verdict=", self._log())

    def test_marekai_signature_reaches_the_check(self):
        msg = ACCEPT_MSG.replace("> ZbynekAI 3", "> MarekAI 4")
        self._run(msg, [_c(TRACE_PASS, "2099-01-01T00:00:00Z")])
        log = self.home / ".claude" / "spec-trace-gate.log"
        self.assertTrue(_wait_for(log, "#4242 verdict=ok"), self._log())

    def test_accented_potvrd_reaches_the_check(self):
        msg = ("Správa klientovi k #4242:\n\n> Dobrý deň, výkaz je hotový.\n"
               "> ZbynekAI 3\n\n**Otázka — projekt odoo-erp:** poslať?\n\n"
               "- Áno\n- Nie\n\n❓ NEEDS YOU: Potvrď odoslanie?")
        self._run(msg, [_c(TRACE_PASS, "2099-01-01T00:00:00Z")])
        self.assertTrue(_wait_for(self.home / ".claude" / "spec-trace-gate.log",
                                  "#4242 verdict=ok"), self._log())

    def test_no_setsid_box_still_runs_the_check(self):
        tools = self.tmp / "nosetsid"
        tools.mkdir()
        (tools / "gh").symlink_to(self.bin / "gh")
        for name in ("bash", "jq", "python3", "grep", "sed", "awk", "cat", "tr", "tail",
                     "head", "printf", "date", "stat", "mkdir", "rm", "mv", "dirname",
                     "git", "cut", "wc", "env", "sha256sum", "md5sum", "basename", "sort",
                     "uniq", "find", "ls", "touch", "id", "tee", "timeout", "realpath",
                     "readlink", "hostname", "whoami", "flock", "sleep", "pgrep", "ps"):
            src = shutil.which(name)
            if src:
                (tools / name).symlink_to(src)
        self.comments.write_text(json.dumps(
            _c("READY-FOR-REVIEW no trace", "2099-01-01T00:00:00Z")) + "\n")
        sid = new_hook_sid(self, "test-1250", ["*test-1250-*"])
        payload = {"last_assistant_message": ACCEPT_MSG, "session_id": sid,
                   "cwd": str(self.repo)}
        env = {**os.environ, "HOME": str(self.home), "PATH": str(tools),
               "AIRULESET_QQ_HOOK_TIMEOUT_S": "60"}
        r = subprocess.run([str(tools / "bash"), str(GATE)], input=json.dumps(payload),
                           text=True, capture_output=True, env=env, timeout=60)
        self.assertEqual(0, r.returncode, r.stderr)
        self.assertIn('"block"', r.stdout)
        self.assertIn("#4242 verdict=missing mode=enforce", self._log())
        self.assertNotIn("setsid", self._log())

    def test_design_question_writes_no_decision(self):
        r = self._run(DESIGN_MSG, [])
        self.assertEqual(0, r.returncode, r.stderr)
        self.assertEqual("", self._log())


if __name__ == "__main__":
    unittest.main()
