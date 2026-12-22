# Reading a client Discuss message — attachments FIRST (ir.attachment)

An attachment on a client's message is a primary source, equal to the text. Fetch the message with `attachment_ids`, download each file and open it with the Read tool before you interpret the text, answer it, or file a ticket from it. The same holds for any other channel whose messages carry files (a ticket system, a support inbox). For a board task's attachments see `client-board-attachments.md`.

```python
import base64, pathlib

msgs = models.execute_kw(db, uid, api_key, "mail.message", "search_read",
    [[["id", "=", message_id]]],
    {"fields": ["body", "author_id", "attachment_ids", "date"]})
atts = models.execute_kw(db, uid, api_key, "ir.attachment", "read",
    [msgs[0]["attachment_ids"]], {"fields": ["name", "mimetype", "datas"]})
for att in atts:
    path = scratchpad / f"{att['id']}-{pathlib.Path(att['name']).name}"
    path.write_bytes(base64.b64decode(att["datas"]))
```

The Read tool shows images and PDFs directly, no browser needed; convert other formats first.
