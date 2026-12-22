### When a gate fails or a ticket comes back

#### A red gate during autonomous work

Read the failure (`gh run view <run-id> --log-failed`), fix the root cause, push, and follow the run again until every job is green. A failing CI is part of the work, not a reason to stop and ask. The owner is asked only for a real scope decision or for an action on the list in `no-destructive-remote-actions.md`; when everything is merged, deployed and verified, you send the completion report.

These do not fix anything, so do not use or propose them:

- `gh pr merge --admin` or any other way around branch protection (`hooks/block-history-rewrite.sh` blocks it);
- skipping or ignoring the failing test, `continue-on-error: true`, turning a check into an advisory one;
- closing the PR and rolling the fix into the next one, or merging now and fixing later;
- merging because an earlier PR was merged in the same state, or because the failed check is "only informational" (codecov, lint).

A PR is ready when `mergeable` is `true` and `mergeable_state` is `clean`. UNSTABLE, BLOCKED, BEHIND and DIRTY each have a cause to remove first.

`stop-check-prose-violations.sh` hard-blocks the unambiguous proposals (admin-merge, "merge despite …", "functionally ready"). Phrases such as "your call" only warn and are never blocked, so when the goal already decides the matter, decide it yourself.

#### Integration friction is a bug

A ticket is expected to pass stream → gatekeeper → PROD on the first hand-off. Stop repeating the lap and fix the cause (a gate check, a script, a template, a rule) when any of these happens:

- a ticket is bounced twice (`round3!` in `slice-quals --bounces`);
- one READY-FOR-REVIEW fails the gate three times;
- a cycle repeats with no code change (CHANGELOG drift, rewording the hand-off text).

A second gate FAIL on the same ticket is an incident of whoever owns the rule or the infrastructure, not only of the stream. Every repeated kind of bounce gets a hook, gate or script within 24 hours. A rule or hook change that measurably raises rounds per ticket or hours to merge is reverted or fixed the same day.

**Pre-flight.** A check that gates a hand-off or a filing must be runnable by the stream before it posts; without that it is not merged. The hooks take their input as JSON on stdin, so a dry run is: feed `{"tool_input":{"command":"<the command>"}}` to the hook and read its exit code.

**Measuring it** (`scripts/audit_bounce_rule_updates.py`):

- `--rounds --repo owner/name` shows the bounce rate per stream, the last 7 days against the 7 before. A flat or rising trend means the 24-hour prevention is not happening.
- `--rounds --repo owner/name --weekly-report` prints the table `| stream | recent | prior | trend | first-pass | treadmill |`. `first-pass` is the share of tickets that never carried `prio:bounce`; below 80 % is an alarm. It covers only tickets that still carry `prio:bounce` or `ready-for-review`.
- `--bypasses --repo owner/name` counts `airuleset:<name>-ok` tokens in commit messages per day.

#### A bypass token is a finding against the rule

When a legitimate change only gets through with `# airuleset:<name>-ok <reason>`, the hook has a false positive. Fix it by narrowing the detection so that this change passes and every real violation is still blocked; do not widen the bypass or only soften the message. The daily number of bypasses should go to zero. The `--bypasses` count sees only tokens inside commit messages; those used on the command line (`secret-ok`, `scope-gate-ok`) are not visible to it.
