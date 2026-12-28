### Statusline — W: sent, waiting for a third party

`W` holds tickets labelled `ops-wait`: the next move is someone else's (a client, another company, a named release, another ticket). Work to do here is `I`. Every `W` ticket has an expected end.

**The wait line.** Before the label goes on, a comment on the ticket names the wait and when you expect it to end:

```
Waiting-on: <third party> — <the concrete event> — <how it is checked>
Ops-wait-target: <event> by <YYYY-MM-DD>
```

`gates/opswait.py` refuses the label without the first line. The third party is never the owner, us, the gatekeeper or "time". With an `Ops-wait-target: <event> by <YYYY-MM-DD>` still ahead the ticket stays in `W` without a push, but with a daily look: run the check and comment what you saw (`stream-wait` refuses while one is owed); a new step brings its own date. Back into `I` go a date that has passed and, without a date ahead, a `Waiting-on:` line older than 3 days with no newer push that cites a source (a link, a `#N`, a version, a message id). Then take another way: another contact, a workaround, a question to the owner, closing.

**Must it wait at all?** Three days after the label, date or not, the ticket is back in `I` (first in `--list`, marked `[back from W]`), because a date we set ourselves once kept most waits alive that nobody needed. Read the whole ticket and ask: which open line waits for nobody, is the order or the date our own choice, can the same be proven today in another place or another way, can the owner decide it now, is only one look left that fits another open ticket. One ticket at a time, and act before the next. What still has to wait gets a comment line `Must-wait: <what is left> — <who outside us holds it, what you saw today>`, which holds for three days. Waiting for the owner is `U`, an order of our own is no reason, and the same words twice are no new look: such a line does not count.

**What belongs in `W`**

- A question or an acceptance message sent to a client (`needs-acceptance` + `ops-wait`). You post it in the client's channel, set the label, check for an answer at least every hour and remove the label when it came.
- An acceptance without a thread: a fix that the owner allowed to be closed without one and that waits for an external event, or a thread put off to a named event such as the go-live. Set `ops-wait` with the evidence.
- The tail of our own release: merged, waiting for a named release stage.
- An umbrella ticket waiting for another ticket, with a link to it.

**What does not**

- Waiting for the owner → `needs-answer`, `needs-decision` or `needs-owner-action` (`U`), with the question delivered.
- Waiting for the gatekeeper → post `GATEKEEPER-ACTION:` (it sets `needs-gatekeeper`) and remove `ops-wait`; with both labels nobody pushes the ticket.

**Work a `W` ticket every day**

- Read the source again (the thread, the ticket, the version) and either change the state or push. A push is a concrete request: the question, the named blocker, what you need from them. It cites its source (a version, `msg <id>`, `#N`); a bare "still waiting" does not count.
- An emoji reaction on our question or acceptance message is a full answer. Check it before you write "no answer" or remind anyone (`skills/odoo-client-messaging/read-reactions.md`).
- A client who has been silent for 24 working hours (weekends do not count) gets one concrete reminder in the thread.
- **The owner approves the exact text** of every message to a client before it is posted, a reminder and a push included, also in a board task, where no hook checks it. Only the templates `final-reminder` and `closing-note` are approved in advance (`skills/odoo-client-messaging/handover-compose.md`).
- **A release or deploy** is over when the new version is live on PROD: the deploy jobs are green and the version was read from the target, not when the whole run ends. Check release-parked tickets in every working cycle, at least hourly.
- Removing `ops-wait` is always your act, with the evidence in a comment. The watchdog (job 20, prompts that start with `stuck-check:`) only reminds you.

**Delivered and silent: tacit acceptance.** After a delivered and checked change the client gets one reminder. Write `Acceptance-reminder: msg <id>` on its own line in a ticket comment; that starts the window. No message and no reaction for 3 working days: close with `Acceptance-tacit:` and a closing note, which is the last message in the thread (`skills/odoo-client-messaging/handover-compose.md`). No second reminder.

**One family, one message.** Acceptance drafts for one delivered capability ("SMS z Odoo") go to the owner as one proposal: one message, the tickets it closes as statements (`#A (téma) — zavrie sa potvrdením`), one `❓`. After sending, all of them get `ops-wait`; one confirmation closes them all, each with `Acceptance-cited:`. For a large family name the main tickets and the count, and keep the full list in a comment on the anchor ticket.

#### The tags in `--ops-wait`

| Tag | Do |
|---|---|
| `stale!` | no cited push in 24 working hours: read the source, push today |
| `recheck!` | release-parked, not checked in the last hour: check whether it is live |
| `unpark?` | the release train is empty, so the release probably landed: check PROD, remove the label |
| `gk-handoff!` | also carries a hand-off label: remove `ops-wait` |
| `tacit-wait` | inside the 3-day window: wait, no reminder |
| `tacit-close?` | the window is over: confirm that the reminder was sent and nobody reacted, then close |
| `converge!` | the target date passed, or older than 14 days without one: decide now — close, unpark, or a new target with a source |
| `no-target!` | no `Ops-wait-target:` line: add one when the day is known, never an invented date |
| `deploy-target!` | the target is a deploy: check the live version |

The last line starting with `#` sums up the bucket. `OVER-THRESHOLD >8` (`OPS_WAIT_WDRAIN_THRESHOLD`) means: go through all of `W` before you start new `I` work and give every ticket a verdict (close, unpark, or a cited blocker). If it stays above 8, send the owner a `❓` with a proposal how to consolidate. The aim is `I 0`, `U 0`, `W 0`; a `W` ticket holds the loop open until it moves.
