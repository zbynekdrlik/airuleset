### CI monitoring

After a push, follow the run until every job has finished, including deploy, e2e and release jobs. The work is done when all of them pass; don't report before that.

- Wait inside one Bash call with a bounded loop, not one call per poll and not `gh run watch` (`block-ci-poll-repeat.sh`). The recipes load with `gh run` commands from `skills/ci-monitoring-deep/DEEP.md`.
- A subagent waits in the foreground: it ends as soon as it has no foreground call, and a background poll then wakes the parent instead (`block-subagent-bg-ci-poll.sh`).
- On a failure read `gh run view <run-id> --log-failed` and fix the cause. One rerun may rule out a transient; the same failure twice is real.
