---
name: autopilot
description: Autonomous issue backlog — /goal loop, workers, merge+deploy. DEFAULT (no dialog arg) = zero questions at start; dialog = run the interactive start-of-run flow.
argument-hint: "[status] [manual] [dialog]"
user-invocable: true
disable-model-invocation: true
---

# Autopilot — work the whole open backlog

The goal is that every open issue this box is obliged to action ends up merged, deployed, verified and closed, without the user supervising. He makes the decisions only he can make; everything else runs without him. A backlog full of tickets that need input is still workable: work them, and ask when a ticket reaches the point where it needs his answer.

How you get there is your judgement: inline or through subagents, how many at once, worktrees or not. One encouragement: related tickets go into one branch, one PR and one CI cycle when their focus allows, because CI here is long.

**Usage** — `/autopilot [status] [manual] [dialog]`

- no argument — the default: ZERO questions at start. Preflight, banner, `/goal` line, stop.
- `status` — print the backlog and the currently skipped issues, run nothing.
- `manual` — for this run, stop every PR at green and wait for the user's "merge it".
- `dialog` — first the interactive pickers of Step 1b and 1c, then the `/goal` line.

The command itself does only Step 1 and Step 2. Step 3 onwards is the loop body: the armed `/goal` runs it every turn, and so does an unarmed session the user tells to continue. On a full-authority gatekeeper box prefer `/autopilot-master`, which runs this loop body as one lane next to stream reviews, releases and owner questions.

**Read when the situation comes up** (`references/` is next to this file, `skills/` is `~/devel/airuleset/skills/`):

- `references/cross-stream-protocol.md` — before acting on a ticket labelled `prio:bounce`, `needs-gatekeeper`, `ready-for-review`, `gk-processing` or `verify-on-copy`, before a `gk-request`, and for an epic with sub-tickets.
- `references/lane-recovery.md` — when a worker died or a finished branch, worktree or push seems lost.
- `references/start-dialog.md` — for the `dialog` argument. `references/role-windows.md` — when `airuleset.py status` prints a `role:` line for this pane or `goal: watch armed`.
- `skills/statusline-vocabulary-deep/DEEP-1.md` and `DEEP-2.md` — the full rules of the `I`/`U`/`W`/`gk` buckets when a ticket's bucket is unclear.
- The `batch-issue-development` skill for bundling, `pr-merge-policy` for merging, `post-deploy-verification` after a deploy, `skills/completion-report-deep/DEEP.md` for the report.

## Step 1 — Preflight

```bash
git fetch origin && git rev-parse --abbrev-ref HEAD && git status --porcelain   # dev, clean
gh api rate_limit --jq .resources.core.remaining   # logged in
python3 ~/devel/airuleset/airuleset.py authority       # full | branch-merge | fork-no-merge
python3 ~/devel/airuleset/airuleset.py core-quals --list     # full authority: the backlog
python3 ~/devel/airuleset/airuleset.py slice-quals --list    # reduced authority: the backlog
grep -n "airuleset:merge=manual\|airuleset:authority=" CLAUDE.md || true
```

If the `autopilot-worker` subagent is missing, run `python3 ~/devel/airuleset/airuleset.py install` and restart the session; subagents load at session start.

**Authority.** The `authority` command is the answer. An `airuleset:authority=` marker in the project's CLAUDE.md can only lower it, and an unmapped user falls back to `fork-no-merge`. The profile decides the `/goal` template and what "done" means:

| Profile | A ticket is done when |
|---|---|
| `full` | merged to main, deployed, verified on the live target, closed |
| `branch-merge` | its PR is merged into the project's integration branch, never staging/main, and the `READY-FOR-REVIEW:` hand-off is posted; the ticket stays open |
| `fork-no-merge` | the fork branch is pushed, local verification is green and the `READY-FOR-REVIEW:` hand-off is posted; no PR, the ticket stays open |

**Backlog.** `core-quals --list` (reduced authority: `slice-quals --list`) is the single definition of what this box owes. The stop proof and the footer's `I` use the same derivation, so take every selection from it. A raw `gh issue list` has no ownership column, and `--assignee @me` returns nothing on stream boxes that share the maintainer's gh account. Its action column decides your role: `implement` means write the code; `action-only` means a stream owns the code and you review, merge, release, close or unblock it, never implement it. Only the labels `autopilot-skip` and `ops-channel` take a ticket out of the backlog completely; `needs-design`, `question` and `blocked` do not.

**Tickets that wait on someone** leave `I`, but the loop holds until `U` and `W` are 0 too (owner, 22.12.2026: W tickets rotted while loops ended as achieved):

| Bucket | Waits on | Labels | List with |
|---|---|---|---|
| `U` | the owner: an answer, an approval, a physical or manual step | `needs-answer`, `needs-decision`, `needs-owner-action`, `needs-acceptance` while its client thread is not sent yet | `--waiting` |
| `W` | a third party, or a named release or blocker ticket | `ops-wait`, also next to `needs-acceptance` once the client thread was sent | `--ops-wait` |

- The owner is never a third party. If completion needs him, the ticket is `U`, never `W`.
- To park in `W`: ask the third party, comment `Waiting-on: <party> — <event> — <check>` (the label gate refuses `ops-wait` without it), then add `ops-wait`. That also covers merged work waiting for a named release stage, an umbrella ticket waiting for another ticket, a client thread deferred to go-live, and a close without a thread that the owner ruled and that waits on an outside event. You set and clear the label, with evidence; nothing does it for you.
- A `W` ticket gets pushed every day: a concrete ask to the third party and a fresh look at the blocker's source, recorded in a comment that cites the source (a link, a version, a message id, a `#N`). Only a citing comment clears the `stale!` tag. A wait for a dated event carries `Ops-wait-target: <event> by <YYYY-MM-DD>`. Until that day nobody has to be asked again, but the daily look stays: run the check that the `Waiting-on:` line names and write the result, because an event can come early and a wait can turn out to need nothing. Without such a date a ticket stays in `W` for 7 days from its first `Waiting-on:` line; after that it is `I` again and needs another way: another contact, a workaround, a question to the owner, or closing. For a ticket waiting on a release, read the deployed version every working cycle, at least hourly (`recheck!` marks an overdue one).
- Every `U` ticket needs a question the owner has actually received. `--waiting` tags one without it `no-question!`; ask it now, one question at a time. A `queued` acceptance draft waits its turn and is no defect.
- When the owner asks "U N?" or "otázky na mňa?", ask the first `U` ticket as its own complete question block, and the next one after his answer. The `--waiting` table is for you; he cannot decide from a compressed list, and `stop-check-prose-violations.sh` blocks three or more per-ticket questions in one message.

**Do not sort tickets by risk.** Never flag, bucket, warn about or suggest skipping a ticket because it touches prod, hardware, a live stream or a rig, and never ask about off-air windows. Such a ticket is worked on the rig like any other; the user alone guards live timing (`approval-scope.md`).

**A web project without a visible version label:** add it in that web work, first (`version-on-dashboard.md`); the deploy cannot be verified without it.

**Banner.** Print `autopilot · merge=<auto|manual> · authority=<profile> · I N · U M · W K · solving the whole backlog`. When `U` or `W` is not zero, list their members with tag and title below it, so the owner sees what waits without asking.

**Then branch on the argument.** With `dialog`, do Step 1b and 1c first. Without it, go straight to Step 2: existing `autopilot-skip` labels stay as they are, nothing is closed and nothing is asked.

### Step 1b — Skip review and picker (dialog only)

### Step 1c — Close obsolete issues (dialog only)

Both run only with the `dialog` argument and are described in `references/start-dialog.md`.

## Step 2 — Start the engine

Only the user can type `/goal`, so print the line that matches the authority profile, in a code block, and then run this as the last tool call of the turn:

```bash
python3 ~/devel/airuleset/airuleset.py goal-arm --self
```

It records the request for this session and delivers it at once, or through the watchdog as soon as the pane is quiet. The loop is armed only when `Goal set:` appears in the transcript or `◎ /goal` in the footer; do not claim more than that. A goal exists only because the owner typed `/autopilot` in that session, and nothing re-arms it after a reboot.

In a declared role window print none of the blocks below; the window has its own variant (`references/role-windows.md`).

The three lines below are generated. To change one, edit `goal_registry.py` and run `airuleset.py goal-inventory --write`. Claude Code rejects a condition longer than 4000 characters.

**AUTHORITY: full** (merge to main and deploy):

```
/goal STOP CONDITIONS — the loop is DONE only when `I`, `U` and `W` are all 0, checkable from the transcript. AN OPEN QUESTION IS NOT AN END: `❓ NEEDS YOU:` or `❓ ASKED` is a ticket waiting in `U`, so this goal is NOT met. BACKLOG EMPTY — PROVEN IN THIS TURN, NEVER CLAIMED. `I` = every open issue THIS box is OBLIGED to action — the CORE slice (not labeled autopilot-skip, not owned by a sub-dev stream) PLUS every ticket only I can action whatever stream owns it (needs-gatekeeper, a hand-off awaiting my review/merge/close); `U` = my answer, approval or step (`needs-answer`/`needs-decision`/`needs-owner-action`/`needs-acceptance`), `W` = a third party (`ops-wait`); `core-quals --waiting`/`--ops-wait` list them. NEVER bury a question or blame my silence. It holds ONLY when my final message carries the pasted OUTPUT of both proof commands: `python3 ~/devel/airuleset/airuleset.py stream-wait --left` printing exactly `I=0 U=0 W=0` under it, AND `gh run list -b "$(gh repo view --json defaultBranchRef --jq .defaultBranchRef.name)" -L 1 --json conclusion --jq '.[0].conclusion'` printing exactly `success` under it, AND then the line `🏁 BACKLOG EMPTY: 0 open, main green` directly above the terminal `✅ DONE:` marker. HOW TO TELL A REAL COMPLETION FROM A CLAIMED ONE: real = output shown; claimed = asserted. `✅ DONE:` NEVER satisfies it — that is the per-ticket CONTINUE terminator, even in a turn full of `✅` rows and a merged PR. IF I CANNOT TELL — missing, unreadable, or stale output, any doubt — it does NOT hold: CONTINUE. There is no third answer. TO PRODUCE THE PROOF: run both, paste each output, write the `🏁` line — no proof, no stop. WAITING: with nothing workable left, keep exactly ONE background `python3 ~/devel/airuleset/airuleset.py stream-wait` live (relaunch it if gone) and end `⏳ WORKING`; it refuses (exit 3) while work is waiting or a `W` ticket is owed its daily push: do what it prints. A stream ticket in that set is NOT mine to implement — I ACTION it (review, merge, close, unblock) and never write its code (a bare sub-dev bounce is NOT in this set — `/process-subdev`'s loop holds it). A genuinely-irreversible approval, or a CI failure unfixable after two real attempts, is a question to me, not an end. Until then, work the backlog — related tickets: work them together in one branch, one PR and one CI cycle when their focus allows; Never gate, classify, skip, or warn based on prod-usage / events / off-air / hardware — I alone guard whether prod is live. ASK the moment input is needed (it ALWAYS pings), as ASK-AND-CONTINUE: `❓ ASKED` + `needs-answer` comment, end `⏳ WORKING`; ASK ONCE, no repeat. No night/day difference (#791): work the backlog and ask questions 24/7. Bounce lane: open tickets labeled prio:bounce jump the queue, oldest-first (never preempting running work); a named nudge gets a one-line ACK + prio:bounce label, taken next turn, never worked inline. Count a ticket done ONLY after verifying from primary sources — `gh pr view` (merged, closingIssuesReferences), `gh run list` (main green), `gh issue view` (closed), the deployed version on the live target — never the worker's claim alone; verify the LAST ticket as strictly as the first. After EVERY integration END the turn with the full `## ✅ Work Complete` report (`completion-report.md`) terminating in `✅ DONE:` — CONTINUE, never a stop. Machine compacts are REMOVED (#1084) — native autocompact only; never a compact command, never a compact HOLD.
```

**AUTHORITY: branch-merge** (own PR merged into the project's integration branch only, never staging/main, never deploy):

```
/goal STOP CONDITIONS — the loop is DONE only when the OWNER ends it (`/goal clear`). AN OPEN QUESTION IS NOT AN END: `❓ NEEDS YOU:` or `❓ ASKED` is a ticket waiting in `U`, so this goal is NOT met. NO BACKLOG-EMPTY END (#1128): this stream loop never ends on an empty slice — gk hand-offs, bounces, client replies and new stream tickets keep arriving; an empty slice is NEVER a stop condition — never judge this goal met on it. IDLE: when no lane is live, `python3 ~/devel/airuleset/airuleset.py slice-quals --count-dispatchable` prints 0 (or errors) and `slice-quals --bounces --unhandled` prints nothing, keep exactly ONE background `python3 ~/devel/airuleset/airuleset.py stream-wait` live (relaunch it if gone) and end ⏳ WORKING; when it exits, read what it printed, re-check `slice-quals` and work whatever arrived. It refuses (exit 3) while work is waiting or a `W` ticket is owed its daily push: work the list it prints. ORDER, NEVER SCOPE (#1329): a priority order or owner line sets order only — when its head is blocked, start the next workable ticket the same turn; a blocker lives on its ticket in W (a third party: `ops-wait` + `Waiting-on:` + daily push) or U (the owner), never only in a ⏳ line. Only the OWNER ends this loop (`/goal clear`). My authority ENDS at the integration branch: never promote to staging/main, never deploy, never touch other streams'. A genuinely-irreversible approval, or a CI failure unfixable after two real attempts, is a question to me, not an end. Until then, work the assigned backlog — related tickets: work them together in one branch, one PR and one CI cycle when their focus allows; ASK the moment input is needed (it ALWAYS pings), as ASK-AND-CONTINUE: `❓ ASKED` + `needs-answer` comment, end `⏳ WORKING`; ASK ONCE, no repeat. No night/day difference (#791): work the backlog and ask questions 24/7. Bounce lane: my prio:bounce tickets go first, oldest-first (never preempting running work); a named nudge gets a one-line ACK + label next turn, never inline. Count a hand-off done ONLY after verifying it from primary sources — `gh pr view` (merged into integration), that branch's CI run, the READY-FOR-REVIEW comment posted — never the worker's claim alone; verify the LAST as strictly as the first. After EVERY integration END the turn with the full `## ✅ Work Complete` report (the branch-merge variant, `skills/completion-report-deep/DEEP.md`) terminating in `✅ DONE:` — CONTINUE, never a stop. Machine compacts are REMOVED (#1084) — native autocompact only; never a compact command, never a compact HOLD.
```

**AUTHORITY: fork-no-merge** (fork branch, local verification, hand-off; no PR. "Close only per authority" means: never, except on odoo-erp, where the delivering STREAM closes its own ticket with an evidence `--comment` once the gatekeeper has posted its review verdict and dropped every queue label):

```
/goal STOP CONDITIONS — the loop is DONE only when the OWNER ends it (`/goal clear`). AN OPEN QUESTION IS NOT AN END: `❓ NEEDS YOU:` or `❓ ASKED` is a ticket waiting in `U`, so this goal is NOT met. NO BACKLOG-EMPTY END (#1128): this stream loop never ends on an empty slice — gk hand-offs, bounces, client replies and new stream tickets keep arriving; an empty slice is NEVER a stop condition — never judge this goal met on it. IDLE: when no lane is live, `python3 ~/devel/airuleset/airuleset.py slice-quals --count-dispatchable` prints 0 (or errors) and `slice-quals --bounces --unhandled` prints nothing, keep exactly ONE background `python3 ~/devel/airuleset/airuleset.py stream-wait` live (relaunch it if gone) and end ⏳ WORKING; when it exits, read what it printed, re-check `slice-quals` and work whatever arrived. It refuses (exit 3) while work is waiting or a `W` ticket is owed its daily push: work the list it prints. ORDER, NEVER SCOPE (#1329): a priority order or owner line sets order only — when its head is blocked, start the next workable ticket the same turn; a blocker lives on its ticket in W (a third party: `ops-wait` + `Waiting-on:` + daily push) or U (the owner), never only in a ⏳ line. Only the OWNER ends this loop (`/goal clear`). My authority ENDS at the hand-off: I push MY fork branches + evidence — NEVER open/merge a PR, never push upstream, never deploy, close only per authority, never touch other streams'. A genuinely-irreversible approval, or local verification failing twice, is a question to me, not an end. Until then, work the assigned backlog — related tickets: work them together in one branch, one PR and one CI cycle when their focus allows; ASK the moment input is needed (it ALWAYS pings), as ASK-AND-CONTINUE: `❓ ASKED` + `needs-answer` comment, end `⏳ WORKING`; ASK ONCE, no repeat. No night/day difference (#791): work the backlog and ask questions 24/7. Bounce lane: my prio:bounce tickets go first, oldest-first (never preempting running work); a named nudge gets a one-line ACK + label (best-effort), taken next turn, never worked inline. Count a hand-off done ONLY after verifying from primary sources — the `READY-FOR-REVIEW:` comment present (`gh issue view --json comments`), the fork branch pushed, local test/lint output shown — never the worker's claim alone; verify the LAST as strictly as the first. After EVERY hand-off END the turn with the full `## ✅ Work Complete` report (the fork-no-merge variant, `skills/completion-report-deep/DEEP.md`) terminating in `✅ DONE:` — CONTINUE, never a stop. Machine compacts are REMOVED (#1084) — native autocompact only; never a compact command, never a compact HOLD.
```

The evaluator reads only the transcript, so a proof is a pasted command with its output, and `✅ DONE:` ends one unit, never the full-authority loop. When in doubt, continue. A stream loop has no done state, because hand-offs, bounces and client replies keep arriving: with nothing dispatchable it keeps one background `airuleset.py stream-wait` running, which exits on the first change in the slice or after an hour, and ends `⏳ WORKING`. Do not use a wakeup or schedule mechanism inside an armed goal; it fires the next turn at once and burns tokens.

End the message with this block and stop. Do not dispatch a worker from the bare command; without an armed goal it would do one ticket and then nothing.

```
**Otázka — projekt <repo> (<čo projekt robí>):** autopilot je pripravený — backlog má N otvorených ticketov.
• Vlož /goal riadok vyššie (odporúčam) — loop sa rozbehne a ide sám
• Nič nevkladaj — autopilot sa nespustí
❓ NEEDS YOU: vlož /goal riadok vyššie a autopilot sa rozbehne
```

## Step 3 — Per-issue cycle (the loop body)

**ORDER, NEVER SCOPE.** A priority order, an epic list or a line from the owner sets the order of work, not its limits. When the head of the list is blocked, start the next workable ticket in the same turn. The blocker is recorded on its own ticket, as `W` or `U`, never only in a ⏳ line.

**Dependencies.** A ticket whose body, or the last supervisor comment that starts with it, says `Depends-on: #N[, #M]` (also `owner/repo#N`) stays counted but is not started until every named ticket is closed. `--count-dispatchable` counts what can start now, `--dep-wait` lists the rest. A cycle or an unreadable reference counts as open. Write the line when you triage a ticket that has to come after another one.

### Step 3.0 — Dispatch channel on a dual box

Only where `~/.claude/airuleset-model-backend.json` exists. The implementer is a separate Claude Code session in window 1 (`impl`), driven by `agents/implementer.md`; you still design, review, integrate and fire the card. The clause is checked against `goal_registry.py`, so keep it verbatim:

> DUAL dispatch (model-backend marker present) — dispatch each unit to the IMPLEMENTER window, NEVER an in-session Agent(autopilot-worker): ListAgents → SendMessage(to the impl session) the SAME per-ticket prompt; the wait = the implementer's return message OR a ticket poll for LANE-RETURN (the Approach-3 fallback); everything after the return (main review, integrate, run-card) is UNCHANGED; no impl session → journal `dual: implementer session missing — dispatch left on the ticket` and continue other work — NEVER fall back to an in-session Opus autopilot-worker on a dual box (that breaks the pilot's per-alias measurement).

1. **Choose the unit.**
   - **Wait debt first.** Before starting a new unit, read the `# W-summary:` line of `--ops-wait`. If it says `OVER-THRESHOLD` (more than 8 members) or its `oldest=` member has clearly been parked too long, go through the members first: close those whose event or confirmation has landed, unpark those that can move, push the rest with a cited blocker. If that does not reduce the bucket, propose a consolidation to the owner.
   - **Seed.** The oldest open `prio:bounce` ticket goes first; it means a reviewer returned the ticket to the stream that owns it. Get it with `core-quals --list --extra "label:prio:bounce"` (reduced: `slice-quals`), not a raw query, because the action column decides whether you implement it. Without a bounce, take the first `implement` row of `--list`; the list is already in priority order. A running unit is never preempted. A bounce that `slice-quals --bounces` tags `round3!` is in its third round or later: collect all earlier reviewer findings and rework the DESIGN before anyone writes code again.
   - **Grow by area.** Add open tickets from the seed's own area (the same `.claude/rules` area, module or files; a type label like `bug` is not an area) as long as each is at most about 300 LoC, the unit at most about 600 LoC and 4 issues, and none of them brings a schema migration, a public API break, a security-boundary change, a cross-cutting refactor or a design decision still open with the owner. Dependent phases of one feature belong in one unit as sequential commits, never one PR per phase (barring a live-DB backfill split). A ticket that breaks a limit ships alone, still as one PR. A small seed ships alone only when no open ticket of its area fits; do not fill up with unrelated ones.

1b. **Validate every member** before work starts: dispatch the read-only `ticket-validator` (`Validate issue #<N> in <repo>`), in parallel for independent tickets. If a validator dies, go on without its verdict; the worker validates again anyway. Per member:
   - `STILL_VALID` — keep. `PARTIAL` — keep, with `still_to_do` as the scope.
   - `OVERCOME` with `overcome_confidence: hard` — close it with the validator's evidence as the comment (reduced authority: comment `OBSOLETE: <evidence>` and leave it open). With `soft`, or `UNCLEAR` — drop it from the unit and ask the user, quoting the evidence.
   - `cross_stream: conflict` — drop it even if it is valid, link the overlapping stream or PR on the ticket and wait for the overlap to clear.
   - `governing_design: conflict` — drop it and ask the user. `governing_design: follows` — keep it and carry that decision into the design.
   - A dropped member takes its dependent phases with it; the others go on.

1c. **Write the design yourself, for every member, before anyone codes.** Workers implement a decided design; they do not make one. Trace the root cause in the code and look at the whole repo, not only the ticket. A trivial ticket needs one honest paragraph. A new service, CLI, daemon or long-lived component, several valid approaches or an unclear cause need two or three numbered approaches with their trade-offs; a read-only consult subagent can help. Post it with

   ```bash
   python3 ~/devel/airuleset/airuleset.py design-record --repo <owner/name> --issue <N> --body-file <design.md>
   ```

   The body carries the root cause, chosen approach, rejected alternative, `Triage:`, `Architektúra:` and `Shared-benefit:` (`design-record --help` prints the template). The command stamps `Design-by: main <model>` from your transcript and writes the marker that `block-commit-without-design.sh` requires before any commit for the ticket. A design fork you cannot settle goes to the user as a question.

2. **Do the unit yourself or dispatch it.** For a dispatch use `subagent_type: autopilot-worker` with `run_in_background: true`, so the main session stays free and a returning worker wakes the loop. Leave the model out; it inherits yours. Use `isolation: "worktree"` whenever anything else may write in the checkout, because a shared checkout takes one writer at a time, and always on airuleset, where a guard blocks a worker without it. The prompt contains:
   - `Work issue #<N> in <repo>.` or `Work issues #A #B #C in <repo> as ONE bundled PR (Closes all).`
   - `Authority profile: <profile>` and what done means for it.
   - With the `manual` argument: `Stop at the green PR and return its URL; do not merge or deploy.`
   - For a worktree with full authority: that it runs in an isolated worktree, returns its branch name and worktree path, and does not push to `dev`/`main`, install, open a PR or fire a card. With reduced authority the worker delivers and hands off itself, also from a worktree. Do not name the main checkout path, not even as context; a worker told about it once edited it.
   - `Your scratchpad subdirectory for this dispatch (already created): <path>` after a `mkdir -p <scratchpad>/issues-<A>-<B>` before dispatch. All workers inherit one scratchpad, and equal file names overwrite each other.
   - The validator's verdict, a short summary of the design, and for a unit that uses a shared test box the exact `--box <box>`.

   Workers cannot file tickets; `block-ungated-issue-filing.sh` refuses it. They fix what they find in their lane and return `followup_candidates:` (title + why it is separate + its `Impact:` + estimated LoC). File only a candidate that is a real defect a user or the business hits, with its `Impact:` line and `Scope-gate: separate-work` in the body (the same hook refuses the issue without them), linked both ways (`Part of #N` and a `- [ ] #<new>` line), and drop the rest with one line on the PR or ticket. A return with a `filed:` line goes back to the lane.

3. **What happens in the lane** is defined in `agents/autopilot-worker.md`: validation comment, anchor check of your design, version bump, RED→GREEN per bug, one review dispatch with its posted comment, local suite green. In a worktree the worker stops there and you integrate. Without isolation it runs the whole cycle to deploy and card.
   - **Long pipelines are yours to wait for.** A subagent that ends its turn on a background wait is terminated, and a foreground call is capped at ten minutes. For a multi-stage pipeline (develop → staging → main) or a wait over about 20 minutes, the worker does one stage, reports the run id and stage, and returns; you poll that run in the background and dispatch the next stage.
   - **Shared test box.** A unit touches it only between `box-queue take` and `box-queue release`. A plain release leaves the box dirty; `box-queue release --clean` is only for a unit that changed nothing on it. Every turn and after every return, look at `airuleset.py box-queue status --box <box>`; on `dirty:*` run `box-queue refresh --box <box>` in the background, one at a time. Exit 1 means still running or failed (`status` has the reason), exit 2 a config error the project fixes in `~/.claude/box-queue/<box>.config.json`.
   - **Early return.** `ISOLATION FAILED:`: check HEAD (step 4.2) and dispatch again. `Design-question:`: correct the design with `design-record` and dispatch again from the branch. `blocked: box (refresh owed)`: refresh the box, then resume from the branch. `blocked: box (config)`: get the config fixed first.
   - **Dead worker.** Its commits, branch and worktree survive. Resume from them with `references/lane-recovery.md`; do not wait for a printed limit reset, and do not start over.

4. **Integrate the branches that are ready, one integration cycle at a time.** Take the repo's integration mutex, merge, test, push, release it:

   ```bash
   python3 ~/devel/airuleset/airuleset.py autopilot-lock acquire --repo <repo path>   # exit 1: another live session integrates; retry next turn
   python3 ~/devel/airuleset/airuleset.py autopilot-lock release --repo <repo path>   # as soon as the push has landed
   ```

   The mutex keeps two sessions from pushing the same repo at once. It covers only this cycle, never dispatch or waiting for CI. Release it also when the cycle ends without a push (red suite, failed review, a worker that returned `STOPPED` or `NOT MERGED`): the lock belongs to your live session, so one you forget blocks your own next `acquire` too. The next `acquire` takes over the lock of a dead holder. For a worker without isolation, acquire before you dispatch it and release after its PR merged. Integrate what is ready; never hold a finished branch for an unfinished one.

   1. **Review the diff yourself before merging.** You hold the whole context, so this is the review of record; the worker's own review is a pre-filter. Read `git diff <target>...<branch>` and the `LANE-RETURN:` comment. Where the repo has `.claude/rules/gk-review-lenses.md`, read it in full and do what it says about its detail and prevention files (stream accounts do not load it automatically). Check that:
      - the diff follows the posted design;
      - there is no patchwork: no shim, retired stub, commented-out block, or second mechanism where a deletion was due;
      - `git log` shows each RED test commit before its GREEN fix;
      - the claimed commits, tests, validation comment and review comment exist;
      - nothing goes beyond the named issues, and no new hook, module or skill bypasses the rule intake gate;
      - the whole area it lands in is still one concept with one source of truth. Record that verdict as `arch <oblasť> OK|REWORK fixed|REWORK #N`. Fix a rework in the same change; only a larger separate defect becomes one `architecture-rework` ticket per area. A change into an area with an open `architecture-rework` ticket waits for the rework or becomes part of it.

      A branch that fails goes back with the findings on the ticket. For one that passes, add `Reviewed-by: main <model>` to the merge note. A worker without isolation has already merged its PR; review that diff the same way and fix what you find at once.
   2. **Check where HEAD is.** `git symbolic-ref --short HEAD` must print the target branch. If it prints a `worktree-*` branch, a worker whose isolation failed switched the shared checkout, and a merge there is lost with that branch. Restore HEAD and look into that lane first.
   3. **Merge each branch with `--no-ff`**, one after the other, resolve conflicts, run one full test suite for the cycle and push once:
      - a repo that ships straight from `main` (airuleset): into `main`, then `python3 airuleset.py push`. A bare `git push` skips the CI-parity run that command does.
      - a `dev`→`main` repo: into `dev`, then one PR whose body has a `Closes #<n>` line for every member, CI green on all jobs, `mergeable_state: "clean"`, merge and deploy per `pr-merge-policy`. With the `airuleset:merge=manual` marker or the `manual` argument, stop at the green PR and ask.
      - reduced authority: the worker's branch is its own delivery, pushed and handed off by the worker; there is nothing to merge here.
   4. **Verify from primary sources, not from the worker's claim**, the last ticket as strictly as the first:

      ```bash
      gh pr view <PR> --json state,mergedAt,mergeCommit,closingIssuesReferences
      gh run list -b <default branch> -L 1 --json conclusion
      gh issue view <N> --json state
      ```

      The members that count are the unit minus `dropped:` and `obsolete_closed:`; a dropped one stays open, which is correct. Read the deployed version from the live target. For a reduced profile check its own done point instead: the merge into the integration branch, and the `READY-FOR-REVIEW:` comment.
   5. **Read the result back.** When a ticket changed something a person sees (an email, a document, a screen), open the real artifact and note concrete values such as price, currency or heading. "Sent" or "delivered" is not enough: emails were once verified as delivered while every price in them was 0 €.
   6. **Then fire one card per surviving member.** For a worktree lane with full authority you do it, because the worker never saw the deployed state; a worker without isolation already did.

      ```bash
      python3 ~/devel/airuleset/airuleset.py notify --run-card --repo <owner/name> --issue <N> --goal "<plain Slovak>" --achieved "<plain Slovak>" --version "<read from the live page>" --url "<Label=URL where the change shows>"
      ```

      A non-zero exit means it was not delivered.
   7. **Clean up**: `git worktree remove` the merged lane, `git push origin --delete refs/autopilot-wip/<branch>`, and one line per ticket in `docs/autopilot-log.md`. Never delete a branch or worktree you have not confirmed merged.

5. **Report the cycle and go on.** End with the four-line `## ✅ Work Complete` template (`completion-report.md`). `plan`, `review` and `deep` relay the worker's own fields; `arch` and `Výstup` are yours. A `Spec:`-bearing ticket is checked against its spec section first, and a deviation needs an owner decision and `airuleset.py spec-change`. Close with `✅ DONE:` when no lane is running and `⏳ WORKING:` when one is; the armed goal continues either way. Reduced-authority streams use the same four lines, with the hand-off (`READY-FOR-REVIEW` comment and `--handoff` card, for `branch-merge` also the merged PR) as the solution and the local verification as `Výstup`.

**After a compaction** a completion notice can be missing. On the next turn compare `git worktree list` with the `LANE-RETURN:` comments (reduced authority: `READY-FOR-REVIEW:`) of the tickets in flight: a branch ahead with the comment is ready for your normal review and integration; a branch ahead without it means a lane that may be dead. Never type `/compact`; Claude Code's own autocompact is the only one, and it keeps the armed `/goal`.

### Bounce nudge

The gatekeeper or the watchdog may inject a one-line prompt that names a fresh `prio:bounce` ticket. The finding is on the ticket; the prompt only wakes you. With the loop armed, acknowledge it in one line, make sure the label is there (`gh issue edit <N> --add-label prio:bounce`; a 403 is fine, and a repo without the label needs `gh label create prio:bounce --color D93F0B` first) and take the ticket as the next seed without disturbing running work. With no `/goal` armed there is no next turn: validate and dispatch it now, then the next bounce ticket, until none is open.

## Step 4 — When to actually STOP

Only when nothing is left: `stream-wait --left` prints `I=0 U=0 W=0` and the default branch is green. Then do the reconciliation sweep of Step 4a and the final report. (Full authority; a stream loop ends only when the owner clears it.)

These are questions to the owner and keep the loop open: a genuinely irreversible action (`approval-scope.md` lists them), and a CI failure that survived two real fix attempts. Never bypass a gate, no `--admin`, no "merge despite".

**Only `U` and `W` left: wait in the background.** Run `python3 ~/devel/airuleset/airuleset.py stream-wait` with `run_in_background: true` and end the turn with `⏳ WORKING: <what is waited for>`. Keep one, and start it again on the next turn if it is gone.

- It ends when a ticket changes (an answer, a comment, a label), or after six hours. While a PR is in CI it ends after 15 minutes and names the PR, because a finished run changes no ticket: look at the run yourself. Then work what arrived and start it again.
- It refuses (exit 3) while something can move: a ticket in `I`, a `W` ticket whose daily push (with a date ahead: its daily look) is due, or one that waits for tickets that are all closed. Do what it lists first. "Still waiting" is not a push.
- Claude Code checks the goal only now and then while it runs, so waiting for days costs a few short turns a day.

**Asking the owner.** Ask the moment a ticket needs him, day or night: a self-contained `❓` text block with one decision (`user-questions-slovak.md`), not an `AskUserQuestion` dialog, which continues by itself after a minute.

- **Ask and continue, always.** `❓ ASKED: <question>`, the question as a comment on the ticket with the label `needs-answer`, and `⏳ WORKING: <what continues>` as the last line. Ask it once; the footer's `U` carries it from then on. If the ticket turns on his taste, give him about ten minutes before you go on with it. Resume it from its branch and comments when he answers.
- **Never end on `❓ NEEDS YOU` in an armed loop.** With nothing else workable the background waiter above is what continues; it wakes you when he answers on the ticket.

## Step 4a — End-of-run reconciliation sweep

Once, when the backlog empties, with or without `dialog`. The run changed a lot of code, so old tickets may now be moot.

1. List every open issue, skipped ones included: `gh issue list --state open -L 200`. Take what the run merged from `docs/autopilot-log.md`.
2. Validate each with `ticket-validator` (`Validate issue #<N> in <repo>; this run merged: <PRs and topics>`) and act on the verdict. `OVERCOME` with `hard` confidence: close it with the evidence. `PARTIAL`: comment what was delivered and what remains, and leave it open. `soft` or `UNCLEAR`: ask the user. `STILL_VALID`: leave it, and leave a skip label where it is.
3. Only evidence that a ticket is overcome closes it, never its subject.
4. Put what was closed, rescoped and asked into the final report.
