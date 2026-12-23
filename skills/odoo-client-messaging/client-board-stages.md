# Client Board Tasks — Stages, Assignee & "Done"

The profile table in `client-board-tasks.md` holds each board's stages. On **miva**, Čaká is the awaiting client verification stage, Požadujú sa zmeny is the client-question stage, the owner alone moves a task to Hotové, and Zrušené is never set by a stream. slovnormal has no board.

### 3. Handover chatter note on the move to "awaiting verification"

Moving a task to the board's verification stage (Verifikácia, Na overenie or Čaká) needs a chatter note with these four sections in this order; `stop-check-prose-violations.sh` checks them:

1. **Čo** — one sentence: what was delivered.
2. **Kde** — the menu path and an `https://` deep link to the exact page, record or action on the client's PROD, opened before you post.
3. **Čo skúsiť** — one sentence: what the employee should try.
4. **stačí 👍** — the literal closing line; the reaction is the confirmation (`read-reactions.md`).

List only what the reader can use now, plus changes to what they already used. Our rework history and the removal of something never delivered stay out. The text is plain prose without mention anchors and without `partner_ids`; the transport still sets `body_is_html=True`.

Post it with `odoo_post.py --handover`, which posts, moves the task and reads it back in one step (and sets an assignee where rule 5 names one). `gates/handover.py` stops a turn that posted a handover or an `Acceptance-thread:` line and left a covered task unmoved.

### 5. Assignee — per profile

On miva a client task has no assignee (`user_ids` empty): every assignee gets a notification e-mail, and the stage already shows the status. Do not add an assignee the profile does not name.

### 6. "Done" stage — per profile

A task reaches Hotovo/Hotové only after the client confirmed (a 👍, a reply, an explicit OK), not on the stream's own judgment. On miva the owner moves it. Record on the GitHub ticket `Acceptance-cited: msg <message_id> task <task_id>`; one confirmation can cover a whole feature family (`handover-compose.md`).

A Hotovo set by a stream account is not acceptance evidence. Evidence is a client message or reaction (`msg <id>`), the client's own stage move (its tracking `msg <id>`), or the owner's move or ruling after a confirmation. The close gate rejects an `Acceptance-cited:` line without `msg <id>`, `meeting <recording id>`, the owner's `issuecomment-<id>` or a Discord message URL. One session confirmation counts as well (owner, 23.12.2026): CEO David's, on a ticket of a david stream. The stream writes a comment with `Question as asked: …`, `Answer verbatim: …` and the date, the ticket cites it (`Acceptance-cited: CEO David issuecomment-<id>`), and gk adds its own `PROD read, <date>: <values>` before the close. It covers acceptance only, never a PROD write, credentials or a deletion.

### 14. Udalosť → fáza

React 👷 and move the stage at once on every client comment; only the text of the reply waits for the owner's approval. The stage names are the miva ones; another board maps them to its own profile row.

| Client event | Stage and action |
|---|---|
| Objection to delivered work | V riešení + ticket (bounce) |
| Question | Požadujú sa zmeny (rule 4) |
| Delivered on PROD | Čaká with the handover note (rule 3) |
