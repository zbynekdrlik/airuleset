### Working tickets → skill `batch-issue-development`

Before the first code commit, write the design on the ticket (`gh issue comment <N>`, or `airuleset.py design-record`, whose `--help` has the template): the cause found in the code, the approach chosen, the alternative rejected and why, plus the lines `Triage: trivial | non-trivial` and `Shared-benefit:` (house stack: `Stack parts:`). One honest paragraph is enough for a trivial fix; a non-trivial one also has numbered approaches with their trade-off and an `Architektúra:` section. A commit without it is refused.

Related small tickets go into one branch, one PR and one CI run. The skill has the limits.
