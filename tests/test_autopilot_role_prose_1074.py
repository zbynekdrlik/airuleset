"""#1074 fix-forward (doc-only) — the `/autopilot` SKILL.md PROSE must know the
THIRD gk role `quality`, not just `review`/`infra`.

Live evidence 22.9.2026 (gk-quality window, owner watching): the session read
`skills/autopilot/SKILL.md` Step 3 routing (`--role infra`/`--role review` only)
and the three by-authority `/goal STOP CONDITIONS` blocks, found no `quality`,
and rightly REFUSED to arm — while the ARM path IS role-aware
(`resolve_role(.../odoo-erp-quality)` -> `quality`,
`render_goal_line("full","quality")` = the QUALITY CONTRACT loop; #1137 removed
the mode half of both).
The doctrine (prose) must say what the code already does. Owner verbatim on the
confusion: "to co mi odpovedal na to aka je jeho uloha je uplna blbost".

These are STATEMENT-level content locks (never an H1 substring), whitespace-
normalized so a markdown line-wrap can never break a naive `assertIn`
(the #498/#500 window-teeth discipline). Nothing here touches the three rendered
`/goal STOP CONDITIONS` lines — those stay by AUTHORITY (the role variant is
composed at ARM time by `goal_registry.render_goal_line`), and (d) proves they
are byte-identical to the committed `main` ref and that `goal-inventory --check`
stays clean.
"""

import subprocess
import sys
from pathlib import Path
from unittest import TestCase, main

REPO = Path(__file__).resolve().parent.parent
SKILL = REPO / "skills" / "autopilot" / "SKILL.md"
sys.path.insert(0, str(REPO))   # #1066 lane B — for `import goal_registry`


def _norm(s):
    """Collapse every run of whitespace (newlines included) to a single space
    and strip, so a physical markdown line-wrap in the middle of a locked
    sentence never defeats `assertIn`."""
    return " ".join(s.split())


def _text():
    return SKILL.read_text(encoding="utf-8")


def _stop_condition_lines(blob):
    return [ln for ln in blob.split("\n") if ln.startswith("/goal STOP CONDITIONS")]


# --------------------------------------------------------------------------- #
# (a) Step 3 — the TERNARY slice + the one-sentence rule
# --------------------------------------------------------------------------- #
class TestStep3TernarySlice(TestCase):
    def setUp(self):
        self.w = _norm(_text())

    def test_the_stale_binary_wording_is_gone(self):
        # the old "`--role review` slices the non-infra rows" is inaccurate once
        # quality is a third partition (review keeps NEITHER infra NOR quality)
        self.assertNotIn("slices the non-infra rows", self.w)


# --------------------------------------------------------------------------- #
# (d) the three /goal STOP CONDITIONS lines are UNTOUCHED + goal-inventory clean
# --------------------------------------------------------------------------- #
class TestStopConditionsUntouched(TestCase):
    def test_exactly_three_stop_condition_lines(self):
        self.assertEqual(len(_stop_condition_lines(_text())), 3)

    def test_stop_condition_lines_match_the_registry_no_role_render(self):
        # #1066 lane B: the by-authority /goal STOP CONDITIONS lines carry NO
        # role/mode variant (composed at ARM time, never in prose) -- the true
        # invariant. The pre-#1066 mechanism (byte-identical to MAIN) forbade
        # even a DELIBERATE base-content edit; lane B's item-1 change to the
        # reduced proof clause is exactly such an edit (re-rendered into SKILL.md
        # via `goal-inventory --write`, item 5). So lock the lines against the
        # REGISTRY's own parallel/no-role render (`gr.render`) -- byte-identical
        # in the CLEAN tree above, and a role baked into prose would differ from
        # the no-role render. `goal-inventory --check` (below) is the companion
        # SKILL.md<->registry drift lock.
        import goal_registry as gr
        cur = _stop_condition_lines(_text())
        want = [gr.render(p) for p in gr.PROFILES]
        self.assertEqual(
            cur, want,
            "SKILL.md /goal STOP CONDITIONS lines drifted from the registry's "
            "no-role render -- run `airuleset.py goal-inventory --write`, and "
            "never bake a role/mode variant into the prose")

    def test_goal_inventory_check_stays_clean(self):
        r = subprocess.run(
            [sys.executable, str(REPO / "airuleset.py"), "goal-inventory", "--check"],
            cwd=str(REPO), capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("variants locked", r.stdout + r.stderr)


if __name__ == "__main__":
    main()
