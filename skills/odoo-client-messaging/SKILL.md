---
name: odoo-client-messaging
description: "Channel-agnostic Odoo client messaging: state machine (U/W, tacit/stale, acceptance markers) + compose doctrine (owner approval, signature, batching) in companion handover-compose.md."
user-invocable: false
---

# Odoo Client Messaging — Channel-Agnostic Guidance

airuleset defines what a stream writes to a client, when, and which markers it records. The project defines the channel and the tool. In odoo-erp that is `.claude/rules/odoo-task-sync.md`: client acceptance runs in the task chatter through the repo's poster, and Discuss is for free conversation. Elsewhere it is the project's own `.claude/rules/`.

## Order of work on a client message

1. Read the text and every attachment: `read-with-attachments.md`. An emoji reaction on our message is an answer too: `read-reactions.md`.
2. React 👷 (`ack_reaction_emoji`) before you file a ticket or start the work, so the client sees it was picked up: `ack-reaction.md`.
3. While the fix is in flight, send no interim workaround. Reply once, when the fix is on PROD.
4. Compose the reply and get the owner's approval of its exact text: `handover-compose.md`.
5. Writing to a client's board (`project.task`): `client-board-tasks.md`.

## Acceptance markers on the GitHub ticket

The close gate (`discuss_close_guard.py`) reads these lines:

- Binding: `Acceptance-thread: <ref>`, `Discuss-thread: <channel-id>`, or a `discuss.channel_<N>` deep URL.
- Disposition: `Acceptance-cited: msg <id> [task <id>|thread <id>]`, `Acceptance-defer: siblings #A #B still open`. The older `Discuss-closed:` and `Discuss-defer:` also count.
