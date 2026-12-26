### Waiting for CI

The work waits for CI: until every job of the run is finished, deploy, e2e and release jobs included, don't start the next task. A skipped or queued deploy job means you are not done.

Read a run with `gh run view <id> --json status,conclusion` (one API call, one line). `gh run watch` polls so often that it uses up the API limit. Every returned tool call re-sends the whole conversation, so the wait happens inside one Bash call. Choose the shape by the expected wait.

- **Short wait (up to about 10 minutes): Foreground bounded poll loop.**

  ```bash
  DEADLINE=$((SECONDS + ${AIRULESET_POLL_BUDGET_S:-100}))
  for i in $(seq 1 18); do
    s=$(gh run view <id> --json status,conclusion --jq '.status+" "+(.conclusion//"")') || s="ERROR"
    j=""
    if [ "${s%% *}" = "completed" ] || [ $((i % 3)) -eq 0 ]; then
      j=$(gh run view <id> --json jobs --jq '[.jobs[]?|select(.conclusion=="failure" or .conclusion=="timed_out")|.name]|if length>0 then "JOBFAIL "+join(", ") else "" end') || j=""
    fi
    case "$s" in
      completed*) echo "TERMINAL: $s${j:+ ($j)}"; break;;
    esac
    case "$j" in
      "JOBFAIL "*) echo "JOB FAILED (run still in progress): ${j#JOBFAIL }"; break;;
    esac
    if [ "$SECONDS" -ge "$DEADLINE" ]; then
      echo "POLL BUDGET REACHED (not yet terminal): $s"; break
    fi
    sleep 30
  done
  ```

  Set the Bash tool's `timeout` near its maximum (600000 ms) and `AIRULESET_POLL_BUDGET_S=540` with it; one call then covers about 9 minutes. Without the parameter the harness kills the call at about 120 s with no output, which is why the loop ends by itself after 100 s. `block-ci-poll-repeat.sh` allows one such loop per run and answers a second one with the background waiter below, run id filled in. An `autopilot-worker` subagent gets two loops.

- **Long wait: one background waiter** (`run_in_background: true`). It blocks until the end state, so add no trailing `&` and no `nohup`, and it wakes you with exactly one notification.

  ```
  timeout "${AIRULESET_LONG_POLL_BUDGET_S:-10800}" bash -c 'i=0; while :; do
    i=$((i + 1))
    s=$(gh run view <id> --json status,conclusion --jq ".status+\" \"+(.conclusion//\"\")" 2>/dev/null) || s="ERROR"
    j=""
    if [ "${s%% *}" = "completed" ] || [ $((i % 3)) -eq 0 ]; then
      j=$(gh run view <id> --json jobs --jq "[.jobs[]?|select(.conclusion==\"failure\" or .conclusion==\"timed_out\")|.name]|if length>0 then \"JOBFAIL \"+join(\", \") else \"\" end" 2>/dev/null) || j=""
    fi
    case "$s" in
      completed*) echo "TERMINAL: $s${j:+ ($j)}"; exit 0 ;;
    esac
    case "$j" in
      "JOBFAIL "*) echo "JOB FAILED (run still in progress): ${j#JOBFAIL }"; exit 0 ;;
    esac
    sleep 60
  done'
  ```

  On your next turn check the run itself (`gh run view <id>`), because the notification can be lost at a compaction (anthropics/claude-code #29193) while the process keeps running. If the waiter is gone and the run is not finished, relaunch one. Cancel a waiter by its PID or by a pattern with the run id, never `pkill -f "sleep 60"`: other sessions run identical bodies (skill `verify-launched-work-liveness`).

**How both behave.** The status is read on every poll, the heavy `jobs` list only on every third poll and once at the end. A failed `gh` call (502, 504, timeout) means "try at the next poll", never a result. Both wake as soon as any job reports `failure` or `timed_out`, while the run is still going; a `cancelled` job does not wake them, because it follows from another failure or from your own `gh run cancel`.

**In a subagent** a background poll does not work: a subagent without a running foreground call counts as finished and terminates, and the notification goes to the parent. Wait in the foreground, or return the run id to the supervisor for a long wait and stop what you launched. `block-subagent-bg-ci-poll.sh` denies the launch and `subagent-stop-check-bg-work.sh` blocks the end while background work is live.

#### Waiting for a deploy: the version is live, not "the run ended"

After the deploy jobs a run often continues for tens of minutes with e2e tests, while the version is already live. For a deploy or release wait, put this classifier into the foreground loop in place of its jobs read. Its `jq` filter is single-quoted, so it does not fit into the background waiter's `bash -c '…'`.

```bash
DEPLOY_JOB_RE='Deploy to PROD|Disable Maintenance|Smoke'   # deploy-completing set — NEVER the E2E tail; tokens are UNANCHORED regex, so anchor ('^Deploy to PROD$') or pick tail-disjoint tokens
d=""
if [ "${s%% *}" = "completed" ] || [ $((i % 3)) -eq 0 ]; then
  if r=$(gh run view <id> --json status,conclusion,jobs); then
    d=$(printf '%s' "$r" | jq -r --arg re "$DEPLOY_JOB_RE" '
  ([.jobs[]?|select((.name // "")|test($re))]) as $dep
  | if   ($dep|length)>0 and any($dep[]; .conclusion=="failure" or .conclusion=="timed_out")                         then "DEPLOYFAIL "+([$dep[]|select(.conclusion=="failure" or .conclusion=="timed_out")|.name]|join(", "))
    elif ($dep|length)>0 and any($dep[]; .conclusion=="success") and all($dep[]; .conclusion=="success" or .conclusion=="skipped") then "DEPLOYED "+([$dep[]|.name]|join(", "))
    elif .status=="completed"                                                                                        then "TERMINAL "+.status+" "+(.conclusion//"")
    else "PENDING "+.status end') || d=""
  fi
fi
# Check $d BEFORE the loop's own case. DEPLOYED -> break (version is live). DEPLOYFAIL -> break (deploy broke). TERMINAL -> break (run ended before a deploy-set match; check DEPLOY_JOB_RE). Empty -> not read this poll, or gh failed: poll again.
```

`DEPLOYED` counts even when a later e2e job fails; that failure is handled on its own. Confirm it with a version read from the live target (the label in the page, a health endpoint, the module version over the API). The end of the run is never the re-entry gate for a ticket parked on the release.

#### After a failure and after the merge

`gh run view <run-id> --log-failed`, fix the cause, push, follow the new run. A self-hosted runner we maintain is ours to repair over SSH. After the merge follow the main run and every release or deploy workflow to the end.

**A job for GitHub's own machines is queued for a long time while GitHub's status page is green:** all projects share about 40 machines, and another project's run holds them. Wait (a job for a self-hosted runner waits for that runner: look at it). A run cancelled and started again goes to the end of the queue. `gh api --paginate "repos/zbynekdrlik/<repo>/actions/runs/<id>/jobs?per_page=100" --jq '.jobs[].status' | sort | uniq -c` counts the jobs of a run that you suspect; tell its project when it holds more than 20.
