---
paths:
  - "**/*.spec.ts"
  - "**/*.spec.js"
  - "**/e2e/**"
  - "playwright.config.*"
---

### E2E tests act like a real user

A curl that returns 200 proves that the server runs, not that the button works. The E2E test of a UI feature:

1. opens the page in Playwright,
2. uses the interface (click, drag, type, select),
3. checks the visible result (text, element, value),
4. checks the effect behind it (database, API state, the controlled device).

Each feature has its own test, for example: change a setting, save, reload, and see that it stayed. "The dashboard loads" is not a feature test. The test is committed and runs in CI on every push. After a deploy, repeat the changed workflow on the live app in Playwright and report what you saw.

If Playwright is missing, install it: `npm init -y && npm install -D @playwright/test && npx playwright install chromium`.

A curl or API test fits a pure API endpoint, a WebSocket protocol or backend integration. Call it an integration test, not E2E.
