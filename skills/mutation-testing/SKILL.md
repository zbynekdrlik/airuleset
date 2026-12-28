---
name: mutation-testing
description: Mutation testing policy — diff-scoped ≤20-min PR gate. Load before adding or debugging a mutation CI job.
user-invocable: false
---

### Mutation testing

Coverage shows that tests run the code; mutation testing shows that they would notice a change. Two tiers:

1. **PR gate:** only the diff, blocking, aim under 15 minutes, `timeout-minutes: 20` at most.
2. **Full sweep:** the whole tree, not on the PR path; a ticket of its own when the owner asks for one.

A surviving mutant in your diff means a missing assertion: write it and push again.

The whole run belongs to CI, where it is free: by hand it builds the project again on the computer all projects share (`block-local-mutants.sh` refuses it when a workflow has the job). To look at one survivor before the push: `cargo mutants -f <file> --re <function>`.

#### Rust PR gate (cargo-mutants)

```yaml
mutation-testing:
  needs: [test]          # the test job already proved the baseline
  timeout-minutes: 20
  steps:
    - uses: actions/checkout@v4
      with: { fetch-depth: 0 }
    - uses: taiki-e/install-action@v2
      with: { tool: cargo-mutants,cargo-nextest }   # prebuilt, no `cargo install` in CI
    - run: |
        git diff origin/${{ github.base_ref || 'main' }}...HEAD > pr.diff
        cargo mutants --in-diff pr.diff --baseline=skip --test-tool=nextest --jobs 2 -- --all-targets
```

In the repo:

- `.cargo/mutants.toml`: `profile = "mutants"`, `exclude_globs` for generated code, never `test_workspace = true`;
- `Cargo.toml`: `[profile.mutants]` with `inherits = "test"` and `debug = "none"`;
- slow integration and E2E tests stay out of the per-mutant suite, because they would run for every mutant. nextest does not run doctests, which is wanted here.

**Over 15 minutes** is a fault in the setup: add the missing settings above, split into 2–4 matrix jobs (`--shard 0/2`, `--shard 1/2`; cargo-mutants counts from 0), narrow the scope. Don't raise the timeout and don't remove the gate. A long-lived branch grows its diff towards the full tree, so merge small PRs often.

**A matrix with more jobs gets `max-parallel: 10`.** All projects share about 40 GitHub machines, handed out in the order of arrival, so one run with hundreds of shards stops the CI of every other project. `pre-push-lint.sh` refuses a changed workflow that can hold more than 20 at once and names the number that fits. The 20 minutes are for one job; a large PR then waits longer itself. Compute the number of shards from the mutants in the diff (`cargo mutants --list --in-diff`, as in songplayer's `ci.yml`): with a fixed 200 each shard only builds. When a project needs hundreds of shards, one mutant costs too much: let it build and test only its own crate, and share the built target between the shards.

#### Full sweep

A `workflow_dispatch` workflow (for example `.github/workflows/mutation-full.yml`), with no `schedule`, `push` or `pull_request` trigger, because a job of several hours would block development on shared runners. It runs sharded (`cargo mutants --shard ${{ matrix.shard }}/8 --baseline=skip`, `matrix.shard` 0 to 7), on GitHub-hosted runners; a repo bound to special hardware uses its own runner label, not the development runner. Survivors go into one `test-quality` ticket per sweep, with one `- [ ]` line per area. The job fails only when the tool itself could not run.

#### TypeScript (StrykerJS)

The PR gate runs `--incremental` with the report restored from the main branch, with `thresholds.break` at 50 or more and the same time limit. A `--force` full run now and then keeps the incremental state honest.
