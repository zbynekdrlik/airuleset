# Recovering a dead lane or a lost push

Read this when a worker died or stopped reporting, when you resume a unit another worker started, or when a push or integration seems to have disappeared.

## Is it dead?

A worker that no longer wakes you is presumed dead, whatever the reason (API error, rate limit, its own ended turn). `SendMessage` can redirect one that still runs or can be resumed, and costs nothing to try. If nothing useful comes back, dispatch a fresh worker with everything it needs in the prompt. A printed `resets HH:MM` is no reason to wait: your own turn proves that the account has capacity. Do not hold other finished branches for the dead one.

## Find what it left

Its commits are safe: a worktree branch is a normal ref in the shared `.git` and outlives the worktree directory.

1. **The branch.** An auto-named worktree uses `worktree-agent-<agentId>` in the directory `agent-<agentId>`, so the dispatch record or the death notice names it. Otherwise run `git log --all --oneline -20 --grep '#<N>'` and then `git branch --contains <sha>`. Do not guess from `git branch --list 'worktree-agent-*'`: many old lanes are in there, and the wrong name puts a new worker on top of someone else's work.
2. **The local branch is gone too** (lost `.git`, new clone): workers push a backup after every commit. Restore it with `git fetch origin 'refs/autopilot-wip/<branch>:refs/heads/<branch>'`.
3. **Uncommitted edits** exist only in the worktree. Look with `git -C <worktree> status --porcelain`.
4. **Comments on the ticket** say how far it got: validation, anchors, review, `LANE-RETURN:`. The review subagent's verdict may still be readable at the end of its output file under `/tmp/claude-*/…/tasks/<agent-id>.output`; post it on the ticket, or the review has to be done again.

No commits and no edits: dispatch normally, there is nothing to resume.

Everything committed, the review comment posted and the worktree clean: the lane is finished even without a return message. Review and integrate it as usual instead of dispatching again.

## Resume it

1. **Save uncommitted edits yourself.** The backup holds only committed work. In the dead worktree: `git -C <worktree> add -A`, commit as `wip: salvage …`, then `git -C <worktree> push origin <branch>:refs/autopilot-wip/<branch>`.
2. **Dispatch a fresh worker with `isolation: "worktree"`** whose first git step is `git merge --no-ff <dead branch>` onto its own branch, resolving the version bump to the batch version. It works in its own new worktree. It cannot take over the dead one: Claude Code pins an isolated worker to its own directory and answers `ISOLATION MISMATCH` to any `cd` or `git -C` elsewhere, and a subagent's working directory is reset after every Bash call.
3. **Tell it what exists:** the branch, the shas of the version bump, RED, GREEN and salvage commits, the id of the design comment it continues under, and where the last worker stopped.
4. Afterwards integrate the new branch and delete both. The run-card is deduplicated per ticket, so a second worker cannot send it twice.

## A push that seems lost

A `/compact` or a restart can drop the handle of a background `airuleset.py push` while the process keeps running. Do not start a second one. Find it with `pgrep -af "airuleset.py push"`, wait for that pid, and confirm with the sha of `origin/main` and the end of its log.

## Cleaning up

- Delete a lane's branch, worktree or `refs/autopilot-wip/*` ref only after `git merge-base --is-ancestor <branch> <target>` confirms that it is merged. This also covers the unused worktree of a failed resume.
- Merged, clean and idle worktrees are removed by the watchdog and by `airuleset.py sweep-worktrees`; a worktree with uncommitted files or a running process is left alone.
