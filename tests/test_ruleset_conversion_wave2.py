"""Situational rules live in on-demand skills; the module at the old path is a
short stub that points at its skill (#37). The skill text is free to change
(#1505): these tests lock that the skill exists, is managed, is hidden from the
slash menu, and that the stub still leads to it.
"""

from pathlib import Path
from unittest import TestCase, main

import sys
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import airuleset

ROOT = Path(__file__).resolve().parent.parent


def read(rel):
    return (ROOT / rel).read_text(encoding="utf-8")


# skill name -> module stub that points at it
NEW_SKILLS = {
    "verify-issue-still-valid": "modules/quality/verify-issue-still-valid.md",
    "investigate-existing-first": "modules/quality/investigate-existing-first.md",
    "post-deploy-verification": "modules/deploy/post-deploy-verification.md",
    "regression-test-first": "modules/quality/regression-test-first.md",
    "ci-push-discipline": "modules/core/ci-push-discipline.md",
    "comprehensive-logging": "modules/quality/comprehensive-logging.md",
    "verify-launched-work-liveness": "modules/quality/verify-launched-work-liveness.md",
    "pr-merge-policy": "modules/core/pr-merge-policy.md",
    "deliver-files-as-urls": "modules/core/deliver-files-as-urls.md",
}


class TestWave2SkillConversions(TestCase):
    def test_skills_exist_and_are_managed(self):
        for name in NEW_SKILLS:
            self.assertTrue(
                (ROOT / "skills" / name / "SKILL.md").exists(), name)
            self.assertIn(name, airuleset.SKILL_NAMES)

    def test_skills_are_background_knowledge_not_slash_commands(self):
        for name in NEW_SKILLS:
            head = read(f"skills/{name}/SKILL.md")[:700]
            self.assertIn("user-invocable: false", head, name)
            self.assertIn("name: " + name, head, name)

    def test_stub_remains_at_old_path_short_and_points_to_the_skill(self):
        profile = read("profiles/universal.profile")
        for name, stub in NEW_SKILLS.items():
            self.assertTrue((ROOT / stub).exists(), stub)
            t = read(stub)
            self.assertIn(name, t, f"{stub} must point to skill {name}")
            self.assertLess(len(t.splitlines()), 12,
                             f"{stub} must stay a stub, was {len(t.splitlines())} lines")
            # never deleted from the profile — same import path, now a stub
            self.assertIn(stub, profile)

    def test_stub_never_shorter_than_a_bare_pointer_would_allow_content_loss(self):
        # Sanity: a stub must not be EMPTY / a single line with nothing else —
        # it should carry at minimum the heading + pointer paragraph.
        for name, stub in NEW_SKILLS.items():
            t = read(stub)
            self.assertGreater(len(t.strip()), 80, stub)

    # --- Light-lock guards that pre-date this ticket: the stub must keep the
    # specific phrases OTHER tests already assert against the module path. ---

    def test_pr_merge_policy_stub_keeps_authority_phrase_and_drops_ping_line(self):
        t = read("modules/core/pr-merge-policy.md")
        self.assertIn("airuleset.py authority", t)
        self.assertNotIn("Send the milestone ping", t)

    def test_deliver_files_stub_keeps_cross_reference(self):
        t = read("modules/core/deliver-files-as-urls.md")
        self.assertIn("receive-files-via-upload-url", t)

    def test_verify_launched_work_liveness_stub_keeps_locked_phrases(self):
        t = read("modules/quality/verify-launched-work-liveness.md")
        self.assertIn("compaction", t)
        self.assertIn("SIGTERMed with no re-invoke", t)


class TestMilestoneNotificationsPartialSplit(TestCase):
    """milestone-notifications.md keeps the BEHAVIORAL core inline (the
    decision policy + everything test-locked elsewhere) and moves the pure
    MECHANISM narration (API-error watchdog, per-owner thread + mirror
    routing, the per-ticket card's field-by-field composition) to a new
    `notification-mechanics` skill — the actionable exception itself stays
    summarized inline."""

    MOD = "modules/core/milestone-notifications.md"
    SKILL = "skills/notification-mechanics/SKILL.md"

    def test_skill_exists_and_managed(self):
        self.assertTrue((ROOT / self.SKILL).exists())
        self.assertIn("notification-mechanics", airuleset.SKILL_NAMES)
        head = read(self.SKILL)[:700]
        self.assertIn("user-invocable: false", head)

    def test_mechanism_sections_present_in_skill(self):
        s = read(self.SKILL)
        for anchor in [
            "`SUPPRESSED_ALERT_PREFIXES`",
            "`notify.OWNER_PING_ALLOW`",
            "`DISCORD_NOTIFICATION_CHANNEL_<OWNER>_Q`",
            "`DISCORD_MIRROR_<OWNER>=<other>`",
            "header `🎫 #N` (no technical title)",
            "deduplicated on repo name and issue number",
        ]:
            self.assertIn(anchor, s, f"missing anchor {anchor!r}")

    def test_required_phrases_survive_inline(self):
        # These are asserted by pre-existing tests (test_airuleset.py,
        # test_question_policy.py) directly against the module path — they
        # MUST still be true after the split. (#859 diet batch 4c moved the
        # operative "do NOT hand-fire" instruction out of the always-on
        # module into its OWN situational companion, milestone-notifications
        # -deep/DEEP.md — same precedent as test_airuleset.py's
        # test_governance_no_hand_fired_per_merge_ping.)
        t = read(self.MOD)
        deep = read("skills/milestone-notifications-deep/DEEP.md")
        self.assertIn("Mobile-App Model", t)
        self.assertIn(
            "do not call the discord `reply` tool or `PushNotification`",
            deep)
        self.assertIn("⏳", t)
        self.assertIn("FULL completion", t)
        self.assertIn("IMMEDIATELY", t)
        # #791: the sleep-window paragraph is gone — 24/7, no night/day diff.
        self.assertIn("24/7", t)
        self.assertNotIn("sleep window", t)
        self.assertNotIn("even at night", t)

    def test_exception_still_summarized_inline(self):
        t = read(self.MOD)
        self.assertIn("EXCEPTION", t)
        self.assertIn("notify --run-card", t)
        self.assertIn("notification-mechanics", t)

    def test_module_shrank_by_moving_pure_mechanism_sections(self):
        # A real, meaningful reduction (original was 2082 words) — not a
        # rewrite of the kept content, just the pure-mechanism sections gone.
        # #546 raised the cap 1700 -> 1750: the api-error/limit/burn alert
        # class was RETIRED, and that is a genuine always-on POLICY inversion
        # this always-on module must carry (a concise note; the mechanism
        # detail stays in the notification-mechanics skill).
        # #710 raised the cap 1750 -> 1800 for the SAME reason: the owner
        # directive to owner-scope question DELIVERY (zbynek/marek OFF, david
        # ON) is a genuine always-on POLICY every session must know — carried
        # here as a concise note, the mechanism detail in the
        # notification-mechanics skill — still ~14% below the 2082-word
        # original, so the "shrank meaningfully" intent holds.
        # #850 raised the cap 1800 -> 1830 for the SAME reason: a repo-health
        # FINDING (Job 27 net-drift) never pinging the owner is the SAME
        # always-on POLICY family the api-error/limit/burn retirement above
        # already carries — one concise sentence, mechanism detail in
        # notification-mechanics — still ~12% below the 2082-word original.
        # #740 raised the cap 1830 -> 1850 for the SAME reason: the recidíva
        # ask-once rule (a `❓ ASKED` question is emitted ONCE, never re-emitted
        # on a later turn; a non-bare re-emission is now hook exit 2) is a
        # genuine always-on POLICY every session must know — carried here as a
        # concise clause on the existing re-poke sentence, mechanism detail in
        # notification-mechanics — still ~11% below the 2082-word original.
        t = read(self.MOD)
        self.assertLess(len(t.split()), 1850)


class TestDeliberatelyKeptInlineCandidates(TestCase):
    """Documents (and locks) the candidates from the #37 table that were
    evaluated and deliberately NOT converted, because on-demand loading
    would weaken enforcement that other tests already depend on."""

    def test_claude_code_tooling_stays_inline(self):
        self.assertIn("modules/core/claude-code-tooling.md",
                       read("profiles/universal.profile"))
        self.assertNotIn("claude-code-tooling", airuleset.SKILL_NAMES)

    def test_ci_monitoring_stays_inline(self):
        self.assertIn("modules/core/ci-monitoring.md",
                       read("profiles/universal.profile"))
        self.assertNotIn("ci-monitoring", airuleset.SKILL_NAMES)

    def test_salvage_before_discarding_work_stays_inline(self):
        self.assertIn("modules/core/salvage-before-discarding-work.md",
                       read("profiles/universal.profile"))
        self.assertNotIn("salvage-before-discarding-work", airuleset.SKILL_NAMES)

    def test_durable_decisions_to_tickets_stays_inline(self):
        self.assertIn("modules/quality/durable-decisions-to-tickets.md",
                       read("profiles/universal.profile"))
        self.assertNotIn("durable-decisions-to-tickets", airuleset.SKILL_NAMES)


if __name__ == "__main__":
    main()
