---
name: regression-test-first
description: Every bug fix needs a RED-before-GREEN regression test in the correct commit order, in the same PR. Load before fixing any bug, and when writing the completion report for a bug-fix PR.
user-invocable: false
---

### Fixing a bug

Two commits in the same PR, in this order (`hooks/pre-push-test-check.sh` checks it at push):

1. **RED:** a test that asserts the correct behaviour. Run it and see it fail because of the bug. Message starts with `test:` or contains `[red]`.
2. **GREEN:** the fix that makes it pass. Message starts with `fix:` or contains `[green]` and names the ticket as `(#N)`. `block-worker-close-trigger.sh` refuses a close keyword in a worker commit; the PR body closes the ticket.

A test written after the fix never failed, so nothing shows that it would catch the bug. An existing test that passed before and after the fix does not count either. Write the most direct test for the failing condition; for a UI bug that is a Playwright test.

**What counts as a bug fix:** a commit message with `fix:`, `fix(`, `bug:`, `bugfix:`, `regression:`, `hotfix:`, `patch:` or `repair:`; a ticket labelled `bug`, `regression` or `defect`; anything the owner called broken. New features and refactors follow `tdd-workflow.md`; docs and comments need no test.

**`[no-test: <reason>]`** in the commit message skips the check. The reason must say why no test is possible ("config-only change, no logic", "auto-generated file"); a bare `[no-test]` is refused, and every use is logged in `~/devel/airuleset/audits/no-test-skips.log`. It is not for a bug whose logic can be tested; if you cannot see how to test it, ask. One accepted case is a condition in CI YAML (`if:`, `needs.job.result`): use `[no-test: ci-yaml conditional logic, not unit-testable outside a real run]` when the workflow itself has a step that asserts the condition.
