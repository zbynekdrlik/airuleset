### Honest tests

A green test must mean that the behaviour was checked.

- No skipped or empty tests: `#[ignore]`, `.skip()`, `assume!()`, `assert!(true)` (`hooks/block-test-skips.sh`).
- Mock only external network services; internal code runs for real.
- When something a test needs is down (REAPER, a device, a remote service), the test fails, and you tell the owner what must be started. Don't add a fallback, a fake or a skip to get past it.
- A failure is investigated, not called flaky or pre-existing.
