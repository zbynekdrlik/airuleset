---
name: plan-check
description: Audit whether the plan and original prompt were fulfilled 100%. Use when work appears done but before sending the completion report.
user-invocable: false
---

# Plan check

Compare what was asked with what exists, before the completion report.

1. Read the first message of this work again and list every requirement.
2. List every step of the plan (the plan file, the ticket's checklist or the conversation).
3. For each item write where it is done and what proves it: file, commit, test, CI, the live result. Its `- [ ]` line on the ticket is ticked with that evidence; a ticket does not close with open boxes, `- [ ] #child` links included (`block-close-with-open-checklist.sh`).

```
## Plan Fulfillment Audit

**Original prompt requirements:**
- [x] <requirement> — done (<evidence>)
- [ ] <requirement> — NOT DONE: <reason>

**Plan steps:**
- [x] <step> — done (<evidence>)

**Tests:**
- [x] <unit / Playwright E2E / CI> — <file or run>

**Fulfillment: X/Y items complete**
```

Do what is missing now, then report `plan N/N`. An item that turned out to be unnecessary stays in the list with the reason.
