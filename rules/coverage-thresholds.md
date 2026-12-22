---
paths:
  - ".github/workflows/*.yml"
  - ".github/workflows/*.yaml"
  - "codecov.yml"
  - ".cargo/mutants.toml"
---

### Coverage thresholds

Every Rust project has a CI job that fails when line coverage drops below the threshold:

```yaml
- name: Install coverage tools (prebuilt)
  uses: taiki-e/install-action@v2
  with: { tool: cargo-llvm-cov,cargo-nextest }
- name: Coverage
  run: cargo llvm-cov nextest --fail-under-lines ${{ vars.COVERAGE_THRESHOLD || '60' }}
```

- The threshold is the GitHub Actions variable `COVERAGE_THRESHOLD`, 60 % by default. It only goes up.
- When you add the job to a project, measure with `cargo llvm-cov nextest` and set the threshold 2 points below the result.
- New code has at least 80 % coverage. A PR may lower the total by at most 1 %, and only with replacement tests.
- Remove a test only when a better one replaces it.
- For a dashboard, export LCOV: `cargo llvm-cov nextest --lcov --output-path lcov.info`.
- Codecov is not a gate and is better left out. If a repo uploads to it, `codecov.yml` sets `comment: false`, because each comment e-mails the owner.
