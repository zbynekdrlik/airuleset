# Acknowledging a client message — worker reaction

When a stream reads a new client message it will act on, it adds the ack reaction to that message first: before it files a ticket, starts the work or composes a reply. The client sees „evidujeme, pracujeme na tom“. The reaction stays there after the work is delivered.

The reaction carries no text, so it needs no owner approval: this is a standing permission for every stream, and you do not ask about it. A text reply is not a substitute; that one needs approval (`handover-compose.md`).

## Which emoji

The fleet default is 👷. It comes from one key, `ack_reaction_emoji(owner, tenant)` in `ack_reaction.py`, with overrides per owner and per tenant; the older 👀 is available as an override. If the owner asked for another emoji in his channels, use his and ask airuleset to add the override.

## How

The call recipe is `~/devel/airuleset/skills/odoo-client-messaging/add-reaction.md`. The methods are on `mail.message` in `company_base`, work for `base.group_user` accounts and are idempotent:

- `message_reaction_guarded(message_id, content, action)` with `action` = `add` or `remove`; use this one;
- `message_reaction_add_guarded(message_id, content)`, the add-only sibling.

An error that names the method as unknown, or a 404 "method does not exist", means this instance has not released it yet. Then do not claim a reaction: write `Ack-reaction: pending — <method> not on <instance>` on the ticket, treat it as `ack-pending`, and try again after the next `company_base` release.

## Evidence

A turn that processes a new client message carries one line, checked by `stop-check-prose-violations.sh`:

- `Ack-reaction: msg <message_id> 👷`
- `Ack-reaction: pending — <reason>`
