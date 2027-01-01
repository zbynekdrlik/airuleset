"""The meeting-analysis skill redacts customer names while writing (#576), fits
whole into the injector, and lets only the mechanical phases be dispatched."""
import re
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
SKILL = REPO / "skills" / "meeting-analysis" / "SKILL.md"
INJECT_HOOK = REPO / "hooks" / "inject-situational-rule.sh"


def _body():
    return SKILL.read_text(encoding="utf-8")


class RedactionRule(unittest.TestCase):
    """Customer names are redacted while writing; codes and our own names stay."""

    FACTS = (
        "**Redact the customer while you write.**",
        "Every name of a customer's person or company becomes `[redigované]` in the "
        "moment you write the line, also in verbatim text",
        "Keep order and document codes (ZAK/OP/PV), dimensions, quantities, statuses and labels",
        "keep the names of our own side (team, products, vendors)",
        "**Redaction check.** Search every file you produced for a customer's name "
        "and redact what you find.",
    )

    def test_the_skill_states_the_redaction_rule(self):
        norm = re.sub(r"\s+", " ", _body())
        for fact in self.FACTS:
            with self.subTest(fact=fact):
                self.assertIn(fact, norm)

    def test_the_final_check_comes_before_the_report(self):
        body = _body()
        phase5 = body[body.index("## Phase 5"):body.index("## Phase 6")]
        self.assertLess(phase5.index("before you report"),
                        phase5.index("**Redaction check.**"))


def _hook_strip_frontmatter():
    """Extract and exec the REAL `strip_frontmatter` from the hook, so the
    guard below measures EXACTLY what the injector measures — never a
    hand-typed re-implementation of the stripping (the #498 discipline:
    drive the real hook, not a guess at its rules). The injector truncates
    `strip_frontmatter(fh.read()).strip()`, i.e. the body WITHOUT the YAML
    frontmatter — so counting the whole file (frontmatter included) would
    over-count by ~500 chars and demand a cut the injector never needs."""
    src = INJECT_HOOK.read_text(encoding="utf-8")
    m = re.search(
        r"^def strip_frontmatter\(text\):\n(?:[ \t].*\n|\n)+", src, re.M
    )
    if not m:
        raise AssertionError(
            "strip_frontmatter no longer found in inject-situational-rule.sh"
        )
    ns = {}
    exec(m.group(0), ns)  # noqa: S102 — the hook's own function, not user input
    return ns["strip_frontmatter"]


class InjectionDeliversTheWholeSkill(unittest.TestCase):
    """`skills/meeting-analysis/SKILL.md` is injected by a
    `hooks/situational-triggers.conf` UserPromptSubmit row, and
    `inject-situational-rule.sh` cuts any injected text over `MAX_TOTAL`
    chars — which would silently drop the tail (Phase 5 critic /
    anti-patterns / Phase 6) from the nudge. The #576 additions grow the
    skill, so lock that the injected body still fits under the REAL cap.

    Both `MAX_TOTAL` and the frontmatter-stripping are read from the actual
    hook (never hand-typed), so this measures precisely what the injector
    delivers. If it fails, CONDENSE the skill's prose to fit — do NOT raise
    MAX_TOTAL here: Claude Code shows no more (#1651)."""

    def test_the_injected_text_is_not_cut(self):
        m = re.search(
            r"^MAX_TOTAL\s*=\s*(\d+)", INJECT_HOOK.read_text(encoding="utf-8"), re.M
        )
        self.assertIsNotNone(
            m, "MAX_TOTAL no longer defined in inject-situational-rule.sh"
        )
        max_body = int(m.group(1)) - 350  # the wrapper around it
        # exactly the injector's own measurement: strip_frontmatter(...).strip()
        injected_body = _hook_strip_frontmatter()(_body()).strip()
        n = len(injected_body)
        self.assertLessEqual(
            n,
            max_body,
            "meeting-analysis injected body is %d chars > %d: the injector "
            "would cut its last phases." % (n, max_body),
        )


class DispatchIsOptional(unittest.TestCase):
    """Phases 1-3 may be dispatched with the marker; reading and synthesis stay in main."""

    def test_dispatch_is_optional_and_marked(self):
        norm = re.sub(r"\s+", " ", _body())
        self.assertIn("Main may run them itself or dispatch a worker", norm)
        self.assertIn("The first line of that prompt is `MECHANICAL-ONLY: extract|asr|dedup`", norm)

    def test_phase4_stays_in_main(self):
        norm = re.sub(r"\s+", " ", _body())
        self.assertRegex(norm, r"Phases 4-6 [^.]{0,80}stay in main")


if __name__ == "__main__":
    unittest.main()
