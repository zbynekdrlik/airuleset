"""#1461 (owner 22.12.2026, "v mikrotik nlm vyskakuje stale blby hook!"): a
`✅ DONE:` line that says a ticket was closed is a status, not a completion
report. The template is asked for only when the line claims work."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from gates import doneline  # noqa: E402

HOOK = ROOT / "hooks" / "stop-check-prose-violations.sh"

# the first ones are shapes of lines refused on dev1 in the 14 days before
STATUS = (
    "#6 a #10 zavreté, #33 a #34 čakajú na tlač a na návrat switcha, v pätičke je 0",
    "#7 je uzavretý, ostáva len #8 so zapojením routrov",
    "mapa zelená, #94 zavretý, meranie zapísané na #92",
    "#237 je hotový lokálne na dev, push od 18.12.; #228 čaká tiež",
    "#45 a #46 sú zavreté, Poprad (#41 a služba 0.2.43) čaká na zapnutie",
    "#45 a #46 sú zavreté, #41 čaká na nasadenie v nedeľu",
    "#45 je nenasadené, čaká na okno",
    "#45 ešte nie je nasadené, čaká na okno",
    "#45 bude nasadené v nedeľu ráno",
    "#41 zavretý, #42 čaká na odovzdanie",
    "#41 čaká na zmergovanie PR",
    "#41 zavretý, vetva ostáva nezmergovaná",
    "#41 neopravené, čaká na dodávateľa",
    "#41 ešte nie je opravené",
    "#33 čaká, kým bude hotový kábel",
    "#88 rieši pohotovostný režim",
    "#41 čaká na zhotoviteľa",
    "#12 vyriešený, #13 closed as a duplicate",
    "#41 closed, not implemented",
    "#41 not deployed yet, waits for Sunday",
    "#41 will be deployed on Sunday",
    "#41 is still unmerged",
    "#77 needs a fixed IP from the provider",
    "#10 zavretý, meranie z 22.12.2026 je na tikete",
    "#10 zavretý, router je 10.77.9.21",
    "na PROD beží v1.2.3 (#41)",
    "odpovedané na otázku o #123",
    "#41: oprava je v PR, PROD má stále v1.2.2",
    "#41: the fix is in the PR, PROD still runs v1.2.2",
    "#10 zavretý, na PROD sa chyba za 7 dní neukázala",
    "#13 closed as a duplicate, PROD is healthy",
    "nasadenie #41 na PROD je naplánované na nedeľu",
    "#41 nebolo nasadené",
    "#41 má byť nasadené v nedeľu",
    "#41 zavretý, #42 príde po nasadení #44",
    "#41 cannot be merged",
    "#41 isn’t deployed",
    "#41 is to be deployed",
    "#41 ešte nie je opravené a nasadené",
    "#41 waits to be reviewed and merged",
    "#45 čaká, kým je #44 nasadený",
)
DELIVERED = (
    "#1400 a #1408 hotové, ako v poslednom súhrne",
    "#6 zavretý a nasadený vo verzii 1.2.3",
    "#41 zmergnuté -> v1.2.3",
    "#41 merged and deployed",
    "#1393 (kiosk) odovzdané na review, nič ďalšie nečaká",
    "#41 opravené",
    "#41 opravene",
    "#6 a #10 nasadené, #11 čaká",
    "#11 ešte nie je nasadené, #10 je hotové",
    "5 tiketov nasadených: #6, #7, #8, #9, #10",
    "#41 s nasadenou opravou beží na PROD",
    "nasadenie #41 dokončené, PROD ukazuje v1.2.3",
    "#41 vyriešený, oprava beží na PROD",
    "#41 closed, the fix is live in v1.2.3",
    "#41 zmergované do main",
    "#41 zmergol som do main",
    "#41 fixed",
    "#41 nasadené na PROD. #42 čaká na tlač.",
    "#41 nasadené na PROD (#42 čaká na tlač)",
    "#41 closed, the fix is live in production",
    "#41 redeployed",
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

    def test_the_hook_lets_a_status_pass_and_refuses_bare_delivery(self):
        for lines, refused in ((STATUS[:3] + STATUS[7:8], False), (DELIVERED[:5], True)):
            for line in lines:
                for locale in ("C.UTF-8", "C"):
                    with self.subTest(line=line, locale=locale):
                        self.assertIs(self._refused("✅ DONE: " + line, locale), refused)

    def test_a_ticket_status_claims_no_work(self):
        for line in STATUS:
            with self.subTest(line=line):
                self.assertFalse(doneline.claims_work("✅ DONE: " + line))

    def test_delivered_work_is_claimed(self):
        for line in DELIVERED:
            with self.subTest(line=line):
                self.assertTrue(doneline.claims_work("✅ DONE: " + line))


if __name__ == "__main__":
    unittest.main()
