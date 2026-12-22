### Tests

Every change ships with a test that can fail on the behaviour it claims to check, in the same PR.

- **Bug fix:** commit the failing test before the fix (`regression-test-first.md`), because a test written afterwards never proved that it catches the bug.
- **Feature:** test first or in the same PR. A UI feature gets a Playwright test through the real browser.
- **While fixing, existing tests are read-only.** A test that is wrong is corrected in its own commit with the reason. Don't special-case test inputs in the code; if a test looks impossible, say so.
- **How much to run:** the tests for what you changed, once, and the full suite once at the end or in CI. Don't re-run passing tests or benchmark unless asked. For a bug that is hard to reproduce, or a risky change such as a migration, check as much as you need.
