"""#1531 (owner, 22.12.2026): "ma nejaky claude ziada aby som zapisoval commenty do issue! s tym nesuhlasiim"."""
import json
import os
import subprocess
import sys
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
                     "Čaká na tvoj komentár v issue.", "Pridaj komentár na GitHub.", "**Odpovedz** v úlohe zbynekdrlik/x#5."):
            self.assertIsNotNone(sends_to_ticket(text), text)

    def test_a_message_that_sends_nowhere(self):
        for text in ("Napíš mu: **pozri ticket 486**.", "Otvor jeho session a napíš jej „odpíš na ticket #486“.",
                     "Napíš 1 a zapíšem to na ticket.", "Tvoju odpoveď som zapísal na ticket #5.",
                     "Potvrdíš, že v úlohe #12 ostane stará cena?", "Schváliš text do úlohy Sieťka?",
                     "❓ NEEDS YOU: schváliš odpoveď klientovi do úlohy #1010?", "Potvrď prihlásenie na GitHube kódom.",
                     "Zapíšem to na ticket #5 a odpovedz mi číslom.", "> napíšte nám do úlohy #12\n\n❓ NEEDS YOU: môžem poslať?",
                     "Strop zmeníš na https://github.com/settings/billing/budgets, potom mi napíš.",
                     "Ak ich chceš priamo na tikete, napíš a pridám ich tam.", "Mám to na tickete, odpovedz, keď stihneš.",
                     "Pokyn `odpovedz na tickete #5` už v pravidlách nie je.", "Nasadiť #12 a #13?"):
            self.assertIsNone(sends_to_ticket(text), text)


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

    def test_it_lets_go_after_three_refusals(self):
        sid = self.session()
        self.assertEqual([self.stop("Potvrď to v #12.\n\n✅ DONE: x", sid).returncode for _ in range(4)], [2, 2, 2, 0])


if __name__ == "__main__":
    unittest.main()
