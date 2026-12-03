"""#1306: montalu is gone (owner 11.11.2026); the leftovers go, the capability stays.

Owner 3.12.2026: remove what is montalu-only, but meeting-analysis must stay
usable for future video meetings, so the ERP biasing context remains (generic
Money/Odoo vocabulary) and only the client's own words leave it.
"""
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "skills" / "meeting-analysis" / "scripts"))

import asr_contract  # noqa: E402
import transcribe_soniox  # noqa: E402


class RegistryHasNoMontalu(unittest.TestCase):
    def test_no_montalu_project_rows(self):
        reg = json.loads((ROOT / "projects-registry.json").read_text(encoding="utf-8"))
        self.assertEqual([r["name"] for r in reg if "montalu" in json.dumps(r)], [])


class MeetingAnalysisStaysGeneric(unittest.TestCase):
    CLIENT_WORDS = ("montalu", "pergola", "žalúzia")

    def test_the_erp_vocabulary_carries_no_client_words(self):
        terms = " ".join(asr_contract.ERP_TERMS).lower()
        text = json.dumps(transcribe_soniox.ERP_CONTEXT, ensure_ascii=False).lower()
        for w in self.CLIENT_WORDS:
            self.assertNotIn(w, terms)
            self.assertNotIn(w, text)

    def test_the_erp_context_still_works(self):
        self.assertIn("Odoo", asr_contract.ERP_TERMS)
        self.assertIn("faktúra", asr_contract.ERP_TERMS)
        self.assertEqual(asr_contract.context_terms("erp"), asr_contract.ERP_TERMS)
        self.assertTrue(transcribe_soniox.ERP_CONTEXT["text"])


if __name__ == "__main__":
    unittest.main()
