### Decisions and findings go on the ticket at once

The conversation is compacted without warning, and what was only said there is lost. In the same turn:

- A decision → `gh issue comment <N>` with `ROZHODNUTÉ: <what and why>`; a change of scope goes into the description.
- A finding (root cause, constraint, measurement, dead end) → a comment on the ticket it belongs to.
- An agreed plan → `- [ ]` lines in the ticket's description before the first line of code, with enough context that a new session could do it. Tick each one with its evidence when it is done.

When a `ROZHODNUTÉ` changes something already shipped, implement it in the same session; a question to the client runs in parallel and does not hold it up. The latest `ROZHODNUTÉ`, not the labels, says what the state of a ticket is.

Text someone will read and that cannot go on a ticket yet (a client draft, a report) is saved in `~/.claude/work-products/` as soon as it exists, because `/tmp` is swept.
