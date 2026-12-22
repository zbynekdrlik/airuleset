---
name: pr-merge-policy
description: Full dev-to-main PR merge procedure — default auto-merge, manual-marker opt-out, reduced-authority scope. Load when merging.
user-invocable: false
---

### Merging a PR

1. Open the PR from `dev` to `main`.
2. Every gate is green:
   - all CI jobs;
   - `mergeable: true` and `mergeable_state: "clean"` (UNSTABLE, BLOCKED, BEHIND and DIRTY are not ready):
     ```bash
     gh api repos/OWNER/REPO/pulls/NUMBER --jq '{mergeable: .mergeable, mergeable_state: .mergeable_state}'
     ```
   - both review passes, `/review` and `/requesting-code-review`, at 0 🔴 0 🟡 0 🔵;
   - for a bug fix, the failing test commit before the fix commit (`regression-test-first`).
3. Merge it yourself with a merge commit (no squash, no rebase).
4. Follow the main run and the deploy to the end and check the live result (`post-deploy-verification`).
5. Send the completion report. The device ping follows from its marker.

A red gate has a cause to fix, also when the check calls itself informational. `gh pr merge --admin` is never used. If the owner said to hold a PR, that wins for that PR.

**Manual projects.** With `<!-- airuleset:merge=manual -->` in the project's `CLAUDE.md` (only the owner adds or removes it), stop at the green PR. Send its URL in the question block (`user-questions-slovak.md`) ending `❓ NEEDS YOU: schváliš merge PR #N (<názov>) do main a nasadenie?`, and wait for the answer. The marker covers the merge and the deploy after it. An old `airuleset:autopilot=auto-merge` marker has no meaning any more; remove it when you edit that file.

**Reduced-authority streams** (`python3 ~/devel/airuleset/airuleset.py authority` prints something other than `full`) do not merge to main or deploy:

- `branch-merge` ends at its PR merged into the project's integration branch and then posts the same `READY-FOR-REVIEW:` hand-off comment as below; without it the gatekeeper does not see the work.
- `fork-no-merge` pushes its fork branch and posts the `READY-FOR-REVIEW:` comment; it opens no PR.
- Neither profile ever closes the ticket itself. The exception is odoo-erp: after the gatekeeper has posted its review verdict and removed every queue label, the delivering stream closes it with an evidence `--comment`.

**What this covers:** your own dev→main PRs in the owner's repos. For a third-party repo, a PR you did not drive, or a release tag to an external registry, ask first. Destructive actions are never part of a merge (`no-destructive-remote-actions.md`, `database-migrations.md`).
