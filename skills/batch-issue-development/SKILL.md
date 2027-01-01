---
name: batch-issue-development
description: Encouraged bundling of related issues — gate ≤300 LoC/issue, ≤4 issues/PR; single-feature-single-PR. Load at /autopilot start.
user-invocable: false
---

### Working tickets, alone or in a bundle

#### The design comment, before the first code commit

Write the body to a file and post it with `python3 ~/devel/airuleset/airuleset.py design-record` (`--help` prints the template); a plain `gh issue comment <N>` with the same sections counts too. `gates/commitdesign.py` refuses a code commit without it.

- `Triage: trivial | non-trivial`.
- The root cause found in the code, the approach chosen, the alternative rejected and why. For a trivial fix one honest paragraph is enough.
- Non-trivial (a new service, CLI, daemon or other long-lived component, several valid approaches, an unclear cause): numbered approaches with a trade-off comparison, and an `Architektúra:` section with the structure and the framework used, or why none fits, from source you read.
- `Shared-benefit:` who else this helps, or that it is for one client only. On the house stack `Stack parts:` takes its place: what is taken from which stack, what new goes into one, what stays at home because no other project has or needs it (`~/.claude/rules/stack-parts.md`).

A real fork that only the owner can decide goes out as a `❓` question; continue with what does not depend on it.

#### When to bundle

Related tickets go together on one branch, one PR and one CI run when their focus allows. Related means the same area: the same module, area label or files; a generic type label like `bug` is not an area. An unrelated small ticket is not a bundle partner. Bundle or split is your decision.

Every ticket in the bundle:

- ≤ 300 LoC changed;
- no DB schema change or migration;
- no breaking change of a public API (HTTP routes, exported types, CLI flags);
- no change of a security boundary (auth, permissions, secrets);
- no cross-cutting refactor (a rename over more than 5 files, a major dependency or framework upgrade);
- does not wait for a decision that is still open with the owner.

The whole bundle: ≤ 600 LoC and ≤ 4 issues. Above either limit, split into two PRs at a ticket boundary. A ticket that fails a condition gets its own PR, before or after the bundle.

#### Working through it

For each ticket: read it with comments, check that it is still true (`verify-issue-still-valid`), design comment, implementation with tests, local lint and tests, commit citing `(#N)`. A close keyword in a worker's commit is refused (`block-worker-close-trigger.sh`). The PR body closes the tickets, with `Closes #N` on its own line for each. Then start the next one without asking. A review of a member also checks its structure: growing scripts without structure in production code, a second copy of something the repo already has, files over about 1000 lines or functions over about 300.

Then one push, one CI run, one PR (`Bundle: fix #12 + #15 + #18 — <summary>`), merge and deploy (`pr-merge-policy`), and one completion report that names all tickets. A red CI is fixed inside the batch.

Stop in the middle only when a ticket turns out to fail a condition (take it out into its own PR), when two tickets contradict each other (ask the owner), or before an action listed in `no-destructive-remote-actions.md`.

#### One feature is one PR

Schema, module, route, UI and tests of a feature ship together, and so do the planned phases of one ticket (as sequential commits; over the size limits the ticket gets its own single PR, still one). Don't propose a rollout in steps ("PR1 schema, PR2 module, PR3 route, PR4 enable") or a disabled flag to be enabled by a later PR: that is several review, CI and deploy cycles for one thing, `git revert` works on any commit, and switching a feature on is configuration.

Two exceptions: a migration on a live database with a real backfill that must run before the code reads the column, and a production credential that must be in place before the code uses it. Then the preparation goes first and the code follows as one PR.
