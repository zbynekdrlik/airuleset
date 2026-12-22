---
paths:
  - "**/*.spec.ts"
  - "**/*.spec.js"
  - "**/e2e/**"
  - "playwright.config.*"
---

### Browser console: zero errors, zero warnings

A console error or warning is a bug (a WASM panic, an uncaught exception, a deprecation), even when the page looks right. Every Playwright test collects the console and asserts at the end that it is empty:

```typescript
test('feature works with clean console', async ({ page }) => {
  const consoleMessages: string[] = [];
  page.on('console', (msg) => {
    if (msg.type() === 'error' || msg.type() === 'warning') {
      consoleMessages.push(`[${msg.type()}] ${msg.text()}`);
    }
  });

  // ... test logic ...

  expect(consoleMessages).toEqual([]);   // last assertion of every test
});
```

After a deploy, check the console of the live app too; errors there mean the deploy failed.
