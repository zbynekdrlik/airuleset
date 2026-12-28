# Interactive start (`/autopilot dialog`)

Only for the `dialog` argument. Run it after Step 1 and before Step 2, both parts on every start, so that a skipped ticket is weighed again each time.

`AskUserQuestion` shows about four options per question. Print the full list first, split the options over several questions, or offer the oldest ones and let the user add other numbers through "Other". Present every list neutrally: no recommendation which to skip or close, and no remark about prod or hardware (`approval-scope.md`).

## Step 1b — Skip review and picker

Make sure the label exists: `gh label create autopilot-skip --color ededed --description "Excluded from autopilot runs" 2>/dev/null || true`.

1. **Un-skip.** `gh issue list --state open --label autopilot-skip -L 100`. Print them (`#N <title> (Xd old)`) and ask with `multiSelect: true` which should come back; for each, `gh issue edit <N> --remove-label autopilot-skip`. Default: keep all skipped.
2. **Skip.** Print the open backlog and ask with `multiSelect: true` which tickets to leave out of this run; for each, `gh issue comment <N> --body "ROZHODNUTÉ (owner, <date>): skip, picked at the start of /autopilot"` and `gh issue edit <N> --add-label autopilot-skip` (without the owner's word on the ticket the label comes off again by itself). Then print `skipping #A #B … · working N issues`. Selecting none is the normal case.

## Step 1c — Close obsolete issues

Print the remaining backlog and ask with `multiSelect: true` which tickets no longer make sense. For each, `gh issue close <N> --comment "Closed at /autopilot start — obsolete per user."`. Default: close none. The user can also say `close #N (reason)` at any other time.
