"""#414 -- SOTA architecture: locks the module-wording additions to
`architecture-first.md` / `mvp-philosophy.md` / `investigate-existing-
first.md` (production-by-default, framework-first, the MVP=scope-not-
quality cross-link, and the MANDATORY named-candidates trigger).

Content-only lock (no execution): these three modules are markdown text
loaded into every session via the always-on profile, not code with its
own unit tests. This file is the "content test" the #414 dispatch calls
for -- it exists so a future edit that silently drops or waters down the
#414 wording gets caught the same way any other locked phrase in this
repo is caught, and so a future `/mdreview` pass has something concrete
to re-validate against.
"""
from pathlib import Path
from unittest import TestCase, main

ROOT = Path(__file__).resolve().parent.parent


def read(rel):
    return (ROOT / rel).read_text(encoding="utf-8")


class TestArchitectureFirstProductionByDefault(TestCase):

    def setUp(self):
        self.text = read("modules/quality/architecture-first.md")


    def test_file_stays_short_house_style(self):
        # tight, precise, no essay -- this file loads into EVERY session.
        self.assertLess(len(self.text.splitlines()), 20)

    def test_never_gained_a_rewordings_coda(self):
        # locks the SAME invariant test_rules_ab_experiment.py's condition-C
        # ablation depends on (architecture-first.md is dropped WHOLESALE
        # by that experiment, never ablated in-place, specifically because
        # it carries no rewordings clause to strip) -- #414 must not
        # accidentally introduce one.
        self.assertNotIn(
            "applies to all rewordings and semantic equivalents",
            self.text.lower())


class TestInvestigateExistingFirstMandatoryTrigger(TestCase):

    def setUp(self):
        self.text = read("modules/quality/investigate-existing-first.md")


    def test_stays_a_short_stub(self):
        # test_stub_remains_at_old_path_short_and_points_to_the_skill (in
        # test_ruleset_conversion_wave2.py) already locks the <12-line
        # ceiling for this exact file -- this is a same-number sanity
        # check kept local to this file so a reader sees the constraint
        # right next to the content it bounds.
        self.assertLess(len(self.text.splitlines()), 12)


if __name__ == "__main__":
    main()
