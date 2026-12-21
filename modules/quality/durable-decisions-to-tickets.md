### Durable Decisions — Every Finding & Decision Lands on a GitHub Ticket THE MOMENT It Is Made

**The context window is DISPOSABLE. Compaction fires MID-SESSION, without warning, and everything that lived only in the conversation (the root cause you found, the approach the user approved, the "spravíme to takto" agreement) is gone.** The only stores that survive are git, GitHub issues/PRs and files on disk. Sibling rules: `no-dropped-work.md` (identified work), `verify-issue-still-valid.md`, `issue-reference-context.md`. History + anti-patterns: `.claude/rules-reference/durable-decisions-to-tickets-history.md` (#1461).

#### The rule — persist IN THE SAME TURN, not at the end

1. **A DECISION lands → write it to its ticket NOW.** The moment the user picks an option, approves an approach, or you settle a design fork ("robíme A, nie B"), append it to the relevant open issue in the SAME turn: `gh issue comment <N> --body "ROZHODNUTÉ: <decision + why>"` (or update the issue body for a scope change). No ticket yet → the request's ticket (rule 3). THEN continue working.
2. **A FINDING lands → same.** A root cause identified, a constraint discovered ("API nevracia X"), a measurement, a dead end ruled out — comment it onto the ticket the investigation belongs to, as you go. A debugging session's conclusions must be readable from the ticket alone.
3. **A converged plan → a checklist in the description, implementation SECOND (#1297).** Steps of the SAME deliverable are `- [ ]` lines in its ticket's body (create it only if none exists) BEFORE the first line of implementation — never a ticket per step; a separate deliverable gets its own ticket, linked both ways (`Part of #P` / `- [ ] #C`). The body carries enough of the agreement (decision, constraints, acceptance) that a FRESH session could work it with zero conversation context.
4. **Tick the checklist as you go.** Each finished step becomes `- [x]` with its evidence (commit, test, live read) in the SAME turn, so a compacted or fresh session resumes from the ticket, not from the conversation.
5. **A ROZHODNUTÉ that reverses shipped behaviour = IMMEDIATE implementation lane, never ops-wait (#912, owner escalation 2026-09-06, odoo-erp #5718).** When an owner ruling reverses or changes ALREADY-SHIPPED behaviour, the fix has to be implemented immediately, in the same session. The ticket is never parked on `ops-wait` for a client question: a client question may run in PARALLEL (to fine-tune the detail), but the owner's ruling is binding and the implementation does NOT wait for the reply. Corollaries: (a) an Odoo `project.task` moves to Verifikacia ONLY when the delivered behaviour matches the LATEST ROZHODNUTÉ on the ticket — mirroring a ticket into Verifikacia from labels while the last ruling says the shipped thing is wrong is a false "done"; (b) every owner-facing status about a ticket is read from the ticket's latest ROZHODNUTÉ comment, never from labels/stage alone.

#### The self-test (apply continuously, not at stop)

> **"Keby sa context skompaktoval TERAZ — stratí sa niečo, na čom sme sa dohodli alebo na čo som prišiel?"**

If yes, you are already late: write it to the ticket(s) in THIS turn, before any other work. Run it after every user answer that settles something and after every substantive discovery. Nothing mechanical catches an unsaved decision — this discipline is the only guard. Auto-memory is never the store for a PROJECT decision.

#### A WORK-PRODUCT is durable the MOMENT it exists — /tmp is never its only copy (#640)

A **work-product** is anything the owner or a client will READ that cannot go on a ticket yet: an unapproved client text, a generated document, a report draft. `/tmp` is SWEPT (the montalu6 loss: acceptance drafts + recipes gone), so:

- **Session SCRATCH → `/tmp`** (the scratchpad). Intermediate values, throwaway files, anything you can regenerate.
- **A WORK-PRODUCT → `~/.claude/work-products/` IMMEDIATELY at creation**, before any other work — a DURABLE, sweep-safe dir. `/tmp` may hold a WORKING copy, but never its only copy.

The intent: nothing the conversation establishes is ever lost to compaction — every decision and finding is on a ticket within the turn it was made, and a converged plan lives as its ticket's checklist. Applies to all rewordings and semantic equivalents.
