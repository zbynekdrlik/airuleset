# Client Board Tasks — project.task Formatting Doctrine (CORE)

How a stream writes to a client's Odoo project board. The rules hold on every board; the profile row says what differs. Related rules load with their own action: `client-board-stages.md` (3, 5, 6, 14), `client-board-questions.md` (4, 8, 10), `client-board-attachments.md` (15).

## Per-board profiles

| Board / instance | Stage vocabulary (in order) | Assignee | Addressee / @mention | Moves a task to "Done" |
|---|---|---|---|---|
| **slovnormal** (davidN) | **NO board**: no Odoo projects or tasks | — | — | never touch or cite a `project.task`; GitHub is the only tracking; overrides any memory |
| **miva** (mivaN) | Nové → Požadujú sa zmeny → V riešení → Čaká → Hotové → Zrušené | NONE — `user_ids` empty | a question: ONLY ONE person (rule 4) | the OWNER only, after client confirmation |

## Rules for every board

### 1. Task name — CLIENT language

Write `project.task.name` in the client's language (today Slovak on every board), without English or internal jargon. The client's employees work from the name.

### 2. Description — 2–4 sentences for the employee

`project.task.description` says in 2–4 plain sentences what was done, then `Je nasadené. (GitHub #N)`; the poster also accepts the older `(#N)`. Leave out what the employee cannot act on: thread names, channel ids, environment names, version numbers, PR or commit refs, root causes.

### 7. NO GitHub / technical jargon in a client-facing body

Chatter notes and Discuss messages are plain business Slovak: no links to github.com, no issue numbers, no PR, commit, branch, CI, merge or hand-off talk. `gates/clientbody.py` blocks the unambiguous cases (`github.com`, `issue #N`, `commit`, `worktree`, `hand-off`, `RFR`); the rest is yours to keep out. Two forms are allowed because the sync tooling reads them: the internal marker note `GitHub ticket: #N` and the description trailer `(GitHub #N)`. Logged bypass: `# airuleset:client-body-ok REASON`.

### 9. ATOMIC tasks — one task = one topic

When the client opens a new topic inside a task, create a new task for it at once (with its own `GitHub ticket: #N` note), post one line in the source task („téma X pokračuje v úlohe Y“), and continue that topic only in the new task. Otherwise no task ever closes.

### 11. Stream account name — `ZbynekAI <N>`

The stream's Odoo display name (`res.users`) and its message signature are the same: `ZbynekAI <N>`, where N is the stream number; a stream owned by marek uses `MarekAI <N>`. Renaming an account is its own odoo-erp task.

### 12. Owner corrections change THIS rule, not a memory

When the owner corrects how you write to a board, propose the edit of this file with `python3 ~/devel/airuleset/airuleset.py gk-request --repo zbynekdrlik/airuleset`, so that every stream gets it. A guard refuses a client-board memory in one stream.

### 13. Posting mechanics — the repo's poster only

Post through the repo's task-sync poster (`body_is_html=True`, recipient guard, read-back) from the stream's own Odoo account: not from a browser, not from the admin or another stream's account, not with an ad-hoc script.

A posted chatter message is not edited or deleted. The one exception is a cleanup the owner orders: only the stream's own messages (`mail.message.write`), recorded on the GitHub ticket.

### 16. Meeting / decision outcome → every affected Odoo task

After a client meeting or decision, write what was agreed into each affected board task (no task yet → create one, rule 9). The client and the owner share the tasks and do not read GitHub, so an agreement recorded only on GitHub is not recorded. Write plain Slovak with bold keywords, no ticket numbers and no code (rule 7), as an internal note (`mail.mt_note`, no e-mail to followers) through the repo's poster (rule 13), after the owner approved the text. Compose it from the transcript, not from `NOTES.md`, which redacts customer names.
