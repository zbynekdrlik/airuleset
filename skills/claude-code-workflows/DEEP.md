# Workflows

#### Dynamic Workflows (the `Workflow` tool)

The `Workflow` tool runs a deterministic JS script that orchestrates subagents: `parallel()` for a fan-out, `pipeline()` for stages per item, loops until nothing new is found. Use it when the owner asks for it or when that orchestration, including resume, is clearly better than single `Agent` calls. It suits reviews and audits (dimensions in parallel, each finding checked by a skeptic), research (search, deep read, synthesis), migrations across many files (find the sites, transform each in its own worktree, verify) and designs with several independent attempts and a judge. The script API is in the `workflow-authoring` skill.

- **Model and effort per stage are your choice.** `opts.effort` follows the work: high for judgment, low or medium for mechanical steps. A stage without `opts.model` runs on the session's model; a banned model (`model-awareness.md`) is not allowed in `opts.model` either.
- **Ground once, pass a digest.** The biggest waste is several agents reading the same large files. Read the source one time, make a tight digest and put it into each prompt. An expensive judgment stage gets the digest and the question and returns the decision; another stage applies it.
- **Right-size the fan-out** to what is still uncertain. A verifier per finding multiplies the cost by findings × context, so check findings in one batch, or pass only the finding and its own code.
- **Join results by index, not by title.** Agents reformat and shorten titles, and an entry that does not match drops out silently, which looks like a clean verdict.
- When you stop a run, read what it already produced and resume it (`salvage-before-discarding-work.md`).
