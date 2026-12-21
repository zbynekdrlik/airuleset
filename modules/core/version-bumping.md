### Version Bumping

**Bump the version FIRST — your first commit on `dev`, before feature code, before tests, before anything else.** The order is load-bearing: CI's version-check job fails when `dev` is not strictly higher than `main`, and finding that after a 15-minute run wastes the cycle.

Every time you start work: `git fetch origin`, compare the project's version file (Cargo.toml, package.json, pyproject.toml, … — the project CLAUDE.md names them) on `dev` against `main`, and bump unless `dev` is strictly higher. Re-check after every merge to `main`: the versions then match, so the next commit on `dev` is the bump — the most common miss. History: `.claude/rules-reference/version-bumping-history.md` (#1461).
