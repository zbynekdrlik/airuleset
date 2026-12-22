# Client Board Task Attachments — recipe

### 15. Prílohy v popise úlohy = a primary source

Clients put the specification into a screenshot or a spreadsheet inside the task, and a text-only read misses it. For every new or changed board task, and always before you file a ticket from it or park it, read all attachments from the three places below.

- Save each to `~/.claude/work-products/<projekt>-podklady-<D.M.YYYY>/t<task>-<att>.<ext>` (not `/tmp`: they are source material worth keeping) and open it with the Read tool before you interpret the task.
- Cite every attachment id and the values you read in the ticket, e.g. `att 37652: rozmery 1575/1924`. Every attachment id of an open board task appears in its ticket.
- Use `needs-answer` only for what the attachments do not contain. Even then implement with an openly declared empty default and continue; do not wait.
- Every question that carries an Odoo task URL has the line `Prílohy: att <ids> prečítané (<hodnoty>)` or `Prílohy: žiadne` (Check 9 in `stop-check-question-quality.sh`).

## Where a task keeps attachments

**1. `ir.attachment` rows on the task.** Unless the domain names `id` or `res_field`, Odoo silently adds `('res_field', '=', False)` and hides the field-bound rows, which is where inline description images are. Ask twice:

```python
base = [["res_model", "=", "project.task"], ["res_id", "=", task_id]]
unbound = models.execute_kw(db, uid, api_key, "ir.attachment", "search_read",
    [base + [["res_field", "=", False]]], {"fields": ["id", "name", "mimetype"]})
bound = models.execute_kw(db, uid, api_key, "ir.attachment", "search_read",
    [base + [["res_field", "!=", False]]], {"fields": ["id", "name", "mimetype", "res_field"]})
```

**2. Links in the description HTML.** A screenshot is `/web/image/<id>`, a spreadsheet `/web/content/<id>?download=true`. In the three-part form `/web/image/<model>/<id>/<field>` the id is a record, not an attachment; skip it here.

```python
import re
task = models.execute_kw(db, uid, api_key, "project.task", "read",
    [[task_id]], {"fields": ["description"]})[0]
ids = [int(m) for m in re.findall(r"/web/(?:image|content)/(\d+)", task["description"] or "")]
```

**3. The task's messages.** Read `attachment_ids` of each:

```python
msgs = models.execute_kw(db, uid, api_key, "mail.message", "search_read",
    [[["model", "=", "project.task"], ["res_id", "=", task_id]]],
    {"fields": ["body", "author_id", "attachment_ids", "date"]})
```

**Download** (`ir.attachment.read` with `datas` returns base64):

```python
import base64, pathlib
d = pathlib.Path.home() / ".claude" / "work-products" / f"{projekt}-podklady-{datum}"
d.mkdir(parents=True, exist_ok=True)
(d / f"t{task_id}-{att['id']}.{ext}").write_bytes(base64.b64decode(att["datas"]))
```
