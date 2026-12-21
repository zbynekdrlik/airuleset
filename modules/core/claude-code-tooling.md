### Claude Code tooling

- **`/goal <condition>`** keeps a session working until a small evaluator model sees the condition met. The evaluator reads only the conversation, so make the condition provable there (print the test output, the CI status) and complete (`tests pass and CI is green and the PR is clean`), and give a one-off goal a turn limit. Use it for work with a verifiable end, not for design questions. Only the user can type `/goal` and `/loop`.
- **A whole issue backlog** goes through the `/autopilot` skill.
- **Subagents** run in the background (`run_in_background: true`), so the main session stays usable; their questions still reach it. Delegate when pieces are independent and big enough to repay the start-up reading; otherwise do the work directly. The bottom strip and `/tasks` show them; `claude agents` is a different list (background daemon sessions).
- **Skills** load when they help the task. The superpowers plugin says a skill must be used at a 1 % chance and before any reply; that does not apply here. Use its `brainstorming` for a vague request, not for a clear one.
- **Effort** is the user's setting. If work looks shallow on a hard problem, say so and suggest a higher `/effort`.
- Workflow orchestration: `skills/claude-code-workflows/DEEP.md`.
