### Never Increase Timeouts Without Investigation

**Goal: a failure is fixed at its cause, never hidden by loosening a constraint.** When something that used to work now times out, something changed: find it (diff against the last known-good state — a new migration, a missing index, a startup dependency that now blocks, your own regression) and fix that. Raise a timeout only after you confirmed the operation legitimately takes longer now (a bigger DB, a new required step) and wrote down why.

The same holds for every "make it pass by loosening" move: a flaky test gets its flake cause found, not retries; an API error gets investigated, not swallowed by try/catch; an intermittent CI step gets fixed, not `continue-on-error`; a refused connection gets its readiness cause fixed, not sleep+retry. History: `.claude/rules-reference/no-timeout-band-aids-history.md` (#1461).
