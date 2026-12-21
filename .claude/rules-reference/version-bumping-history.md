# version-bumping — History & Rationale (#1461)

Never injected. Holds the text that left the always-on module
`modules/core/version-bumping.md`, so nothing is lost when the module shrinks.

## Pre-#1461 module text (verbatim, 2026-12-21)

#1461 rewrote the always-on module as a goal plus completion criteria: the
numbered procedure became the criteria (its order did not matter, or the one
load-bearing order stayed in the module), and the anti-pattern list, which
restated the rule, left the always-on text. Nothing the module requires
changed; the earlier wording is kept here verbatim.

````markdown
### Version Bumping

**BEFORE writing ANY code, bump the version. This is your FIRST action on `dev` — before feature code, before tests, before anything else.**

#### Mandatory version check (EVERY time you start work)

```bash
git fetch origin
# Compare version in the project's version file (Cargo.toml, package.json, pyproject.toml, etc.)
# If dev version <= main version → BUMP NOW
```

1. If the version on `dev` is not **strictly higher** than `main`, bump it immediately.
2. Make the version bump your first commit — not your last, not "after CI passes", not "when the PR is ready".
3. **After a PR merge:** When a previous PR was merged to `main`, the versions now match. The next commit on `dev` has to bump the version before any other changes. This is the most common failure — Claude starts coding a new feature without noticing the version now matches main.

#### Why this matters

CI pipelines include a version-check job that fails if `dev` version ≤ `main` version. Discovering this AFTER a 15-minute CI run wastes an entire cycle. Bumping first catches it in 5 seconds.

#### Anti-patterns (ALL of these are wrong)

- Starting feature work → CI fails on version check → bumping then → wrong. Wasted a CI cycle.
- "I'll bump the version in the final commit" → wrong. Bump FIRST, not last.
- Previous PR merged → starting new work without checking versions → wrong. Always check after merge.
- "Version check passed last time" → wrong. That was before the merge. Check again NOW.

#### Where to bump

Each project defines its own version files (Cargo.toml, tauri.conf.json, package.json, etc.). Check the project's CLAUDE.md for specifics.
````
