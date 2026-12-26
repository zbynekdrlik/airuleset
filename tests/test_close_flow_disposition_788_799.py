"""#788 + #799 — fleet close-flow: tacit-acceptance closure + TTL-hide disposition.

These two bundled tickets edit the SAME close-flow passage in
`skills/odoo-client-messaging/handover-compose.md` and the `· W N` bullet of the
always-on `modules/core/statusline-vocabulary.md`.

  #788 — after the #627 closing note, the thread is SELF-HIDDEN on a TTL
         (odoo-erp#5630 `company_base_close_hide_at` primitive), NEVER archived
         (`active=False`); archival stays only as fallback/gk cleanup. A client
         reply mid-TTL DISARMS the hide.
  #799 — a delivered+reminded client thread that stays silent N=3 working days
         is closed TACITLY (`Acceptance-tacit:` citation) with the closing note
         as the last message; disposition is DEFERRED to #788's TTL-hide, never
         hardcoded "archív". Plus a standing `template:<type>` owner-approval
         grant for the two mechanical message types.

Window-teeth (#500/#532/#573): each operative bullet is located by a UNIQUE
start anchor and bounded at the next `- **`, so a partial revert of one bullet's
operative tokens fails its own lock.
"""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

# #859 batch 3: the deep W-bullet state-machine detail (incl. the #799 tacit
# terminal clause this class locks) moved to this companion.
STATUS_DEEP2 = ROOT / "skills" / "statusline-vocabulary-deep" / "DEEP-2.md"


def _line_with(text, finder):
    for ln in text.splitlines():
        if finder in ln:
            return ln
    return ""


class TestStatuslineTacitTerminal(unittest.TestCase):
    def test_W_bullet_names_tacit_terminal(self):
        # #859 batch 3: moved to companion
        text = STATUS_DEEP2.read_text(encoding="utf-8")
        line = _line_with(text, "**Delivered and silent: tacit acceptance.**")
        self.assertTrue(line, "the tacit-terminal clause must be a single line")
        for tok in ("one reminder", "3 working days", "`Acceptance-tacit:`",
                    "closing note", "No second reminder"):
            self.assertIn(tok, line,
                          "W bullet lost tacit-terminal token %r" % tok)

    def test_points_at_handover_compose_for_mechanics(self):
        # #859 batch 3: moved to companion
        text = STATUS_DEEP2.read_text(encoding="utf-8")
        line = _line_with(text, "**Delivered and silent: tacit acceptance.**")
        self.assertIn("skills/odoo-client-messaging/handover-compose.md", line)


if __name__ == "__main__":
    unittest.main()
