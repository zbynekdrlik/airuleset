# Claude Code Tooling — History & Rationale (#859)

This file contains the policy evolution history and owner directives moved
VERBATIM from `modules/core/claude-code-tooling.md` during the context-diet
conversion (#859 batch 1). The effort tiers, workflow guidance, /goal rules,
and anti-patterns stay always-on in the module.

---

## Ultracode launch-flag policy evolution

Set with `/model` in CLI. **ultracode** mode = `xhigh` + permission to launch multi-agent workflows (not a separate API tier) — as of the owner directive 2026-08-30 it is NO LONGER a managed launch flag: managed sessions launch WITHOUT ultracode and at effort `high`, so ultracode is once again a per-session opt-in the user turns on by hand (see the Dynamic Workflows section below).

**Ultracode is NO LONGER a managed launch flag (owner directive 2026-08-30, verbatim):** *"Chcel by som este aby sa claude v targetoch nespustali s zapnutym ultracode ale s effort high"*. This reverses the LAUNCH-FLAG half of #445 (2026-08-13): managed launches no longer carry `--settings '{"ultracode":true}'` and the effort baseline drops `xhigh` → `high` (`airuleset.py` `MANAGED_EFFORT_LEVEL = "high"`; the launcher's `plain` mode is still the vanilla no-managed-flags escape hatch, and `claude-ultracode` is retained as a muscle-memory alias that now behaves like the default mode). **Only the launch flags reversed — the max-acceleration / parallel-worktree DOCTRINE is UNCHANGED:** the same 2026-08-13 direction still stands (*"kazdy claude spravne pouzival multiple git worktreee a mergovanie spolu a maximalizoval vyuzitie subagentov... vzdy sa islo maximalnou akceleraciou a ak to dana uloha dovoli sa pracovalo paralelne"*) — worktree fleet dispatch and subagent maximization for fan-out work remain the default approach (below). What changed is only that, WITHOUT a session ultracode flag, launching the full multi-agent **Workflow tool** follows its standard opt-in — the user invokes it in their own words — rather than being an always-standing grant; a user who wants ultracode for a session enables it by hand.

## Right-sizing fan-out — the real incident

**Right-size the fan-out, and GROUND ONCE — the dominant token sink is REDUNDANCY, not depth.** A real incident: a review Workflow fanned 6 agents that EACH re-read the same three ~1500-line CI files (≈4,500 lines × 6) plus the full design, then spawned a fresh verifier PER finding that re-received the whole design again — ~5 MB of tokens, all on Opus, for a design the user had already hand-converged. Three rules prevent it:
- **Ground ONCE, pass a digest — never N agents each re-reading the same big files.** When every fan-out agent needs the SAME large source (the CI YAMLs, the design doc, the log bundle), read it ONE time — a single cheap grounding stage (`opts.model: 'claude-opus-4-6'` at low where the surface names it; `'sonnet'` only for genuinely trivial collection — or one inline read) that returns a TIGHT digest — and pass that digest in each agent's prompt. N agents × the same 4,500-line re-read is N× the input cost for one body of context, and is the single biggest waste in practice.
- **Size the fan-out to RESIDUAL UNCERTAINTY, not to thoroughness-by-reflex.** A 6-reviewer panel + per-finding adversarial verify is for high-stakes UNKNOWNS (a security audit, an unproven design). Work the user has already vetted / hand-converged needs ONE focused pass, not a fleet. **Ultracode buys DEPTH, never REDUNDANCY** — "cost is not the constraint" does NOT license N agents re-deriving the same thing; that is waste, not rigor.
- **Per-item fan-out MULTIPLIES — bound it and don't re-ground per item.** A verify/refine step that re-sends the entire design (or the whole file) to a fresh agent PER finding is O(findings × context). Batch the findings into ONE verify call, or pass only the finding + its local slice — never the whole body again per item.

## Pre-#1461 module text (verbatim, 2026-12-21)

#1461 cut the always-on module to the rules a session needs every turn. The
`/goal` condition rules, `/loop` and the three multi-agent surfaces moved
verbatim to the situational companion `skills/claude-code-tooling-deep/DEEP.md`
(it loads when a prompt names `/goal`, `/loop`, Agent view or agent teams).
The effort tier list moved there too; the module keeps the decision in one
paragraph.

The Auto Mode section was retired: every managed launch already runs
`claude --dangerously-skip-permissions` (`cli_claude_scripts.py`, "the user
opted in for their dev boxes"), so "Auto Mode is preferred over
`--dangerously-skip-permissions`" contradicted the managed setup and changed
no behaviour of a managed session.

````markdown
### Claude Code Tooling (2026)

Use built-in Claude Code features that accelerate autonomous work. Suggest them proactively when relevant.

History + rationale: `.claude/rules-reference/claude-code-tooling-history.md` (#859).

#### Auto Mode (Shift+Tab in CLI)

Permission-classifier that auto-approves safe commands and pauses on risky ones. Preferred over `--dangerously-skip-permissions`. Enable at the start of any long agentic session.

#### Effort levels

Adaptive thinking with five tiers: `low`, `medium`, `high`, `xhigh`, `max`. **The API default is `high`** on the top tiers (all surfaces, incl. Claude Code — the official docs say "start with `high`, the default"); reserve `xhigh` for work that genuinely needs the depth rather than reusing an effort setting carried over from an earlier model (docs.anthropic.com/effort, #56). Guidance:
- `max` — deep debugging, complex architecture, multi-file refactors (frontier problems only — overthinks structured tasks)
- `xhigh` — genuinely HARD coding/agentic work (deep search, multi-step reasoning); meaningfully higher token use than `high`, so NOT a blanket default — reserve it for work that needs the depth
- `high` — default; complex reasoning, difficult coding, agentic tasks
- `low`/`medium` — trivial edits, formatting fixes, simple commits, mechanical/read-only work

**Effort by what the stage IS.** The MAIN session runs the user's `/model` choice (managed default Opus 5.5) — leave it; raise effort per session with `/effort` when a task needs the depth. The subagent MODEL/TYPE/COUNT is the working model's decision, resolved natively (no forced default — a bare dispatch inherits the main, a per-dispatch `model` param overrides it, only Opus 5 is banned — `model-awareness.md`).

**ultracode** mode = `xhigh` + permission to launch multi-agent workflows (not a separate API tier); NO LONGER a managed launch flag (owner directive 2026-08-30) — sessions launch at effort `high`, ultracode is a per-session opt-in. Workflows: companion `skills/claude-code-workflows/DEEP.md` (#859).

#### Autonomous Goals (`/goal`)

`/goal <condition>` (Claude Code v2.1.139+) sets a completion condition and loops turn-after-turn WITHOUT user prompts until a fast evaluator model confirms it holds. The native mechanism for "don't stop until done" (`complete-planned-work.md`) — reach for it on verifiable-end-state work: drive CI to green, work a backlog until empty, migrate call sites until tests pass.

The evaluator reads ONLY the conversation transcript — it does NOT run commands or read files. So the condition has to be:

- **Transcript-provable** — `` `cargo test` exits 0 (shown in transcript) ``, NOT "the code is correct".
- **Gate-complete** — `all issues closed AND CI all-green AND PR mergeable+clean`, not just "feature works", or it declares done early.
- **Bounded (one-off goals ONLY)** — a one-off verifiable goal appends `…or stop after N turns` (no max); an operational 24/7 loop (autopilot/review/infra) carries no turn cap, only `❓ NEEDS YOU` + proven-empty backlog (#998).
- **Evidence-surfaced** — print the test output / CI status / DOM read into the turn every cycle (`autonomous-verification.md`); no surfaced proof → evaluator can't confirm → infinite loop.

`/goal` IS a session-scoped Stop hook and fires ALONGSIDE existing Stop hooks (e.g. the completion-report prose check) — both run after every turn, neither overrides the other.

Do NOT use `/goal` for ambiguous-scope work needing user decisions (the loop has no one to ask) or anything gated on a destructive action. It is for verifiable execution, not design. Applies to all rewordings and semantic equivalents.

For the specific case of working a whole GitHub issue backlog hands-off — solve the WHOLE backlog until empty — use the **`/autopilot` skill**. It drives a `/goal` loop that works each issue itself or, where that naturally helps, through an **in-session background `autopilot-worker` subagent** (`run_in_background: true` → main stays thin AND free/interactive; visible in the agent strip as `main` + `autopilot-worker`; **able to ask you the important per-issue questions directly** — CC's 2026-W26 change surfaces background-subagent prompts in the main session, so the loop works `needs-design`/`needs-decision` issues instead of skipping them). After each unit it picks the next; it never pre-filters or refuses to start. Merging follows `pr-merge-policy.md` default auto-merge (opt-out marker `airuleset:merge=manual`); milestones ping per `milestone-notifications.md`.

#### `/loop` + Agent view + in-session subagents (3 distinct surfaces)

`/loop` (v2.1.72+) re-runs a standing prompt between turns: `/loop 5m <prompt>` fixed-interval, `/loop <prompt>` self-paced (1m–60m adaptive, ends itself when provably done), bare `/loop` runs the project's `.claude/loop.md`. Session-scoped, 7-day expiry, fires only while the session is idle.

Three DIFFERENT multi-agent surfaces — do not conflate them:
- **In-session subagents** (Agent/Task tool) — show in the **bottom agent strip** of the current session (`main` + `<subagent>` rows, `↑/↓` to select, `Enter` to view) and in `/agents` (Running tab) / `/tasks` (attach). **Foreground** subagents BLOCK the parent while they run — the parent can't accept input until they return (Claude Code 2.1.x makes a foreground dispatch synchronous; CC issue #71768). **Background** ones (`run_in_background: true`) run concurrently so the **PARENT STAYS INTERACTIVE**, and as of CC's **2026-W26** change their permission prompts/questions now **SURFACE in the parent session** (no longer auto-denied), so a background subagent CAN ask. Both kinds stay visible in the bottom strip (background is NOT the hidden `claude --bg` daemon). This is the surface the **`/autopilot`** skill uses when it delegates a unit — an in-session **background** `autopilot-worker` (re-invokes the loop on completion).
- **Agent view** (`claude agents`, v2.1.139+) — a SEPARATE full-screen list of `claude --bg` background daemon sessions across projects (NOT the bottom strip), `--json` states working|blocked|done|failed. Use for handing off independent sessions and checking back.
- **Agent teams** (`CLAUDE_CODE_EXPERIMENTAL_AGENT_TEAMS=1`, experimental) — concurrent full sessions you switch between (Shift+Down) and message directly; for parallel independent work, not serial issue-by-issue.

Like `/goal`, only the USER can type `/loop` — a skill prints the line to paste.

#### Verification tools

The implementation tiers benefit from explicit verification paths:
- **Frontend**: Chromium extension or Playwright MCP
- **Backend**: test runners, DB inspectors
- **Desktop**: Computer Use

Wire these into the workflow so Claude can self-verify without asking you to "check it".
````
