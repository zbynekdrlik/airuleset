### Git Fetch First

Before any branch comparison, merge, rebase, or code change on a branch: `git fetch origin` (then `git merge origin/main` before edits) — stale refs mean wrong comparisons, conflicts and wasted CI cycles. Hooks cover session start (`session-start-fetch.sh` fetches, and fast-forwards a provably clean branch, #314) and the push (`pre-push-base-sync.sh`); fetching again mid-session before a comparison or merge stays yours.
