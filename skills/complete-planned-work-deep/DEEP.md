### Same PR or later?

#### Follow-up gate

A task you discover on the way gets its own ticket only when at least one of these is true:

- it changes more than 300 LoC;
- it needs a DB schema change or migration;
- it breaks a public API;
- it changes a security boundary;
- it is a cross-cutting refactor (a rename over more than 5 files, a major dependency or framework upgrade);
- it depends on a decision the owner must make;
- it is a separate deliverable: another request, a task for another project, a real defect outside the change in hand.

Otherwise it goes into the current PR. That always includes a cleanup under 100 LoC in a file the PR already touches (a type, a constant, a rename, a duplicated condition) and the missing test for code you changed. A ticket for twenty lines costs a whole PR, CI and review cycle. The filing hook checks the criterion (`no-dropped-work-deep`).

#### CRITICAL — deferral phrases MUST cite the ticket number

When a message or report says that something is deferred, comes later, remains or is not fixed by this PR, the same paragraph names the `#N` with its title where it is recorded. `stop-check-prose-violations.sh` blocks a completion report without it. For example: "The root cause of X is an open item on #287 (Resolve ytbb push failure). This PR adds the diagnostics that show it."

#### Self-audit before the completion report

1. Read the original request again: is all of it delivered?
2. Go through the plan step by step: where is the evidence (commit, test, file)? A step that turned out to be unnecessary is explained in the report.
3. CI: every job green, deploy included. PR: clean. The deployed result checked.
4. Do what is missing now, then report. The report has no "remaining" or "TODO" section.
