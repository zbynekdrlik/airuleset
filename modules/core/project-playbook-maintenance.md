### Per-Project Playbook — Boundaries, Router, and Post-Ticket Mandate

Each project keeps a maintained **playbook**: path-scoped rules in its own `.claude/rules/<area>.md` with `paths:` frontmatter (the default destination for procedures and gotchas), indexed by a lean `## Playbook router` in the project `CLAUDE.md`. `.claude/skills/<area>` holds only a workflow invoked by name; the project `CLAUDE.md` only rules that apply to EVERY ticket; memory (local, not git) holds preferences and every secret — a credential never goes into a committed file; global rules stay cross-project.

**Routing:** a `.claude/rules/<area>.md` arrives on its own when you touch a matching file — read it, don't re-derive it; load a matching `.claude/skills/<area>` workflow FIRST.

**Post-ticket mandate:** run the `playbook-review` skill **po každom tickete**, before the completion report — its result is the report's `playbook:` token (or a `📔 Playbook:` line), enforced by `stop-check-prose-violations.sh`. The skill carries the full boundary table, the router template and the secret-scrub gate. History: `.claude/rules-reference/project-playbook-maintenance-history.md` (#1461).
