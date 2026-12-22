"""#1461 (owner 22.12.2026, "v mikrotik nlm vyskakuje stale blby hook!"): a
`✅ DONE:` line that says a ticket was closed is a status, not a completion
report. The template is asked for only when the line claims work."""
import json
import os
import subprocess
import tempfile
import unittest
import uuid
from pathlib import Path

HOOK = Path(__file__).resolve().parents[1] / "hooks" / "stop-check-prose-violations.sh"

# shapes of the lines refused on dev1 in the 14 days before the change
STATUS = (
    "✅ DONE: #6 a #10 zavreté, #33 a #34 čakajú na tlač a na návrat switcha, v pätičke je 0",
    "✅ DONE: #7 je uzavretý, ostáva len #8 so zapojením routrov",
    "✅ DONE: mapa zelená, #94 zavretý, meranie zapísané na #92",
    "✅ DONE: #45 a #46 sú zavreté, #41 čaká na nasadenie v nedeľu",
    "✅ DONE: #45 je nenasadené, čaká na okno",
    "✅ DONE: #12 vyriešený, #13 closed as a duplicate",
)
DELIVERED = (
    "✅ DONE: #1400 a #1408 hotové",
    "✅ DONE: #41 opravené",
    "✅ DONE: #6 zavretý a nasadený vo verzii 1.2.3",
    "✅ DONE: #6 a #10 nasadené",
    "✅ DONE: #41 zmergnuté -> v1.2.3",
    "✅ DONE: #41 zmergované do main",
    "✅ DONE: #41 merged and deployed",
    "✅ DONE: #1393 odovzdané gatekeeperovi",
)


class ReportOnlyOnDelivery(unittest.TestCase):
    def _refused(self, line, locale):
        sid = "delivery-%s" % uuid.uuid4().hex[:12]
        self.addCleanup(lambda: Path("/tmp/airuleset-stop-block-" + sid).unlink(missing_ok=True))
        with tempfile.TemporaryDirectory(prefix="airuleset-1461-home-") as home:
            r = subprocess.run(
                ["bash", str(HOOK)], capture_output=True, text=True, timeout=300,
                input=json.dumps({"session_id": sid, "last_assistant_message":
                                  "Stav tiketov v pätičke.\n\n" + line}),
                env={**os.environ, "HOME": home, "LC_ALL": locale})
        self.assertEqual(r.returncode, 0, r.stderr[-300:])
        return "canonical '## ✅ Work Complete' heading" in r.stdout

    def test_a_ticket_status_is_not_a_report(self):
        for line in STATUS:
            for locale in ("C.UTF-8", "C"):
                with self.subTest(line=line, locale=locale):
                    self.assertFalse(self._refused(line, locale))

    def test_delivered_work_still_needs_the_report(self):
        for line in DELIVERED:
            for locale in ("C.UTF-8", "C"):
                with self.subTest(line=line, locale=locale):
                    self.assertTrue(self._refused(line, locale))


if __name__ == "__main__":
    unittest.main()
