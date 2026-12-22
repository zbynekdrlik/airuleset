### Two-Branch Workflow

Two branches: `main` (production) and `dev`. Work is committed on `dev` and reaches `main` through a PR with a merge commit (no squash, no rebase). No feature or fix branches. The project's `CLAUDE.md` names exceptions: `master`, or develop/staging/main for Odoo.

An isolated worktree branch is temporary: merge it into `dev`, then delete it. A shared checkout has one writer at a time.
