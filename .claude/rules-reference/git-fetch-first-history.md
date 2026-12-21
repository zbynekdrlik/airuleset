# git-fetch-first — History & Rationale (#1461)

Never injected. Holds the text that left the always-on module
`modules/core/git-fetch-first.md`, so nothing is lost when the module shrinks.

## Pre-#1461 module text (verbatim, 2026-12-21)

#1461 rewrote the always-on module as a goal plus completion criteria: the
numbered procedure became the criteria (its order did not matter, or the one
load-bearing order stayed in the module), and the anti-pattern list, which
restated the rule, left the always-on text. Nothing the module requires
changed; the earlier wording is kept here verbatim.

````markdown
### Git Fetch First

Before any branch comparison, merge, rebase, or starting code changes on a branch: `git fetch origin` (then `git merge origin/main` before edits). Stale local refs → wrong comparisons, conflicts, wasted CI cycles.

Largely hook-covered: `session-start-fetch.sh` (SessionStart) fetches automatically at session start and, when it is PROVABLY safe (clean tree, no in-progress git operation, a real fast-forward), also fast-forwards the local branch to match — so a long-lived, mostly-passive session's on-disk files (project CLAUDE.md included) never sit stale behind origin (#314); `pre-push-base-sync.sh` blocks a push that would create a conflicting PR. The un-hooked slice is YOURS: mid-session, fetch again before any branch comparison or merge decision — a session-start fetch goes stale over a long session.
````
