### Claude Code Tooling (2026)

Use built-in Claude Code features that speed up autonomous work; suggest them when relevant. History + rationale: `.claude/rules-reference/claude-code-tooling-history.md` (#859, #1461).

#### Effort levels

`high` is the default. Use `xhigh` only for genuinely hard coding/agentic work, `max` only for frontier debugging or architecture, `low`/`medium` for trivial, mechanical or read-only work. The MAIN runs the user's `/model` choice (managed Opus 5.5): leave it, raise depth per session with `/effort`. Subagent model/type/count is your native choice (`model-awareness.md`). **ultracode** = `xhigh` + permission for multi-agent workflows: a per-session opt-in, not a launch flag (owner 2026-08-30). Workflows: companion `skills/claude-code-workflows/DEEP.md` (#859).

#### Autonomous Goals (`/goal`)

`/goal <condition>` loops until a transcript-only evaluator confirms the condition. Use it for verifiable end states (CI green, backlog empty), never for ambiguous scope or a destructive step; a whole backlog = the `/autopilot` skill. The evaluator reads no files, so each cycle prints its proof (test output, CI status, DOM read) into the turn, and the condition names every gate (`all issues closed AND CI all-green AND PR mergeable+clean`) or it declares done early. A one-off goal appends `…or stop after N turns`; an operational 24/7 loop has no turn cap (#998). Writing a condition, `/loop`, Agent view, agent teams: companion `skills/claude-code-tooling-deep/DEEP.md` (#1461).

#### Verification tools

Frontend: Chromium extension or Playwright MCP. Backend: test runners, DB inspectors. Desktop: Computer Use. Wire them in so Claude self-verifies without asking you to "check it".
