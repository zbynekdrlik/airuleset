"""#1531 (owner, 22.12.2026): "ma nejaky claude ziada aby som zapisoval commenty do issue! s tym nesuhlasiim"."""
import json
import os
import subprocess
import sys
import time
import unittest
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from _hook_state_cleanup import MODULE_HOOK_HOME, sweep_session_files  # noqa: E402
from gates.answerplace import sends_to_ticket  # noqa: E402

PZ = ("Stránka je pripravená, ale nedá sa na ňu dostať bez prihlasovacieho systému, ktorý závisí od tvojho potvrdenia "
      "v airuleset#1525.\n\n❓ NEEDS YOU: Potvrdíš v úlohe https://github.com/zbynekdrlik/airuleset/issues/1525 že "
      "stránka môže byť dostupná z internetu za prihlásením?")


class Pattern(unittest.TestCase):
    def test_a_message_that_sends_the_owner_to_a_ticket(self):
        for text in (PZ, PZ.split("❓")[0], PZ.split("\n\n")[1], "Napíš komentár do issue #12.", "Odpíš mi prosím na tickete #12.",
                     "Potvrď to v #12, potom pokračujem.", "Na tickete #12 mi potvrď, ktorú cenu použiť.",
                     "Stačí napísať áno do ticketu.", "Môžeš to schváliť priamo na tickete devbridge#217?",
                     "Čaká na tvoj komentár v issue.", "Pridaj komentár na GitHub.", "**Odpovedz** v úlohe zbynekdrlik/x#5.",
                     "Potvrď, prosím, v tickete #12, že cena platí.", "Daj vedieť v tickete #12.",
                     "Potvrdíš v úlohe [airuleset#1525](https://github.com/zbynekdrlik/airuleset/issues/1525)?",
                     "Čaká na tvoje schválenie priamo v tickete #12.", "> citát klienta\n\nPotvrď to v #12."):
            self.assertIsNotNone(sends_to_ticket(text), text)

    def test_a_message_that_sends_nowhere(self):
        for text in ("Napíš mu: **pozri ticket 486**.", "Otvor jeho session a napíš jej „odpíš na ticket #486“.",
                     "Napíš 1 a zapíšem to na ticket.", "Tvoju odpoveď som zapísal na ticket #5.",
                     "Potvrdíš, že v úlohe #12 ostane stará cena?", "Schváliš text do úlohy Sieťka?",
                     "❓ NEEDS YOU: schváliš odpoveď klientovi do úlohy #1010?", "Potvrď prihlásenie na GitHube kódom.",
                     "Zapíšem to na ticket #5 a odpovedz mi číslom.", "> napíšte nám do úlohy #12\n\n❓ NEEDS YOU: môžem poslať?",
                     "Strop zmeníš na https://github.com/settings/billing/budgets, potom mi napíš.",
                     "Ak ich chceš priamo na tikete, napíš a pridám ich tam.", "Mám to na tickete, odpovedz, keď stihneš.",
                     "Pokyn `odpovedz na tickete #5` už v pravidlách nie je.", "Nasadiť #12 a #13?",
                     # the review of 22.12.2026: ordinary sentences the first version refused
                     "Odpovedz číslom — zapíšem to na ticket.", "Napíš 1 — zapíšem to na ticket #5.", "Odpovedz tu – nie na tickete.",
                     "Čaká na tvoju odpoveď k airuleset#1525 (adresa stránky).", "Čaká na tvoju odpoveď na #12.",
                     "Odpovedz na otázku k #12 číslom.", "Napíš mi rozhodnutie k #1515.", "Vyjadri sa k #12.",
                     "Keď odpovieš na #12, nasadím to.", "Môžeš schváliť text odpovede v tickete #12?",
                     "Môžeš schváliť odpoveď klientovi do úlohy #1010?", "Môžeš mi potvrdiť cenu v #12?",
                     "Odpovedz Websupportu na ticket, že súhlasíš s presunom."):
            self.assertIsNone(sends_to_ticket(text), text)

    def test_a_long_message_stays_cheap(self):
        for text in ("„" * 100_000, "„slovo " * 16_000, '"' * 99_999, "[" * 100_000, "na ticket " * 10_000, "napíš mi " * 11_000):
            start = time.monotonic()
            sends_to_ticket(text)
            self.assertLess(time.monotonic() - start, 2, text[:10])


class Hook(unittest.TestCase):
    def stop(self, message, sid):
        return subprocess.run(["bash", str(ROOT / "hooks/stop-check-question-quality.sh")], text=True, capture_output=True,
                              timeout=60, input=json.dumps({"session_id": sid, "last_assistant_message": message}),
                              env={**os.environ, "HOME": MODULE_HOOK_HOME})

    def session(self):
        sid = "ap1531-%s" % uuid.uuid4().hex[:10]
        self.addCleanup(sweep_session_files, sid)
        return sid

    def test_the_owner_at_the_terminal_is_spared_too(self):
        sid = self.session()
        Path("/tmp/claude-user-active-%s" % sid).write_text("")
        for message in (PZ, "Hotovo, potvrď to v #12.\n\n✅ DONE: hotovo"):
            p = self.stop(message, sid)
            self.assertEqual(p.returncode, 2, message)
            self.assertIn("odpovedá len tu v chate", p.stderr)

    def test_the_same_words_are_refused_three_times_and_never_again(self):
        sid = self.session()
        self.assertEqual([self.stop("Potvrď to v #12.\n\n✅ DONE: x", sid).returncode for _ in range(5)], [2, 2, 2, 0, 0])

    def test_a_refusal_does_not_use_up_the_limit_of_the_shape_check(self):
        sid = self.session()
        for _ in range(3):
            self.stop("Potvrď to v #12.\n\n✅ DONE: x", sid)
        self.assertIn("no briefing", self.stop("❓ NEEDS YOU: mám to nasadiť?", sid).stdout)


if __name__ == "__main__":
    unittest.main()
