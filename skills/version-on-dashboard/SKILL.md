---
name: version-on-dashboard
description: Every web dashboard must show v<semver> from git describe, verified by DOM read. Load when working on any web UI.
user-invocable: false
---

### The version label in a web UI

Without it nobody can tell from the page whether a deploy went live, which build a user saw, or that frontend and backend have drifted apart.

- **Format:** `v<major>.<minor>.<patch>(-dev.<n>)?`, optionally with commit and date: `v1.0.97`, `v1.0.97-dev.9`, `v1.0.97-dev.9 (abc1234, 2026-04-27)`.
- **Place:** visible without scrolling on every route (footer, navbar), with `data-testid="version"`.
- **Source:** injected at build time from `git describe`; the backend's `/api/version` comes from the same tag in the same build. No hardcoded `0.1.0`, `unknown` or `v0.0.0-dev` in production.

**Missing label:** when you work on a web project that has none, add it in that same work, before the feature. A new project gets it from the onboarding ticket `foundation: version label na dashboarde`.

**Test in the repo:**

```typescript
test('dashboard shows correctly formatted version label', async ({ page }) => {
  await page.goto('/');
  const version = await page.locator('[data-testid="version"]').textContent();
  expect(version).toMatch(/^v\d+\.\d+\.\d+(-dev\.\d+)?(\s\([0-9a-f]{7}(,\s\d{4}-\d{2}-\d{2})?\))?$/);
  const apiVersion = await page.evaluate(() => fetch('/api/version').then(r => r.text()));
  expect(version).toContain(apiVersion.trim());
});
```

After a deploy the label is read from the live page and compared (`post-deploy-verification`).
