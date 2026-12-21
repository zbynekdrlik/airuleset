"""The always-on rules after the Opus 5.6 review (#1505).

The older tests pinned the wording of single sentences, which kept every
sentence alive. This file pins what matters: the facts and limits a session
cannot get anywhere else, the form (no emphasis, no history), and that every
file a rule points at exists.
"""

import re
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MODULES = sorted((ROOT / "modules").glob("*/*.md"))


def text(rel):
    return (ROOT / "modules" / rel).read_text(encoding="utf-8")


def flat(s):
    return re.sub(r"\s+", " ", s)


# module -> what must be findable in it (commands, names, limits, owner rulings)
FACTS = {
    "core/machine-identities.md": [
        "100.101.214.103", "100.104.8.125", "100.82.64.27", "100.90.94.41", "100.118.174.27",
        "docs/break-glass.md", "simap1@subdev", "webterm-only", "gk-request", "gh issue create -R zbynekdrlik/airuleset"],
    "core/statusline-vocabulary.md": [
        "needs-answer", "needs-decision", "needs-owner-action", "needs-acceptance", "ops-wait", "prio:bounce",
        "ready-for-review", "needs-gatekeeper", "gk-processing", "autopilot-skip", "Waiting-on: <3rd party> — <event> — <check>",
        "~/.claude/tickets-status/", "Anything waiting for the owner is `U`, not `W`"],
    "core/model-awareness.md": ["claude-opus-5-6[1m]", "claude-sonnet-5-6", "hooks/block-banned-model.sh", "claude-fable-5-2"],
    "core/claude-code-tooling.md": ["/goal", "/autopilot", "run_in_background: true", "superpowers"],
    "core/message-status-marker.md": [
        "❓ NEEDS YOU:", "⏳ WORKING:", "✅ DONE:", "❓ ASKED:", "day or night", "byte-identical", "AskUserQuestion", "reproach"],
    "core/issue-reference-context.md": ["gh issue view <N> --json title", "/odoo/discuss?active_id=", "/odoo/project/<pid>/tasks/<tid>"],
    "core/pr-merge-policy.md": ["clean", "UNSTABLE", "--admin", "airuleset:merge=manual", "airuleset.py authority"],
    "core/ci-monitoring.md": ["every job", "gh run view <run-id> --log-failed", "block-ci-poll-repeat.sh", "block-subagent-bg-ci-poll.sh"],
    "core/tdd-workflow.md": ["before the fix", "read-only", "once, and the full suite once", "Playwright"],
    "core/autonomous-verification.md": ["UNVERIFIED:", "REFRESH-DEV-BOX-FROM-PROD", "the owner is not the tester"],
    "core/project-playbook-maintenance.md": [".claude/rules/<area>.md", "paths:", "40,000", "rules-split", "Under 200 lines", "never go into these files"],
    "core/user-questions-slovak.md": ["Slovak", "**Otázka — projekt", "(odporúčam)", "one decision", "stop-check-question-quality.sh"],
    "core/milestone-notifications.md": ["notify --run-card", "zbynek", "david", "subagent-stop-check-run-card.sh"],
    "core/subagent-continuation.md": ["SendMessage", "429", "try again at once", "fork"],
    "core/view-image-urls.md": ["Playwright", "ir.attachment"],
    "core/deliver-files-as-urls.md": ["airuleset.py share", "--private", "raw.githack.com", "secret show", "once the owner confirms"],
    "core/receive-files-via-upload-url.md": ["airuleset.py upload", "secret request", "secret exec", "needs-owner-action", "scp", "~/uploads/"],
    "core/release-lane-discipline.md": ["GATEKEEPER-ACTION (INFRA)", "two hours"],
    "core/completion-report.md": ["## ✅ Work Complete", "**Úloha:**", "**Riešenie:**", "review 0 🔴 0 🟡 0 🔵", "deep 0 🔴 0 🟡 0 🔵", "Výstup:"],
    "git/two-branch-workflow.md": ["merge commit", "No feature or fix branches"],
    "git/commit-conventions.md": ["reset --hard", "push --force", "block-history-rewrite.sh"],
    "ci/test-strictness.md": ["block-test-skips.sh", "the test fails"],
    "deploy/mcp-error-handling.md": ["`fleet`", "remoteos-call", "[offline]", "Don't go around the gateway"],
    "deploy/deploy-from-clean-tree.md": ["git status --porcelain", "pre-deploy-clean-tree.sh"],
    "quality/architecture-first.md": ["Architektúra:", "architecture-rework", "house-stack.md"],
    "quality/security-basics.md": [".gitignore", "One unix account per project", "newlevel"],
    "quality/no-destructive-remote-actions.md": [
        "reboot", "rm -rf", "DROP", "TRUNCATE", "once per action", "is not one", "sweep-claude-scratch", "block-destructive-remote.sh"],
    "quality/approval-scope.md": [
        "in production too", "live event", "autopilot-skip", "needs-owner-action", "<!-- airuleset:merge=manual -->", "Only the owner adds or removes it"],
    "quality/database-migrations.md": ["incremental migration"],
    "quality/autonomous-batch-issue-development.md": ["Before the first code commit", "gh issue comment <N>"],
    "quality/regression-test-first.md": ["[red]", "[green]", "[no-test: <reason>]"],
    "quality/no-dropped-work.md": ["- [ ]", "Impact: <who is hit and how>", "Requested by owner/repo#N"],
    "quality/durable-decisions-to-tickets.md": ["ROZHODNUTÉ", "- [ ]", "~/.claude/work-products/", "In the same turn"],
    "quality/verify-launched-work-liveness.md": ["death or timeout", "compaction"],
}


class TestFactsStay(unittest.TestCase):
    def test_each_module_keeps_its_facts(self):
        for rel, needles in FACTS.items():
            t = flat(text(rel))
            for n in needles:
                with self.subTest(module=rel, fact=n):
                    self.assertIn(n, t)


class TestForm(unittest.TestCase):
    """Opus 5.6 follows emphasis and stale detail literally, so neither belongs here."""

    def prose(self, p):
        return re.sub(r"```.*?```|`[^`]*`", " ", p.read_text(encoding="utf-8"), flags=re.S)

    def test_no_shouting(self):
        rx = re.compile(r"\b(MUST|NEVER|ALWAYS|CRITICAL|IMPORTANT|MANDATORY|BANNED|FORBIDDEN|HARD|EVERY|ONLY)\b")
        for p in MODULES + [ROOT / "CLAUDE.md"]:
            with self.subTest(p.name):
                self.assertEqual(rx.findall(self.prose(p)), [])

    def test_no_ticket_history(self):
        for p in MODULES + [ROOT / "CLAUDE.md"]:
            with self.subTest(p.name):
                self.assertEqual(re.findall(r"#\d{2,}", self.prose(p)), [])

    def test_no_module_grows_into_a_manual(self):
        for p in MODULES:
            with self.subTest(p.name):
                self.assertLessEqual(len(p.read_bytes()), 3000)

    def test_no_clipped_style_rule(self):
        for p in MODULES:
            with self.subTest(p.name):
                self.assertIsNone(re.search(r"(?i)drop (the )?articles|fragments (are )?ok|sacrifice grammar|be concise", p.read_text(encoding="utf-8")))


class TestPointersResolve(unittest.TestCase):
    def test_every_named_file_exists(self):
        for p in MODULES + [ROOT / "CLAUDE.md"]:
            t = p.read_text(encoding="utf-8")
            named = re.findall(r"`((?:skills|rules|hooks|docs|scripts|modules)/[\w./-]+\.(?:md|sh|py|conf|json))`", t)
            named += ["hooks/" + h for h in re.findall(r"`((?:block|stop-check|subagent-stop|pre|post)-[\w-]+\.sh)`", t)]
            named += ["skills/%s/SKILL.md" % s for s in re.findall(r"[Ss]kill `([\w-]+)`", t)]
            for f in named:
                with self.subTest(module=p.name, file=f):
                    self.assertTrue((ROOT / f).is_file(), f)


class TestReportNeedsNoPlaybookToken(unittest.TestCase):
    """The mandatory token made every ticket add a lesson; the report no longer asks for it."""

    def test_gate_has_no_playbook_field(self):
        src = (ROOT / "hooks" / "stop-check-prose-violations.sh").read_text(encoding="utf-8")
        self.assertNotIn("HAS_PLAYBOOK", src)
        self.assertNotIn("playbook: <", src)
        self.assertEqual(subprocess.run(["bash", "-n", str(ROOT / "hooks" / "stop-check-prose-violations.sh")]).returncode, 0)


if __name__ == "__main__":
    unittest.main()
