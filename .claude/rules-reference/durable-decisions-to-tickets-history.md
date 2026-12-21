# durable-decisions-to-tickets — History & Rationale (#1461)

Never injected. Holds the text that left the always-on module
`modules/quality/durable-decisions-to-tickets.md`, so nothing is lost when the module shrinks.

## Pre-#1461 module text (verbatim, 2026-12-21)

#1461 kept rules 1-5, the self-test and the work-product split in the
always-on module. What left it: the context-gate list (now one sibling-rules
sentence), the user's-loss narrative, the sweep mechanics behind the
work-product rule, and the Anti-patterns section, whose seven bullets restate
rules 1-5 and the work-product rule (the one bullet that added a requirement,
"auto-memory is not the store for project decisions", moved into the
self-test paragraph). The Anti-patterns section below is the canonical copy;
`tests/test_durable_decisions.py` reads it here.

````markdown
### Durable Decisions — Every Finding & Decision Lands on a GitHub Ticket THE MOMENT It Is Made

**Context gate — related rules that also apply here:**
- `no-dropped-work.md` — identified WORK is done now or filed as `#N`; this rule extends the same discipline to DECISIONS and FINDINGS, and moves the deadline from "before you stop" to "the moment it lands"
- `verify-issue-still-valid.md` — a ticket you update is re-validated against current reality first
- `issue-reference-context.md` — every `#N` you write for the user carries its title

**The context window is DISPOSABLE. Compaction fires MID-SESSION, without warning, exactly when the conversation has grown rich — and everything that lived only in the conversation (the root cause you found, the approach the user approved, the "spravíme to takto" agreement) is gone.** The user's recurring loss: they converge on findings and decisions with Claude, nothing is written to GitHub, the context compacts, and the session "pozabuda všetko na čo sme prišli a čo sa rozhodol urobiť". The ONLY stores that survive are git, GitHub issues/PRs, and files on disk. So:

#### The rule — persist IN THE SAME TURN, not at the end

1. **A DECISION lands → write it to its ticket NOW.** The moment the user picks an option, approves an approach, or you settle a design fork ("robíme A, nie B"), append it to the relevant open issue in the SAME turn: `gh issue comment <N> --body "ROZHODNUTÉ: <decision + why>"` (or update the issue body for a scope change). No ticket yet → the request's ticket (rule 3). THEN continue working.
2. **A FINDING lands → same.** A root cause identified, a constraint discovered ("API nevracia X"), a measurement, a dead end ruled out — comment it onto the ticket the investigation belongs to, as you go. A debugging session's conclusions must be readable from the ticket alone.
3. **A converged plan → a checklist in the description, implementation SECOND (#1297).** Steps of the SAME deliverable are `- [ ]` lines in its ticket's body (create it only if none exists) BEFORE the first line of implementation — never a ticket per step; a separate deliverable gets its own ticket, linked both ways (`Part of #P` / `- [ ] #C`). The body carries enough of the agreement (decision, constraints, acceptance) that a FRESH session could work it with zero conversation context.
4. **Tick the checklist as you go.** Each finished step becomes `- [x]` with its evidence (commit, test, live read) in the SAME turn, so a compacted or fresh session resumes from the ticket, not from the conversation.
5. **A ROZHODNUTÉ that reverses shipped behaviour = IMMEDIATE implementation lane, never ops-wait (#912, owner escalation 2026-09-06, odoo-erp #5718).** When an owner ruling reverses or changes ALREADY-SHIPPED behaviour, the fix has to be implemented immediately, in the same session. The ticket is never parked on `ops-wait` for a client question: a client question may run in PARALLEL (to fine-tune the detail), but the owner's ruling is binding and the implementation does NOT wait for the reply. Corollaries: (a) an Odoo `project.task` moves to Verifikacia ONLY when the delivered behaviour matches the LATEST ROZHODNUTÉ on the ticket — mirroring a ticket into Verifikacia from labels while the last ruling says the shipped thing is wrong is a false "done"; (b) every owner-facing status about a ticket is read from the ticket's latest ROZHODNUTÉ comment, never from labels/stage alone.

#### The self-test (apply continuously, not at stop)

> **"Keby sa context skompaktoval TERAZ — stratí sa niečo, na čom sme sa dohodli alebo na čo som prišiel?"**

If yes, you are already late: write it to the ticket(s) in THIS turn, before any other work. Run this test after every user answer that settles something and after every substantive discovery — not once at the end. (The Stop-hook net in `no-dropped-work.md` catches dropped-work PHRASES; nothing mechanical can catch an unsaved decision — this discipline is the only guard.)

#### A WORK-PRODUCT is durable the MOMENT it exists — /tmp is never its only copy (#640)

The same disposability that eats a decision eats a **work-product** — anything the owner or a client will READ that cannot go on a ticket yet: an unapproved client text, a generated document, a report draft, a multi-day composition. `/tmp` is where session SCRATCH lives (intermediate computation, throwaway probes) and it is SWEPT — the fleet hygiene job deletes `/tmp/claude-<uid>/` on a cadence, and airuleset's own scratch sweep ages out `/tmp` scratchpads — so a work-product whose ONLY copy is the `/tmp` scratchpad is a work-product about to be deleted (the montalu6 loss: acceptance drafts + recipes gone). So the split:

- **Session SCRATCH → `/tmp`** (the scratchpad). Intermediate values, throwaway files, anything you can regenerate.
- **A WORK-PRODUCT → `~/.claude/work-products/` IMMEDIATELY at creation**, before any other work — a DURABLE, sweep-safe dir (outside `/tmp`, so no hygiene job deletes it). `/tmp` may hold a WORKING copy, but never the ONLY copy. This is the artifact sibling of the same-turn rule above: a decision goes on its ticket the moment it lands; a work-product that cannot go on a ticket yet goes to the durable dir the moment it exists.

#### Anti-patterns (intent — all rewordings and semantic equivalents)

- "Spravím to podľa toho, čo sme si povedali" / "as we discussed" / "per our agreement" — with the agreement existing ONLY in the conversation → wrong. Write it to the ticket, then reference the ticket.
- Implementing a multi-step agreed plan with no ticket trail ("I'll write it down once it works") → wrong. The ticket checklist first.
- Holding findings for the completion report ("zhrniem to na konci") → wrong. The report may never come — compaction, a crash, a session end all eat it. Persist as you go.
- Answering the user's design question, getting their pick, and moving straight to code without `gh issue comment` → wrong. The pick is a decision; it lands on the ticket first.
- Treating auto-memory as the store for project decisions → wrong. Memory is for preferences and cross-session agent context; PROJECT decisions belong on the project's tickets where the user and every future session can read them.
- Composing a client draft / document / report and leaving its ONLY copy in the `/tmp` scratchpad ("I'll save it properly later") → wrong. `/tmp` is swept; a work-product goes to `~/.claude/work-products/` the moment it exists, not at the end.
- Writing a ROZHODNUTÉ that reverses shipped behaviour, sending a client question, and labelling `ops-wait` WITHOUT spawning a fix lane → wrong. The ruling is binding; implement the fix IMMEDIATELY, client question runs in parallel, never gated on the reply (#912).

The intent: nothing the conversation establishes is ever lost to compaction — every decision and finding is on a ticket within the turn it was made, and a converged plan lives as its ticket's checklist. Applies to all rewordings and semantic equivalents.
````
