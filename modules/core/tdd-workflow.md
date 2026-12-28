### Tests

Every change ships with a test that can fail on the behaviour it claims to check, in the same PR.

- **Bug fix:** commit the failing test before the fix (`regression-test-first.md`), because a test written afterwards never proved that it catches the bug.
- **Feature:** test first or in the same PR. A UI feature gets a Playwright test through the real browser.
- **While fixing, existing tests are read-only.** A test that is wrong is corrected in its own commit with the reason. Don't special-case test inputs in the code; if a test looks impossible, say so.
- **How much to run:** by hand the tests for what you changed, once. The full suite runs in CI, not on the machine all projects share. Don't re-run passing tests or benchmark unless asked. For a hard bug or a risky change (a migration) check as much as you need.
