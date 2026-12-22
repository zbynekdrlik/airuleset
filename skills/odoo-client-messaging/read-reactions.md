# Reading a client's REACTION as an answer (mail.message.reaction)

An emoji reaction on our question message is a full answer: a 👍 on an acceptance question is the acceptance and clears `ops-wait`. So "did the client reply?" always checks the reactions on our message as well as new messages, before you report „bez odpovede“ or send a reminder.

## Recipe: the guarded method

A handover account (`base.group_user`) gets 403 on the raw `mail.message.reaction` model by design, because opening it would show every reaction to every internal user. Call the method in `company_base` instead:

```python
rx = models.execute_kw(db, uid, api_key, "mail.message", "message_reactions_guarded", [message_id])
```

It returns a list of dicts: `content` is the emoji, and the reactor is in `partner_id` or `guest_id`. A Discuss guest has `partner_id=False` and `guest_id` set, and counts as the client too.

A list, even an empty one, means the method is live on this instance. A Fault that names `message_reactions_guarded` as unknown, or a 404 "method does not exist" over JSON-2, means this instance has not released it yet: use the fallback and check again after its next release.

## Fallback: a fresh copy of PROD

Request `REFRESH-DEV-BOX-FROM-PROD: <stream>` and read the table. The copy is a few minutes old, which is good enough for this question.

```sql
SELECT content, partner_id, guest_id FROM mail_message_reaction WHERE message_id = <id>;
```
