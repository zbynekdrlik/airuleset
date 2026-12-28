---
name: ci-push-discipline
description: Pre-push checks, base-sync, and post-push CI-run hygiene (no concurrency-group assumptions, cancel superseded runs). Load before and immediately after every git push.
user-invocable: false
---

### Pushing

A push starts a CI run of 15 to 20 minutes, so push once per cycle.

**Before the push**

1. Bump the version if it is due (`version-bumping.md`).
2. Merge the base: `git fetch origin && git merge origin/<base>`. Being behind means CI runs on an old state and a conflict costs a second run. `pre-push-base-sync.sh` blocks a push that would create a conflicting PR; resolve the conflict instead of bypassing it.
3. Run the linter and fix what it finds: Rust `cargo fmt --all --check`, Python `ruff check .`, Node.js `npm run lint`. Test here what you changed; the whole project is built and tested by CI, the merge gate.
4. Look for a run already going on the branch: `gh run list --branch <branch> --limit 10 --json status,databaseId,headSha,event` (`--status` takes a single value, so filter for `in_progress` and `queued` yourself).

**After the push**

- Follow the newest run for your HEAD (`ci-monitoring.md`). A push and a pull_request run for the same commit are both valid; follow both.
- A repo cancels the older run by itself only if its workflow declares a concurrency group, and most do not. The `post-push-ci-cleanup` hook cancels runs whose commit is an ancestor of your HEAD. A run on a commit that is not an ancestor is left alone; cancel it with `gh run cancel <id>`.
- A workflow without a concurrency group, or with a duplicate push and pull_request trigger, is fixed in the same PR or noted on the current ticket: `concurrency: { group: "ci-${{ github.workflow }}-${{ github.ref }}", cancel-in-progress: true }`.
- When CI fails, collect all failures, fix them in one commit and push once.
