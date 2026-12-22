"""The owner-court check reads the question, not the report above it or the status line below it (#1461)."""
import unittest
from unittest import mock as m

import cli_quals
import gates.questionscope as qs
from tests.test_question_scope_1025 import _payload


class TestOnlyTheQuestionCounts(unittest.TestCase):
    """wall-bridge 22.12.2026: the question was about a restart, `#38` stood in the
    `⏳ WORKING:` line. On dev1 197 of 279 refusals named a ticket outside the question."""
    ASK = ("**Otázka — projekt wall-bridge (TV stena):** Ovládač grafiky sa zresetoval.\n\n"
           "• reštartovať (odporúčam)\n• nereštartovať\n\n"
           "❓ ASKED: môžem reštartovať počítač resolume-snv?")

    def refused(self, msg):
        with m.patch.object(cli_quals, "question_ticket_in_u", return_value="not_in_u"):
            return qs.decide(_payload(msg), u_count_fn=lambda c: 0)[0]

    def test_a_ticket_in_the_status_line_or_the_report_is_not_the_subject(self):
        self.assertFalse(self.refused(self.ASK + "\n\n⏳ WORKING: inštalácia opravy na SNV (#38)"))
        self.assertFalse(self.refused("Hotové je #12 (motor).\n\n" + self.ASK))
        self.assertFalse(self.refused("Hotové je #12.\n\n❓ ASKED: môžem reštartovať?\n\n⏳ WORKING: #38"))

    def test_a_ticket_in_the_question_still_counts(self):
        self.assertTrue(self.refused(self.ASK.replace("zresetoval.", "zresetoval (#38).")))
        self.assertTrue(self.refused("Hotovo.\n\n❓ ASKED: zavrieť #38?\n\n⏳ WORKING: testy"))

    def test_a_plain_or_lowercase_head_opens_the_question_too(self):
        for head in ("Otázka — projekt", "**otázka — projekt"):
            msg = self.ASK.replace("**Otázka — projekt", head).replace("zresetoval.", "zresetoval (#38).")
            self.assertTrue(self.refused("Hotovo.\n\n" + msg), head)

    def test_release_words_in_a_status_line_are_not_a_release_question(self):
        self.assertFalse(self.refused(self.ASK + "\n\n⏳ WORKING: beží deploy-prod pre odoo"))
        self.assertTrue(self.refused("❓ ASKED: deploy-prod padol na startup_failure, čo teraz?"))


if __name__ == "__main__":
    unittest.main()
