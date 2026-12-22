### Release train (develop → staging → main)

- Once the release PR is open, staging takes only fixes that block the release; anything else waits for the next one.
- A failing check on staging gets a cherry-picked fix. Re-cutting restarts the whole pipeline.
- A failure of the infrastructure (rate limit, timeout) gets a rerun of that workflow.
- The train does not idle: when develop is ahead of main for two hours and nothing is in flight, open the release PR.
- A block caused by an infra change goes to the infra session (ticket and `GATEKEEPER-ACTION (INFRA)` on the hub), not to the owner as a question.
