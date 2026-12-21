### Fix the cause

When CI fails or a gate blocks, fix what is wrong and let the gate pass. Skipping a test, `continue-on-error`, or merging anyway only moves the failure to the owner.

A ticket should pass on its first hand-off. One that comes back from review twice has a cause outside itself (a missing check, a wrong rule): fix that instead of a third round. Trend: `scripts/audit_bounce_rule_updates.py --rounds`. Details: `skills/autonomous-quality-discipline-deep/DEEP.md`.
