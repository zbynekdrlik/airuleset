---
name: post-deploy-verification
description: Three-layer post-deploy check (liveness, version-match via DOM read, functional Playwright E2E). Load after any deploy.
user-invocable: false
---

### After a deploy

Three checks on the live target, in this order. A deploy step that exited cleanly is not one of them, because the app may have crashed at start.

1. **Liveness.** The process runs (`pgrep`; on Windows `tasklist | findstr app`) and the health endpoint answers.
2. **Version.** Open the page in Playwright, read the version label from the DOM (for example `[data-testid="version"]`) and compare it with what you deployed (`git describe`, `package.json`, `/api/version`). Curl reads the API, the user sees the page, so curl does not replace this. Frontend and backend show the same version. If it is wrong, the deploy failed silently: look at the CDN cache, a stale service worker, a skipped build or a wrong host. A page without a version label gets one first (`version-on-dashboard`).
3. **Function.** In Playwright go through the feature you changed as a user would, at the real address (not localhost): the page shows the right state, the effect reached the backend or the target system, and the browser console has no errors or warnings.

Write the values you saw into the report's `Výstup:` token, for example `Výstup: dev frontend shows v1.0.97-dev.9 (matches /api/version)`.

**Shadow boxes.** A stream box runs on a snapshot of prod that ages. Version and function can be checked there. For any statement about current PROD data refresh it first (odoo-erp: `REFRESH-DEV-BOX-FROM-PROD: <stream>`) and state source and time ("fresh refresh at 14:20"); a quick recreate of the old snapshot does not count.

When a tool cannot connect, try another one (curl, MCP, SSH) and check that the deploy finished and the port is open before you call the target unreachable. A failed check is fixed at once; until then the deploy is not done.
