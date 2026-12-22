---
name: ci-monitor
description: Monitor GitHub Actions CI pipelines after pushing code. Use after every push to ensure all jobs pass before reporting success.
user-invocable: false
disable-model-invocation: true
---

# After a push and after a merge

The waiting recipes are in `skills/ci-monitoring-deep/DEEP.md`.

**Find the run:** `gh run list --branch <branch> --limit 3`, then follow the one for your current HEAD.

**Before you report a PR as ready:**

```bash
gh api repos/OWNER/REPO/pulls/NUMBER --jq '{mergeable: .mergeable, mergeable_state: .mergeable_state}'
```

Ready means `mergeable: true` and `mergeable_state: "clean"`. For `behind`, run `git fetch origin && git merge origin/<base>` and push; for `blocked`, `unstable` or `dirty`, remove the cause.

**After the merge to main:** follow the main run (`gh run list --branch main --limit 1`) and every release or deploy workflow it starts. The merge is finished when all of them have passed.
