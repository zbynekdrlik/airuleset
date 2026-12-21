### Subagent Continuation — Resume From Durable State; `SendMessage` Only Reaches a Live Agent

**Goal: a stopped or stuck worker's task always finishes, with no lost progress and no duplicated work.** History: `.claude/rules-reference/subagent-continuation-history.md` (#1461).

- **Live or resumable agent → `SendMessage({to: agentId})`** (a deferred tool, load it via `ToolSearch`): it resumes with full prior context. Its success is unconfirmed until observed.
- **Dead, unreachable or uncertain agent → a FRESH dispatch** whose prompt carries everything it needs (the finding, the decision, the skill to enforce, the prior state). It resumes from DURABLE state — the git branch, open PR, issue state, files on disk — and never restarts from scratch.
- **A worker killed by a 429 LIMIT → PROBE / re-dispatch IMMEDIATELY** (#520): your own working turn proves capacity; a printed `resets HH:MM` is a hint, never a wall. Detail: `verify-launched-work-liveness`.
- **Never narrate the tooling choice** to the user (hook: `stop-check-sendmessage-narration.sh`).
- **`fork` inherits what you have NOT executed yet** — pending commands, plans, your own meta-rules — and can act on them (#50). Use `fork` to continue the WHOLE remaining task; use a fresh self-contained dispatch for ONE bounded side-task, all the more late in a long session.

Applies to every flow that dispatches workers.
