### Salvage Before Discarding Expensive Work — Harvest, Then Stop

**Goal: tokens already spent are never thrown away.** When you stop expensive in-flight work — a Workflow, a long subagent, a big run, an over-scoped fleet — harvest what it already produced before you kill it; never kill-and-discard (paying the full cost and keeping nothing is the worst outcome, owner's words: *"este horsie!!!"*). Done means:

- no NEW cost is added (`TaskStop` it, dispatch nothing more);
- every finding the partial run produced (transcript, `agent-<id>.jsonl`) is read and used, never re-derived;
- a stopped Workflow is resumed from its cached prefix (`Workflow({scriptPath, resumeFromRunId})`), not restarted.

"This burns tokens" means stop new cost and salvage, never a reflexive kill. Identified-work analog: `no-dropped-work.md`. History: `.claude/rules-reference/salvage-before-discarding-work-history.md` (#1461).
