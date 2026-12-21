---
name: verify-launched-work-liveness
description: Poll launched long-running work for REAL liveness — a dead process sends no done. Load when launching anything long-running.
user-invocable: false
---

### Work running in the background

Whatever you launch (a build, an encode, a CI wait, a subagent, a workflow) is yours to watch. A process that crashed, was killed for memory or hangs reports nothing, so silence looks the same as progress.

#### Every wait ends also on death and on timeout

- **Background Bash loop:**
  ```bash
  PID=$!; START=$SECONDS
  until grep -q DONE out.log || ! kill -0 "$PID" 2>/dev/null || (( SECONDS-START > 1800 )); do sleep 10; done
  ```
  `until grep -q DONE out.log` alone runs forever when the job dies first.
- **`Monitor`:** the filter also matches failures (`grep -E "progress=|Traceback|Error|FAILED|panic|Killed|OOM|exit"`), and `timeout_ms` is set (at most 3600000). Don't use `persistent: true` to wait for an end. For more than an hour use a background loop that re-arms itself.
- **By hand:** the process is alive (`kill -0 $PID`) and moving (the log grows, the row count rises). If it is dead or stalled, read the log and act.

Know the expected duration when you start. A two-minute job that has been silent for thirty minutes is dead.

**Short wait:** a foreground bounded poll loop. **Long wait:** one background waiter, not a foreground loop repeated every nine minutes, because each repeat is a full turn. A compaction can lose the waiter's notification, so on your next turn check the real state (the run, the log, the branch) and start a new waiter if the old one is gone. The CI recipes are in `skills/ci-monitoring-deep/DEEP.md`.

**A subagent** shows its state in what it produces: its transcript, branch, PR, ticket. If none of that has moved past the expected time, presume it dead and dispatch a new one with the full context; a message to a dead agent gives no error. A foreground subagent blocks you, so know how long it should take before you start it.

**A `stuck-check:` prompt** comes from the watchdog when a session has sat on `⏳` for 30 minutes without progress. Check the real state (`ps`, log time, transcript, `gh run`) and act on it; do not answer with the last claim again. It depends on an honest `⏳` marker. If a session does not react to it, the watchdog escalates once.

#### Killing your own waiter

Many sessions on a shared box run byte-identical loops (`sleep 60`, `gh run view`), and a killed foreign waiter leaves that session waiting forever. So kill only what you can prove is yours:

1. By the PID you hold: `kill "$PID"`.
2. By a unique part of the command: `pkill -u "$USER" -f "gh run view 17234567890"` (the run-id). `-u "$USER"` alone is not enough, because several streams can share one user.
3. Without either: `pgrep -u "$USER" -a -f "<fragment>"`, read the list, kill your PID.

`hooks/block-broad-pkill.sh` blocks generic patterns such as `pkill -f "sleep 60"`, `killall sleep`, `pkill -f "gh run view"` without a run-id and `kill $(pgrep -f "sleep 60")`.

#### After a usage limit (429)

Two kinds, the same two as in `watchdog/decide.py` (`is_usage_cap` and `is_account_dispatch_block`):

- **Session limit** (`… session limit · resets HH:MM`): the printed time is only a hint, and the window often opens earlier. Your own working turn shows that there is capacity now. Resume or re-dispatch the worker at once. If that call gets a 429 too, try again every 10 to 15 minutes, not in a tight loop, and do all work that needs no new agent meanwhile.
- **Monthly spend cap** (`… monthly spend limit · raise it at claude.ai/settings/usage`): only the owner can raise it. Stop dispatching, send one `❓`, probe every 10 to 15 minutes and continue as soon as a call works.
