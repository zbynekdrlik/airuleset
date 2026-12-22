### PR merge policy → skill `pr-merge-policy`

When every gate is green, merge without asking. Green means `mergeable: true` and `mergeable_state: "clean"`; UNSTABLE is not clean, and `gh pr merge --admin` is never used. A project with `<!-- airuleset:merge=manual -->` waits for the owner. Reduced-authority streams stop earlier: check `python3 ~/devel/airuleset/airuleset.py authority`. The skill has the full checklist.
