---
name: comprehensive-logging
description: Log everything — DB tables over ephemeral logs, log levels, anti-patterns. Load before writing debuggable feature code.
user-invocable: false
---

### Comprehensive Logging

These are young projects and their faults are debugged from logs, often days later and without a new deploy. Write enough that the log alone shows what happened.

**Log for every feature:**

- each external boundary: incoming requests, outgoing API calls, DB statements, MCP calls, SSH commands, file I/O, with parameters, status or row count, and elapsed time;
- each state change and decision, with the values that decided it (`auth failed: exp=<ts> now=<ts> reason=expired_30s_ago`, not only "auth failed");
- each error with its context (inputs, state, ids, stack; in Rust `{:?}` or `error!(?err, …)`), also when it is handled;
- each retry, fallback and timeout: what failed, attempts left;
- the configuration read at start: source and resolved values;
- each background job: trigger, parameters, start, end, outcome;
- the successful path too, otherwise "no log" can mean "worked" or "never ran".

Use the project's structured logger (`tracing`, `structlog` or JSON `logging`, `pino`, `slog`) with ids (request, user, session, transaction), not `println!` or `console.log`. Mask secrets: at most the first or last 4 characters, or a hash.

**DB row or log line?** Something you may need days after a report, and every rare or valuable operation (deploy, payment, sync), goes into a table: an `audit_log` row (`who, when, action, resource_id, before, after, request_id`) for user actions that change state, a snapshot row (`entity_id, from_state, to_state, trigger, payload, ts`) for state machines, a request table for a service with little traffic. High-volume, short-lived detail stays a log line. When in doubt, a row.

**Level:** production of a young project runs at `DEBUG`; go down to `INFO` after about six months without recurring bugs.

**Project setup:** request ids on every web service, an `audit_log` table where there are users or state changes, output that can be searched (file and journald), and a line in the project's `CLAUDE.md` saying where the logs are.

Removing a log line needs a reason: evidence that it hides something, not that it looks noisy.
