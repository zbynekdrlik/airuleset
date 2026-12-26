# Call recipe for the ack reaction (XML-RPC, JSON-RPC)

When to acknowledge, which emoji, and what to do when an instance has not released the method yet is in `ack-reaction.md`. This is only the call:

```python
# add or remove; 👷 is the default of ack_reaction_emoji()
models.execute_kw(
    db, uid, api_key,
    "mail.message", "message_reaction_guarded",
    [message_id, "👷", "add"],
)

# the add-only sibling
models.execute_kw(
    db, uid, api_key,
    "mail.message", "message_reaction_add_guarded",
    [message_id, "👷"],
)
```

The same methods answer over `/json/2`. A second call with the same message and emoji changes nothing. Reading reactions back: `read-reactions.md`.
