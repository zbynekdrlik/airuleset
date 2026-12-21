### Verifying the work yourself

A running process, a 200 response or a loading page shows only that the app did not crash. Verification exercises the thing you changed and reads the result where it ends up.

#### After a deploy

1. **Liveness:** the process runs, the health endpoint answers, the page loads.
2. **Functional verification:** use the changed feature the way a user does and read the effect in the target system. Changed an EQ control: set a value, read it back from REAPER. Fixed a form: submit it and read the stored record.
3. **What the user sees:** open the page in Playwright and read the DOM or a screenshot. You have a browser and SSH, so look yourself instead of asking the owner what is on the screen.
4. **Report the values you saw:** `EQ band 1 set to +6 dB over the API, REAPER shows +6 dB on track 3`, not "should work". The report's `Výstup:` token carries them (`completion-report.md`).

A mobile app is verified on the emulator (`adb`) or the simulator. The owner's phone is only for the final acceptance, never for debugging rounds.

#### "What is on PROD?" is a self-service question

Decision tree for a prod-STATE READ (is user X in group Y, a count, a setting, the text of a sent mail):

1. **The stream's own read-only channel**, where the project has one (odoo-erp montalu: the read-only handover API account; the Money read-only tunnel). When a call fails, read the error body and try a narrower method: a 500 on a broad `users` read is a permission limit on one field, and `has_group` for the one user still answers the question.
2. **A fresh copy of prod**, the universal fallback for data, groups, settings and mail content. Post `REFRESH-DEV-BOX-FROM-PROD: <stream>` on the repo's tracking ticket; in 20–40 minutes the stream box has the current prod data with full `psql` and `odoo shell`. The copy is minutes old, which is authoritative for state. If your copy is older than the event you are looking at, refresh it.
3. `UNVERIFIED` or a hand-off to the gatekeeper is the last choice for a prod read, after 1 and 2 have failed.

Ask the gatekeeper only for what the refresh leaves out: the session store `/var/lib/odoo/sessions/`, odoo and nginx container logs, `~/.secrets`, docker and nginx runtime state (odoo-erp `.claude/rules/prod-ro-clone-accounts.md`). `hooks/block-gk-request-without-selfservice.sh` refuses such a request without a `Self-service-checked:` line, and one about data must cite `refresh <run-id|comment-id> at <ISO-UTC>` newer than the event. `stop-check-prose-violations.sh` blocks a "cannot verify on PROD" message to the owner that shows no attempt.

Different from a state read is a code path that no test environment can trigger (a dead upstream feed, logic that only a real prod event starts). That is a legitimate `UNVERIFIED: <path>`, and the gatekeeper checks it at release (`skills/process-subdev`). "Cannot verify the state of prod" in a hand-off is not; it comes back as a finding.

#### When something blocks the check

A tool error, a failed login or an unexpected response is part of the work:

1. Read the whole error: body, stack trace, reference id.
2. Look for the cause: recent commits and settings, server logs, the provider's status page.
3. Reproduce it away from the live target with curl, a unit test or a Playwright script; fix it there, then repeat the same flow live.
4. Ask the owner only when it needs something only they have.

**A missing utility** (`command not found`, `ModuleNotFoundError`) is installed at once: `sudo -n apt-get install -y <pkg>`, `pip install`, `npm i -g`. Don't switch to a weaker workaround. No sudo on a restricted box: `python3 ~/devel/airuleset/airuleset.py gk-request --title "..."`. A dependency the fleet needs permanently goes into `RUNTIME_DEPS` in `airuleset.py`. A heavy build toolchain is not installed on a shared-stream box (`hooks/block-heavy-build-toolchain.sh`); build on dev2.

**Playwright** is installed and enabled on every managed box, in every project; Chrome starts with the first browser call. A failing `browser_*` call is a fault to debug (browser cache, MCP server), not a missing tool.

**A tool, login or permission you really lack** is what you ask for, with concrete options:

> I need `<capability>` to verify `<flow>` myself. Options: (a) `<concrete option>`, (b) `<concrete option>`. Until then I cannot test `<flow>` end to end.

The owner provides the access and you run the test. Only when they say it is not possible (their personal account, a device in their hands), write what remains open:

```
UNVERIFIED: <what> — <why it cannot be checked from here>. Checked instead: <what you did verify>.
```
