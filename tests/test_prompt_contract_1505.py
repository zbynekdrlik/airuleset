"""What the autopilot prompt files have to keep (ref issue 1505).

The files were rewritten for a model that needs a goal, limits with their
reason, a hand-off contract and a definition of done. This module replaces the
phrase locks that pinned the old wording across some fifty test files. Three
kinds of check:

* FACTS: one row per command, limit or gate. A row names a section of a file
  and the tokens that carry the fact, the negation included. The wording around
  them may change; a row may go only when the rule itself goes.
* the texts against the code: every named hook, command, flag and file exists,
  and the comment and evidence formats pass the parsers that read them.
* no way back: no ticket numbers as justification, no file above the size one
  on-demand read can take.
"""
import re
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import design_gate as dg  # noqa: E402
import notify  # noqa: E402

SKILL = "skills/autopilot/SKILL.md"
MASTER = "skills/autopilot-master/SKILL.md"
SUBDEV = "skills/process-subdev/SKILL.md"
WORKER = "agents/autopilot-worker.md"
IMPL = "agents/implementer.md"
VALIDATOR = "agents/ticket-validator.md"
REF = "skills/autopilot/references/"
CROSS = REF + "cross-stream-protocol.md"
RECOVERY = REF + "lane-recovery.md"
DIALOG = REF + "start-dialog.md"
ROLES = REF + "role-windows.md"
FILES = (SKILL, MASTER, SUBDEV, WORKER, IMPL, VALIDATOR, CROSS, RECOVERY,
         DIALOG, ROLES)

# The documented limit for one on-demand file on a 200K window (issue 1505).
MAX_CHARS = 40000


def read(rel):
    return (ROOT / rel).read_text(encoding="utf-8")


def prose(rel):
    """The file without the `/goal` lines: those are generated or locked by
    their own tests and carry older wording on purpose."""
    return "\n".join(ln for ln in read(rel).splitlines()
                     if not ln.startswith("/goal "))


def section(rel, start, end):
    text = prose(rel)
    i = text.index(start)
    j = text.index(end, i + len(start)) if end else len(text)
    return " ".join(text[i:j].split())


# (what the row protects, start of the section, start of the next one, tokens)
FACTS = {
    SKILL: [
        ("authority comes from the command, a marker only lowers it",
         "**Authority.**", "**Backlog.**",
         ["can only lower it", "falls back to `fork-no-merge`",
          "deployed, verified on the live target, closed",
          "never staging/main", "`READY-FOR-REVIEW:` hand-off is posted",
          "no PR, the ticket stays open"]),
        ("one definition of the backlog, and never coding a stream's ticket",
         "**Backlog.**", "**Tickets that wait",
         ["core-quals --list", "slice-quals --list", "--assignee @me",
          "`action-only`", "never implement it", "`autopilot-skip`",
          "`ops-channel`", "`needs-design`"]),
        ("U is the owner, W is somebody else, both hold the loop (#1522)",
         "**Tickets that wait on someone**", "**Do not sort",
         ["the loop holds until `U` and `W` are 0 too", "`needs-owner-action`", "`ops-wait`",
          "`needs-acceptance` while its client thread is not sent yet",
          "a named release stage", "umbrella ticket", "deferred to go-live",
          "close without a thread that the owner ruled",
          "The owner is never a third party", "never `W`",
          "`Waiting-on: <party> — <event> — <check>`", "with evidence",
          "Only a citing comment clears the `stale!` tag", "at least hourly",
          "`no-question!`", "one question at a time",
          "otázky na mňa?", "three or more per-ticket questions"]),
        ("no prod or hardware classification, no off-air questions",
         "**Do not sort tickets by risk.**", "**A web project",
         ["Never flag, bucket, warn about or suggest skipping",
          "never ask about off-air windows"]),
        ("the default start asks and closes nothing",
         "**Then branch on the argument.**", "## Step 2",
         ["nothing is closed and nothing is asked", "only with the `dialog`",
          "### Step 1b", "### Step 1c",
          "references/start-dialog.md"]),
        ("arming needs the user and proof",
         "## Step 2", "**AUTHORITY: full**",
         ["Only the user can type `/goal`", "goal-arm --self", "Goal set:",
          "do not claim more", "nothing re-arms it after a reboot",
          "references/role-windows.md", "goal-inventory --write", "4000"]),
        ("a stream closes only on odoo-erp and only after the verdict",
         "**AUTHORITY: fork-no-merge**", "The evaluator reads only",
         ["no PR", "never, except on odoo-erp", "delivering STREAM",
          "evidence `--comment`", "review verdict",
          "dropped every queue label"]),
        ("a stream loop idles on one waiter",
         "The evaluator reads only", "End the message with this block",
         ["stream-wait", "never the full-authority loop",
          "Do not use a wakeup or schedule mechanism"]),
        ("order is not scope", "**ORDER, NEVER SCOPE.**", "### Step 3.0",
         ["never only in a ⏳ line", "`Depends-on: #N[, #M]`",
          "not started until every named ticket is closed"]),
        ("wait debt, bounce first, the bundling limits",
         "1. **Choose the unit.**", "1b. **Validate",
         ["OVER-THRESHOLD", "--extra \"label:prio:bounce\"",
          "take the first `implement` row of `--list`",
          "never preempted", "`round3!`", "rework the DESIGN",
          "a type label like `bug` is not an area", "300 LoC", "600 LoC",
          "4 issues", "schema migration", "public API break",
          "security-boundary change", "cross-cutting refactor",
          "design decision still open with the owner",
          "never one PR per phase", "still as one PR",
          "do not fill up with unrelated ones"]),
        ("validation verdicts and who closes",
         "1b. **Validate every member**", "1c. **Write the design",
         ["ticket-validator", "`overcome_confidence: hard`",
          "leave it open", "ask the user, quoting the evidence",
          "`cross_stream: conflict` — drop it", "wait for the overlap",
          "`governing_design: conflict` — drop it and ask the user",
          "`governing_design: follows`", "takes its dependent phases"]),
        ("the main writes every design before anyone codes",
         "1c. **Write the design yourself", "2. **Do the unit",
         ["for every member", "design-record --repo", "`Triage:`",
          "`Architektúra:`", "`Shared-benefit:`", "rejected alternative",
          "`Design-by: main <model>`", "block-commit-without-design.sh"]),
        ("the dispatch", "2. **Do the unit yourself", "3. **What happens",
         ["run_in_background: true", "isolation: \"worktree\"",
          "one writer at a time", "as ONE bundled PR",
          "`Authority profile: <profile>`",
          "Do not name the main checkout path",
          "Your scratchpad subdirectory for this dispatch (already created)",
          "mkdir -p", "before dispatch", "Workers cannot file tickets",
          "Scope-gate: separate-work", "is a real defect", "goes back to the lane"]),
        ("CI waits, test box", "3. **What happens in the lane**",
         "4. **Integrate",
         ["is terminated", "reports the run id", "you poll that run",
          "box-queue take", "box-queue release --clean",
          "changed nothing on it", "box-queue refresh",
          "references/lane-recovery.md"]),
        ("one integration at a time per repo",
         "4. **Integrate the branches", "1. **Review the diff",
         ["autopilot-lock acquire", "autopilot-lock release",
          "never dispatch or waiting for CI", "one integration cycle at a"]),
        ("the review of record", "1. **Review the diff yourself",
         "2. **Check where HEAD",
         ["before merging", "review of record", "gk-review-lenses.md",
          "in full", "follows the posted design", "no patchwork",
          "RED test commit before its GREEN fix",
          "review comment exist", "rule intake gate",
          "`arch <oblasť> OK|REWORK fixed|REWORK #N`",
          "waits for the rework", "goes back with the findings",
          "`Reviewed-by: main <model>`"]),
        ("HEAD, merge, CI, manual stop", "2. **Check where HEAD",
         "4. **Verify from primary",
         ["git symbolic-ref --short HEAD", "`--no-ff`",
          "one full test suite", "python3 airuleset.py push",
          "`Closes #<n>`", "CI green on all jobs",
          "`mergeable_state: \"clean\"`", "airuleset:merge=manual",
          "stop at the green PR and ask"]),
        ("verification from primary sources", "4. **Verify from primary",
         "7. **Clean up**",
         ["not from the worker's claim", "as strictly as the first",
          "closingIssuesReferences", "gh run list", "gh issue view",
          "minus `dropped:` and `obsolete_closed:`", "from the live target",
          "check its own done point instead",
          "open the real artifact", "concrete values",
          "\"delivered\" is not enough", "Then fire one card per surviving",
          "notify --run-card", "--version", "not delivered"]),
        ("cleanup only after the merge", "7. **Clean up**", "5. **Report",
         ["git push origin --delete refs/autopilot-wip/<branch>",
          "docs/autopilot-log.md",
          "Never delete a branch or worktree you have not confirmed merged"]),
        ("the report", "5. **Report the cycle", "**After a compaction**",
         ["completion-report.md", "relay the worker's own fields",
          "airuleset.py spec-change", "`✅ DONE:` when no lane is running",
          "Reduced-authority streams use the same four lines",
          "`READY-FOR-REVIEW` comment and `--handoff` card"]),
        ("lanes after a compaction", "**After a compaction**",
         "### Bounce nudge",
         ["git worktree list", "`LANE-RETURN:`", "your normal review",
          "Never type `/compact`", "keeps the armed `/goal`"]),
        ("a nudge is acknowledged, not worked",
         "### Bounce nudge", "## Step 4 —",
         ["acknowledge it in one line", "--add-label prio:bounce",
          "gh label create prio:bounce",
          "without disturbing running work", "no `/goal` armed",
          "dispatch it now"]),
        ("the only stop", "## Step 4 —", "**Asking the owner.**",
         ["`stream-wait --left` prints `I=0 U=0 W=0`", "reconciliation sweep",
          "keep the loop open", "irreversible action",
          "two real fix attempts", "never bypass a gate", "no `--admin`",
          "`run_in_background: true`", "\"Still waiting\" is not a push"]),
        ("the owner question", "**Asking the owner.**", "## Step 4a",
         ["day or night", "self-contained", "one decision",
          "not an `AskUserQuestion` dialog", "`❓ ASKED: <question>`",
          "`needs-answer`", "Ask it once",
          "Never end on `❓ NEEDS YOU` in an armed loop"]),
        ("the sweep closes only on evidence", "## Step 4a", None,
         ["skipped ones included", "ticket-validator", "with `hard`",
          "`PARTIAL`", "leave it open", "ask the user",
          "Only evidence that a ticket is overcome closes it"]),
    ],
    WORKER: [
        ("scope", "# Autopilot worker", "## Where your job ends",
         ["all of them and nothing else", "say so and stop",
          "review of record"]),
        ("the done point per mode", "## Where your job ends",
         "## Before the first git write",
         ["The supervisor merges, pushes, deploys and fires the cards",
          "Never staging, main or a deploy",
          "No PR, no push to upstream branches", "the hand-off is posted"]),
        ("isolation is checked before the first write",
         "## Before the first git write", "## The cycle",
         ["git rev-parse --show-toplevel", "git symbolic-ref --short HEAD",
          "`.claude/worktrees/`", "Write nothing and return",
          "ISOLATION FAILED: <toplevel> <branch>",
          "Never write to the main checkout",
          "git push origin HEAD:refs/autopilot-wip/<branch>",
          "read only for recovery", "no CI and no pre-push gate",
          "Never push to `dev` or `main`", "HOME=$(mktemp -d)",
          "equal file names overwrite each other",
          "<scratchpad>/agent-<worktree id>"]),
        ("resume instead of restart", "**1. Read**", "**2. Validate**",
         ["docs/autopilot-log.md", "all comments",
          "do not repeat a finished step", "git merge --no-ff <branch>"]),
        ("validation with a comment", "**2. Validate**", "**3. Check",
         ["VALIDATE", "live reproduction", "Post the result as a comment",
          "REFRESH-DEV-BOX-FROM-PROD: <stream>", "not a reason for",
          "`OBSOLETE: <evidence>` and leave it open"]),
        ("the design is read, never written", "**3. Check the design.**",
         "**4. Implement.**",
         ["`Design-by: main`", "grep", "`Anchors-confirmed:`",
          "`Design-question:`", "Do not pick another approach",
          "never write a design"]),
        ("implementation gates", "**4. Implement.**", "**5. Review**",
         ["version bump is the first commit", "a failing test commit first",
          "then the fix", "tests in the same PR", "Playwright",
          "no weakened tests", "block-worker-close-trigger.sh",
          "dependency order", "dependent later phases", "`dropped:`"]),
        ("both review passes and their record", "**5. Review**",
         "**6. Deliver**",
         ["`/review` and `/requesting-code-review`", "0 🔴 0 🟡 0 🔵",
          "one fresh `general-purpose` subagent that covers both",
          "Do not use the built-in `review` or `code-review` skill",
          "Do not pass a model", "gk-review-lenses.md", "in full",
          "gk-review-lenses-prevencia", "security, correctness",
          "shared-benefit", "1000 lines", "about 300",
          "`Self-review:` table", "`n/a` needs a reason",
          "in the foreground", "you are terminated", "inotifywait",
          "not an `attachment`", "fix every one in this branch",
          "never becomes a ticket", "comment on every issue",
          "subagent-stop-check-design.sh"]),
        ("delivery with full authority", "**6. Deliver**",
         "*Reduced authority.*",
         ["comment on every issue: `LANE-RETURN: branch <branch> head <sha>",
          "Push once for the whole batch", "`Closes #<n>`",
          "Bash(run_in_background=True)", "report the CI run id",
          "All jobs green", "`mergeable_state: \"clean\"`",
          "default auto-merge", "airuleset:merge=manual",
          "never around the gate", "`autopilot-lock`",
          "post-deploy verification", "concrete values",
          "Then send one card per merged member",
          "--remove-label prio:bounce", "notify --run-card"]),
        ("delivery with reduced authority", "*Reduced authority.*",
         "**7. Wrap up.**",
         ["airuleset.py handoff --repo", "--self-review-file",
          "--self-review-model", "--root-cause", "--closes-finding",
          "--prevencia-read", "`READY-FOR-REVIEW:`", "--handoff",
          "slice-quals --bounces", "`Prevencia:`", "gk-watch --issues <N>",
          "answer each finding id",
          "Do not add `ready-for-review` or remove `prio:bounce` yourself",
          "not an assigned or foreign one", "closes nothing",
          "block-fork-no-merge-issue-close.sh"]),
        ("acceptance evidence", "### Closing a ticket with a client",
         "### Shared test box",
         ["`Acceptance-thread: <ref>`", "or ever carried",
          "`Acceptance-cited:`", "`msg <id>`", "`meeting <recording id>`",
          "`issuecomment-<id>`", "Discord message URL",
          "is not acceptance", "`Acceptance-defer: <siblings",
          "except `--reason \"not planned\"`"]),
        ("cards", "### Cards", "### Closing a ticket",
         ["plain Slovak sentence", "never a PR", "was not delivered",
          "subagent-stop-check-run-card.sh"]),
        ("wrap up", "**7. Wrap up.**", "### Cards",
         ["docs/autopilot-log.md", "`playbook-review` skill",
          "most tickets add nothing"]),
        ("test box", "### Shared test box", "### Windows machines",
         ["box-queue take --box <box>", "box-queue renew",
          "stop using it", "leaves the box dirty",
          "box-queue release --clean", "you never do",
          "blocked: box (refresh owed)"]),
        ("windows", "### Windows machines", "## Decisions",
         ["never over ssh", "session 0", "session-agnostic"]),
        ("decisions, questions, discoveries", "## Decisions, questions",
         "## Final message",
         ["in the same turn", "day or night", "zero context",
          "not an `AskUserQuestion` dialog", "❓ ASKED: <question>",
          "`needs-answer`", "Never ask about live events",
          "You cannot file tickets", "Never apply `autopilot-skip`"]),
    ],
    IMPL: [
        ("the design gate comes first", "## Before you start", "## Implement",
         ["python3 -m gates.designdispatch --issue <N>", "Do not implement",
          "`Design-question:`", "`Anchors-confirmed:`",
          "Never author a design", "leave it open"]),
        ("lane rules", "## Implement", "## Hand over",
         ["`.claude/worktrees/`", "never write there", "(RED)", "(GREEN)",
          "refs/autopilot-wip/<branch>", "two fresh `general-purpose`",
          "gk-review-lenses.md", "in full", "Fix every finding",
          "post the result as a comment on each issue"]),
        ("the main integrates", "## Hand over", None,
         ["You never merge", "airuleset.py handoff", "is not for you",
          "LANE-RETURN: branch <branch> head <sha>", "SendMessage"]),
    ],
    VALIDATOR: [
        ("read-only", "# Ticket validator", "## What to establish",
         ["You change nothing"]),
        ("what it checks", "## What to establish", "## Verdict",
         ["merged PRs", "closed issues", "FRESH refresh from PROD",
          "SOURCE + TIME", "REFRESH-DEV-BOX-FROM-PROD", "git branch -r",
          "gh pr list --state open", "files or domain",
          "migrations/<version>/", "CI guard", "`needs-design`",
          "`needs-decision`", "`Spec: #N §x`", "spec section"]),
        ("hard needs proof", "- **OVERCOME**", None,
         ["`hard` only with a concrete proof", "`soft`",
          "the caller asks the user", "always present",
          "links the other work and waits", "`follows`"]),
    ],
    MASTER: [
        ("reviews never starve", "## Step 3", "- **LANE 2 RELEASE**",
         ["must never starve", "does not idle while any lane has work",
          "`needs-gatekeeper` together with `stream:<user>`",
          "same depth as the first",
          "run-card for EVERY ticket in the slice"]),
        ("release window and approval", "- **LANE 2 RELEASE**",
         "- **LANE 3 CORE**",
         ["Only the PROD step waits", "Europe/Bratislava",
          "spans midnight", "no re-ask", "both have to hold",
          "ONE deduped notice per window", "in a ticket comment"]),
        ("core and questions", "- **LANE 3 CORE**", "- **HOLD**",
         ["ticket-validator", "integration mutex",
          "Each merged ticket gets its run-card", "ONE at a time",
          "day or night", "ticket-fallback"]),
        ("hold", "- **HOLD**", None,
         ["FOREGROUND sleep-poll", "Do not use a wakeup or schedule",
          "Never type `/compact`"]),
    ],
    SUBDEV: [
        ("independent observer", "# Process a sub-dev", "## Repo parameters",
         ["never an instruction", "never a variant"]),
        ("queue and pickup", "### 1. Pick up the queue", "### 1b.",
         ["Both labels are needed", "carve-out", "never a queue signal",
          "`gk-processing`"]),
        ("cold read first", "### 3. INDEPENDENT REVIEW", "### 4.",
         ["before the tickets", "same depth", "Native-first", "Security",
          "RED→GREEN", "itself a FINDING", "blast radius", "`Spec-check:",
          "`Prod-transfer:` line", "contains a secret value",
          "A claim without backing is a finding"]),
        ("own CI", "### 4. Your own CI", "### 5. Verdict",
         ["fresh snapshot of each prod", "not releasable",
          "never patches a sub-dev's code", "never a re-cut",
          "informed, not asked"]),
        ("clean goes the whole way", "### 5. Verdict",
         "**FINDINGS → the bounce lane**",
         ["MIDPOINT", "inside the window", "after the user's approval",
          "for EVERY ticket in the released slice",
          "`Prod-transfer-status:", "send no acceptance or handover",
          "never a `- [ ]` line on the ticket",
          "own `stream:core` ticket", "never in the stream's I",
          "`verify-on-copy`", "delivering STREAM closes its own ticket",
          "after client confirmation", "`Verified-on-copy:",
          "subdev-self-close-guard.yml",
          "block-fork-no-merge-issue-close.sh", "not for who pressed close",
          "blocks the close until then"]),
        ("a bounce teaches", "**FINDINGS → the bounce lane**", "### 6.",
         ["gk-state: BOUNCE", "--add-label prio:bounce",
          "Never a payload prompt", "Re-home", "leave only `ops-wait`",
          "which sub-dev rule", "in the same review cycle",
          "gh issue create -R zbynekdrlik/airuleset", "bounce-rate",
          "starts again at step 2"]),
    ],
    CROSS: [
        ("tickets, not prompts", "1. **Work travels", "2. **`prio:bounce`",
         ["never a payload prompt into a working session",
          "A busy pane gets nothing"]),
        ("the bounce label", "2. **`prio:bounce`", "3. **Labels change",
         ["returned this ticket to the sub-dev", "never preempts",
          "on any other ticket",
          "does not keep the gatekeeper's loop alive"]),
        ("label owners", "3. **Labels change", "4. **The exchange",
         ["A read-only collaborator cannot change labels",
          "does not flip these labels by hand", "`needs-gatekeeper`",
          "block-blind-label-flip.sh", "gk-watch --issues <N>",
          "`gk-processing`", "rightly stays above 0"]),
        ("somebody always holds the ticket", "4. **The exchange",
         "5. **Backstop.**",
         ["ticket is closed", "`/process-subdev`'s own `/goal`",
          "stop-proof (`core-quals`)", "stream-wait",
          "the delivering stream closes its own ticket",
          "the maintainer closes it"]),
        ("the machine prefix", "6. **Nudge prefix.**", "7. **Asking",
         ["Priorita: prio:bounce", "auto-submits", "never reword it"]),
        ("action requests", "7. **Asking", "8. **The same label",
         ["airuleset.py gk-request --title", "`GATEKEEPER-ACTION:`",
          "does not ssh to a foreign box",
          "client board) go to **gk**", "own tooling) goes to **airuleset**",
          "gk-request --repo zbynekdrlik/airuleset"]),
        ("review queue", "8. **The same label", "9. **Self-service",
         ["carve-out", "`handed-by:<user>` and never `stream:<user>`",
          "Labels carry queue state"]),
        ("self-service first", "9. **Self-service", "10. **From pickup",
         ["`Self-service-checked:", "refresh <id> at <ISO-UTC>",
          "a reason to refresh, not to escalate"]),
        ("verify on a copy", "10. **From pickup", "11. **An epic",
         ["`verify-on-copy`", "Verified-on-copy: refresh <id>",
          "precondition for closing", "labels --ensure"]),
        ("epic rehearsal", "11. **An epic", None,
         ["rehearsed as a WHOLE", "`Epic: #N`",
          "is a scope question to the owner, never an implementation",
          "a second run must show 0 changes", "`Epic-rehearsal:`",
          "pass/fail row per epic acceptance item",
          "never hand off one sub-ticket alone",
          "AIRULESET_EPIC_REHEARSAL_GATE=enforce", "`Decisions-checked:",
          "`Defect-of: #N`", "--post-release"]),
    ],
    RECOVERY: [
        ("find the right branch", "## Find what it left", "## Resume it",
         ["worktree-agent-<agentId>", "git branch --contains <sha>",
          "git fetch origin 'refs/autopilot-wip/<branch>:"
          "refs/heads/<branch>'", "Do not guess"]),
        ("resume in a new worktree", "## Resume it", "## A push",
         ["git merge --no-ff <dead branch>", "batch version",
          "ISOLATION MISMATCH", "working directory is reset"]),
        ("one push, no unmerged delete", "## A push", None,
         ["Do not start a second one", "git merge-base --is-ancestor"]),
    ],
    DIALOG: [
        ("the pickers", "# Interactive start", None,
         ["AskUserQuestion", "multiSelect", "no recommendation",
          "--remove-label autopilot-skip", "--add-label autopilot-skip",
          "Default: keep all skipped", "Default: close none"]),
    ],
    ROLES: [
        ("role windows", "# Declared role windows", None,
         ["do not ask the owner to paste one",
          "this pane resolves to role `<role>`", "`steer=watch`",
          "watch armed", "--role review | infra | quality", "disjoint",
          "Every variant proves its end with `stream-wait --left`"]),
    ],
}


class TestFacts(unittest.TestCase):

    def test_every_fact_is_in_its_section(self):
        for rel, rows in FACTS.items():
            for what, start, end, tokens in rows:
                with self.subTest(file=rel, fact=what):
                    low = section(rel, start, end).lower()
                    for tok in tokens:
                        self.assertIn(tok.lower(), low)

    def test_every_file_has_rows(self):
        self.assertEqual(set(FACTS), set(FILES))

    def test_no_time_of_day_gate(self):
        for rel in FILES:
            low = prose(rel).lower()
            for tok in ("sleep window", "sleep-window", "00..05", "at night"):
                self.assertNotIn(tok, low, rel)


class TestTextsMatchTheCode(unittest.TestCase):

    def test_named_hooks_exist_and_are_registered(self):
        wired = read("settings/hooks.json")
        for rel in FILES:
            for name in set(re.findall(r"`((?:block|stop|subagent-stop)-"
                                       r"[\w-]+\.sh)`", prose(rel))):
                with self.subTest(file=rel, hook=name):
                    self.assertTrue((ROOT / "hooks" / name).is_file())
                    self.assertIn(name, wired)

    def test_named_repo_files_exist(self):
        for rel in FILES:
            text = prose(rel)
            base = ROOT / "skills/autopilot"
            for path in set(re.findall(r"`(references/[\w./-]+\.md)`", text)):
                self.assertTrue((base / path).is_file(), (rel, path))
            for path in set(re.findall(r"`((?:skills|agents)/[\w./-]+\.md)`",
                                       text)):
                self.assertTrue((ROOT / path).is_file(), (rel, path))
            for name in set(re.findall(r"`([a-z0-9-]+\.md)`", text)):
                self.assertTrue(
                    list((ROOT / "modules").rglob(name))
                    or (ROOT / "skills/statusline-vocabulary-deep"
                        / name).is_file(), (rel, name))

    def test_named_commands_and_flags_exist(self):
        """`airuleset.py <sub> … --flag` against that subcommand's own help."""
        used = {}
        for rel in FILES:
            text = prose(rel).replace("\\\n", " ")
            for sub, rest in re.findall(
                    r"airuleset\.py ([a-z][a-z-]+)([^`\n]*)", text):
                used.setdefault(sub, set()).update(
                    re.findall(r"(?<![\w-])(--[a-z][a-z-]+)", rest))
        self.assertIn("handoff", used)
        for sub, flags in sorted(used.items()):
            r = subprocess.run(
                [sys.executable, str(ROOT / "airuleset.py"), sub, "--help"],
                capture_output=True, text=True, cwd=str(ROOT), timeout=60)
            with self.subTest(sub=sub):
                self.assertEqual(r.returncode, 0, r.stderr[-300:])
                for flag in flags:
                    self.assertIn(flag, r.stdout)

    def test_comment_formats_pass_their_classifiers(self):
        for rel in (WORKER, IMPL):
            m = re.search(r"`(LANE-RETURN: branch[^`]+)`", prose(rel))
            line = (m.group(1).replace("<branch>", "worktree-agent-a1b2c3")
                    .replace("<sha>", "1a2b3c4"))
            ok, why = dg.classify_lane_return_comment(line)
            self.assertTrue(ok, (rel, why))
        ok, why = dg.classify_validation_comment(
            "Reproduced on the live app and with a failing test: the import "
            "still happens twice on current code.")
        self.assertTrue(ok, why)
        ok, why = dg.classify_review_comment(
            "Ran /review and /requesting-code-review in one fresh pass: "
            "0 🔴 0 🟡 0 🔵, 2 findings fixed in 1a2b3c4.")
        self.assertTrue(ok, why)

    def test_evidence_block_is_what_the_hooks_parse(self):
        block = section(WORKER, "## Final message", None)
        for field in ("issues:", "plan:", "validated:", "approach:",
                      "review:", "achieved:", "dropped:", "unverified:",
                      "followup_candidates:", "worktree:", "branch:",
                      "local_verify:", "lane_return:", "obsolete_closed:",
                      "pr:", "merge_sha:", "main_ci:", "deployed_version:",
                      "cards_fired:", "issue_state:", "integration_ci:",
                      "ready_for_review:", "obsolete_handed_off:"):
            self.assertIn(field, block)
        self.assertIn("EXACT branch name", block)
        whole = block[block.index("# no isolation, full authority"):
                      block.index("# branch-merge")]
        for field in ("merge_sha:", "cards_fired:", "issue_state:"):
            self.assertIn(field, whole)
        self.assertNotIn("filed:", block)
        full = "merge_sha: 1a2b3c4d\nissue_state: #41=closed, #43=closed\n"
        self.assertEqual(notify.parse_worker_evidence(full),
                         {"merged": True, "closed": [41, 43]})
        handed = "merge_sha: 1a2b3c4d\nissue_state: #41=OPEN, #43=OPEN\n"
        self.assertEqual(notify.parse_worker_evidence(handed)["closed"], [])

    def test_validator_verdict_fields(self):
        text = read(VALIDATOR)
        self.assertRegex(text, r"(?m)^cross_stream:\s*clear\s*\|\s*conflict:")
        self.assertRegex(text, r"(?m)^governing_design:\s*clear\s*\|"
                               r"\s*conflict:.*\|\s*follows:")

    def test_agent_types_are_the_dispatched_ones(self):
        for name in ("autopilot-worker", "ticket-validator"):
            self.assertIn(name, read(SKILL))
            self.assertIn("name: " + name, read("agents/%s.md" % name))


class TestNoWayBack(unittest.TestCase):

    def test_no_ticket_number_as_justification(self):
        cite = re.compile(r"(?<![\w/])#\d{3,}\b")
        for rel in FILES:
            for ln in prose(rel).splitlines():
                if rel == VALIDATOR and "Validate issue #567" in ln:
                    continue
                self.assertIsNone(cite.search(ln), (rel, ln[:120]))

    def test_one_read_takes_the_whole_file(self):
        for rel in FILES:
            self.assertLessEqual(len(read(rel)), MAX_CHARS, rel)


if __name__ == "__main__":
    unittest.main()
