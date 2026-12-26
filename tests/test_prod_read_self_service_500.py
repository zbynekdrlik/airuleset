"""#500 — "what's on PROD?" is a SELF-SERVICE question, never a first-choice
UNVERIFIED / hand-off for a prod-STATE READ.

Origin: streams (subdev + gatekeeper) repeatedly wrote "neviem overiť PROD" /
UNVERIFIED / GATEKEEPER-ACTION for a prod READ, though every stream has a
self-service path to any prod fact — the read-only channel + a FRESH COPY of
prod (`REFRESH-DEV-BOX-FROM-PROD: <stream>`, #473). Live incident: odoo-erp
#3997, montalu2, 2026-08-15 — the session twice wrote "membership on PROD I
cannot verify", once after a single HTTP 500 whose body it never read, never
once considering the fresh prod copy that exists for exactly this.

These lock the doctrine on the TWO surfaces those sessions actually LOAD (a
surface they never load is a dead letter, #91): the always-on
`autonomous-verification.md` (the topic owner — loaded by every stream worker
AND the gatekeeper) and the `autopilot-worker` agent def (every dispatched
worker). The review procedure itself is odoo-erp's own file.

Teeth per #498 ("a window that also carries the why-prose has no teeth against
a partial revert of the operative line"): each operative fact is asserted on
its OWN line, found by a token UNIQUE to that line — never a coarse window
alone. `_teeth` requires ONE physical line to carry the finder AND every
co-token, so reverting that line to the bug removes the finder+co-tokens
together and the assertion fails. Whole-file assertions stay too (they catch a
FULL deletion). Each teeth was mutation-verified by hand (cp-backup / revert the
operative line / confirm the test FAILS / cp-restore, never `git checkout` on
uncommitted work, #488).
"""
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
AUTOVERIFY = ROOT / "modules" / "core" / "autonomous-verification.md"
AUTOVERIFY_DEEP = ROOT / "skills" / "autonomous-verification-deep" / "DEEP.md"
WORKER = ROOT / "agents" / "autopilot-worker.md"

# the repo-parameterised fresh-copy trigger the whole doctrine points at (#473);
# its presence on a surface is what makes the self-service answer concrete rather
# than an abstract "verify it yourself".
REFRESH_TRIGGER = "REFRESH-DEV-BOX-FROM-PROD"


def read(p):
    return p.read_text(encoding="utf-8")


def norm(s):
    return " ".join(s.split())


class _TeethMixin:
    def _teeth(self, text, finder, *cotokens):
        """Assert ONE physical line carries `finder` AND every co-token — the
        #498-safe operative-line lock. Reverting that line to the bug drops the
        finder+co-tokens together, so this fails; a why-prose line elsewhere
        that merely mentions `finder` cannot satisfy it without the co-tokens."""
        lines = [ln for ln in text.splitlines() if finder in ln]
        self.assertTrue(
            lines, "finder %r not found (operative line reverted?)" % finder)
        self.assertTrue(
            any(all(c in ln for c in cotokens) for ln in lines),
            "no single line carries %r AND all of %r" % (finder, cotokens))


class TestAutonomousVerificationDoctrine(_TeethMixin, unittest.TestCase):
    def setUp(self):
        self.t = read(AUTOVERIFY) + "\n" + read(AUTOVERIFY_DEEP)
        self.n = norm(self.t)

    def test_subsection_header_present(self):
        # the doctrine has its own canonical home in the topic-owning module
        self.assertIn("self-service question", self.t)
        self.assertIn("self-service", self.n.lower())

    def test_fresh_copy_fallback_names_the_trigger(self):
        # teeth: the universal-fallback line carries the concrete refresh trigger
        self._teeth(self.t, "universal fallback", REFRESH_TRIGGER)
        self.assertIn(REFRESH_TRIGGER, self.t)

    def test_unverified_for_a_read_is_the_last_choice(self):
        # teeth: UNVERIFIED / hand-off for a prod read is LAST, never first
        self._teeth(self.t, "last choice", "UNVERIFIED", "prod read")

    def test_read_is_not_an_un_exercisable_code_path(self):
        # teeth: the distinction line — a "can't verify prod state" hand-off is
        # itself a FINDING, split from a legitimate un-exercisable code PATH
        self._teeth(self.t, "comes back as a finding", "code path", "UNVERIFIED: <path>")


class TestAutopilotWorkerPointer(_TeethMixin, unittest.TestCase):
    def setUp(self):
        self.t = read(WORKER)

    def test_trigger_present_on_the_worker_surface(self):
        self.assertIn(REFRESH_TRIGGER, self.t)


if __name__ == "__main__":
    unittest.main()
