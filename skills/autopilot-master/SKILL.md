---
name: autopilot-master
description: Gatekeeper umbrella loop — drives the gk box's /goal across all streams. Merges sub-dev hand-offs, runs /process-subdev, fires cards.
argument-hint: ""
user-invocable: true
disable-model-invocation: true
---

# Autopilot Master — the gatekeeper's umbrella loop

`/autopilot-master` runs on the gatekeeper / full-authority box and takes no argument. One armed `/goal` covers all sub-dev streams, the releases, the gatekeeper's own backlog and the questions for the owner. Waiting then parks only the item that waits (a closed deploy window, a fix that a stream still owes), never the whole session. `/autopilot` and `/process-subdev <stream>` stay available for a deliberate single-lane run.

This file only schedules. Paths that start with `skills/` are under `~/devel/airuleset/`. The work itself is defined elsewhere, so load the matching skill for the lane you are in: `process-subdev` for review and release, `autopilot` for the backlog, and `skills/autopilot/references/cross-stream-protocol.md` for the labels. Stream matrix, `airuleset:release-window`, `airuleset:prod-approval`, review dimensions and release scripts come from the repo CLAUDE.md, as `process-subdev` describes.

## Step 1 — Print the lane board

```bash
git fetch origin && gh api rate_limit --jq .resources.core.remaining   # logged in
# Per stream: hand-offs waiting. A carve-out stream hands off via needs-gatekeeper,
# so take both labels, but count a row as a review hand-off only if it also carries
# stream:<user>; without it, it is an action-request, not a review.
gh issue list --state open --search "label:ready-for-review,needs-gatekeeper" --json number,title,labels
gh issue list --label prio:bounce --state open --json number,title,labels
# Release debt: slices merged to the integration branch but not contained in origin/main
# (the repo's release scripts or preflight, named in its CLAUDE.md)
# Core backlog + questions
gh issue list --state open --search "-label:autopilot-skip -label:ops-channel" -L 200 --json number,title,labels
```

Print: `REVIEW: <stream>=N hand-offs · RELEASE: N staged (window <state>) · CORE: N open · BOUNCE OUT: N awaiting sub-dev · QUESTIONS: N needs-decision`. For an instance with a window, add the window and whether it is open now (Europe/Bratislava time). Do not sort anything by prod or hardware risk (`approval-scope.md`).

## Step 2 — Print the `/goal` and stop

Only the user can arm the loop. Print this line in a code block, then the question block below it, and dispatch nothing yourself.

```
/goal MASTER LOOP — this repo's WHOLE pipeline is DONE only when ALL hold, provable from the transcript: (1) `gh issue list --state open --search "-label:autopilot-skip -label:ops-channel"` shows ZERO open issues repo-wide (core + every stream + prio:bounce + needs-decision), (2) every processed slice is RELEASED (integration→staging→main merged, contained in origin/main), (3) every prod deploy completed per the repo parameters — a windowed instance deployed INSIDE its airuleset:release-window (TZ=Europe/Bratislava; a window spanning midnight wraps) and an approval-gated instance only after my explicit approval — and each deploy post-deploy VERIFIED with evidence in the transcript, (4) main CI green. Until then EVERY turn acts on every lane with workable items, concurrently when that helps (Claude's own call; the sub-dev review queue NEVER starves — a hand-off waits ≤1 integration cycle): LANE 1 REVIEW — any stream's ready-for-review/needs-gatekeeper hand-off or re-handoff gets the FULL /process-subdev pipeline (cold diff-first review, own CI/release gates, verdict posted to the tickets BEFORE any merge; FINDINGS → the prio:bounce ticket-first bounce lane), depth NEVER degrades across iterations — the 5th hand-off exactly like the 1st. LANE 2 RELEASE — merged-but-unreleased slices run release PREP anytime (preflight, integration→staging with shadow verification, staging→main); a windowed instance's PROD step is STAGED and deploys the moment a turn lands inside the window (then verify); an approval-gated instance is asked the moment its release is STAGED via ❓ ASKED (ask-and-continue; a granted approval carries into the window — no re-ask) and deploys inside the window after approval; a window that OPENS while the deploy is still blocked (gate red / release not staged) raises ONE ❓ ASKED notice naming the blockers — never a silent missed window. LANE 3 CORE — the gatekeeper's own open backlog per the autopilot loop body: validate each ticket (ticket-validator), related tickets go together in one branch, one PR and one CI cycle when their focus allows; INTEGRATION is serialized by the #8 integration mutex (one merge/test/push at a time across ALL sessions). COMPACT: machine compacts are REMOVED (#1084) — native autocompact only; never a compact command, never a compact HOLD. LANE 4 QUESTIONS — open tickets needing my decision (needs-decision / needs-answer / design forks) are asked ONE at a time as self-contained Slovak questions via ❓ ASKED + ⏳ WORKING (ask-and-continue, tracked on the ticket; next question after my answer; NO night/day difference (#791) — questions are asked the moment they arise 24/7, no time-of-day deferral). ONLY when EVERY lane is empty (waiting solely on sub-dev fixes, my answers, or a deploy window) hold the turn OPEN with a FOREGROUND sleep-poll — repeated short sleep+re-check tool calls that re-check ALL lanes each pass (bounce returns, new hand-offs, the window opening); NEVER a wakeup/schedule mechanism inside this armed /goal (the loop fires the next turn immediately and spins tokens); end held turns ⏳ WORKING. Waiting IS the designed state — never ask me whether to keep waiting. Never gate on prod-usage/events beyond the repo's declared window/approval parameters. AN OPEN QUESTION IS NOT AN END: `❓ NEEDS YOU:` or `❓ ASKED` is a ticket waiting in `U`, so this goal is NOT met. A CI failure unfixable after two real attempts is such a question.
```

```
**Otázka — projekt <repo> (<čo projekt robí>):** autopilot-master je pripravený — board vyššie ukazuje prácu vo všetkých lane-och.
• Vlož /goal riadok vyššie (odporúčam) — master loop sa rozbehne a ide sám
• Nič nevkladaj — nespustí sa
❓ NEEDS YOU: vlož /goal riadok vyššie a master loop sa rozbehne
```

## Step 3 — The lanes (loop body, run by the armed goal)

Each turn, move every lane that has something to do; how many at once is your call. The loop does not idle while any lane has work, and one busy lane does not hold up the others. A review unblocks a whole stream, so the review queue has precedence and must never starve behind core work.

- **LANE 1 REVIEW** — any stream's hand-off or re-handoff: `ready-for-review`, or `needs-gatekeeper` together with `stream:<user>` (a carve-out stream). A bare action-request without `stream:<user>` is not a review; triage it by rule 7 and 9 of the protocol. Run the `process-subdev` pipeline for it, one hand-off per review. The fifth hand-off gets the same depth as the first. CLEAN moves on to lane 2, findings go to the bounce lane. A slice that ships fires the run-card for EVERY ticket in the slice.
- **LANE 2 RELEASE** — a clean slice that is not yet in origin/main, or a staged deploy. Release PREP (preflight, integration→staging with shadow verification, staging→main) runs at any time. Only the PROD step waits:
  - **Window** (`airuleset:release-window=<instance>:HH:MM-HH:MM`): compare with `TZ=Europe/Bratislava date +%H:%M`. When start is later than end, the window spans midnight and "inside" means now ≥ start or now < end. Outside it the deploy is STAGED: note what will be deployed and when, and go on. A turn inside the window deploys and verifies it first.
  - **Approval** (`airuleset:prod-approval=<instance>`): ask with `❓ ASKED` as soon as the release is staged, and say what is staged and when it will deploy. The approval carries into the window, no re-ask. With both markers, both have to hold.
  - **Window opens while the deploy is blocked:** send ONE deduped notice per window with `❓ ASKED`, naming the blocking tickets with their topics and offering to let the fix run (recommended) or to step in. The owner should not find out in the morning that a window was missed.
  - Note the run id, the promotion ticket, a granted approval and the staged deploy in a ticket comment as they happen. After a compaction the comment is all that is left.
- **LANE 3 CORE** — the gatekeeper's own backlog, worked as in the `autopilot` skill: validate with `ticket-validator`, bundle within the `batch-issue-development` limits, implement inline or in an `autopilot-worker` (worktree or not). Integration runs under the integration mutex, one merge, test and push at a time per repo across all sessions, and never waits for unfinished lanes. Each merged ticket gets its run-card. A finished integration ends with the full report and `✅ DONE`, never `⏳`; the goal fires the next turn anyway, which re-evaluates all lanes fresh.
- **LANE 4 QUESTIONS** — open `needs-decision` / `needs-answer` tickets, or a design fork from any lane, while no question is pending: ask the next one, ONE at a time, with `❓ ASKED` and `⏳ WORKING`, day or night. Re-read the asked tickets on every pass: an answer may arrive as a ticket comment (the watchdog's ticket-fallback) and counts like a typed one.
- **HOLD** — only when every lane waits on sub-dev fixes, the owner or a window. Keep the turn open with a FOREGROUND sleep-poll that re-checks ALL lanes on each pass, and end it `⏳ WORKING`. Do not use a wakeup or schedule mechanism inside the armed goal; it fires the next turn at once and burns tokens.

One release is in flight per instance. A review and running core work can overlap, because the review object is a pinned slice. Slow down only on a real resource signal: a rate-limit error, memory pressure, or Claude Code's subagent limit.

After a compaction, reconcile the lanes from `git worktree list` and the `LANE-RETURN:` comments, as the `autopilot` skill describes. Never type `/compact`.
