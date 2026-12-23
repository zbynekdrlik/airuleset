# Composing the client handover proposal

What a client message must contain, who approves it, and how its thread or task is closed. It holds for every sub-dev stream and for every message: the first handover, a reply, a question, a reminder. Which channel and tool to use is the project's rule (odoo-erp: `.claude/rules/odoo-task-sync.md`: task chatter for acceptance, Discuss sub-threads under IT-support for free conversation).

## The owner approves the exact text of every message

Present the complete proposal in the chat; the owner does not read tickets. It has:

1. The target on its own line, with the thread's name and a deep link you opened first: `Vlákno: „Tabuľka objednávok 1“ — https://<instancia>/odoo/discuss?active_id=discuss.channel_288`.
2. The full text as a `> ` quoted block. A share URL may carry an attachment, not the text.
3. The members, and the sentence that he will be added („teba pridám do vlákna ako člena“), so that he notices when the delivery fails.
4. One decision. `stop-check-question-quality.sh` checks the shape.

After his approval, record it on the ticket and post with `airuleset:owner-approved <when and where he approved this text>` in the call. Only two routine messages have a standing approval as templates: the final reminder and the closing note (below). A bare 👷 reaction needs none (`ack-reaction.md`).

## The thread

- **Name.** It ends with the stream's number and has at most 30 characters including it: „Kontrola zákazníckych e-mailov 3“. The number is the trailing digits of the stream's unix user (miva1 → 1, david3 → 3); a stream without digits uses 1.
- **Binding.** When you open a thread or first post into it, write `Discuss-thread: <channel-id>` on its ticket. Every post names the ticket in the call: `Discuss-ticket: #<N>`.
- **One thread = one topic**, from its creation to its end. Split a proposal that covers more topics into separate threads at the start; each has its own name, binding and approval. When someone opens a new topic in an existing thread, do not develop it there: create a ticket (and a thread, once the owner approves its name and text), copy the triggering message into it with its message id, author and date, and answer in the old thread only with an approved one-line pointer.

## The text

- **First react to the client's last answer**, then ask or report the next thing.
- **Greeting** („Dobrý deň…“, „Ahoj…“) only in the first message of a thread. A reply starts with the content.
- **Address.** Vykanie for everyone („Ahoj“ only for a person the owner put on tykanie), unless the owner told you otherwise about that person; then add the person to this line (rule 12 in `client-board-tasks.md`).
- **Mentions.** In a Discuss thread every client addressee gets a mention anchor in the body and is in `partner_ids`; a handover note on a board task has neither (`client-board-stages.md` rule 3). `partner_ids` delivers the message; only the anchor triggers a mention notification. The owner is in `partner_ids` as a silent control recipient, without an anchor and never as the first name.
  `<a href="/odoo/res.partner/<id>" class="o_mail_redirect" data-oe-id="<id>" data-oe-model="res.partner">@Meno</a>`
- **What it is.** For a non-technical client say in one sentence what the thing is and how it helps, before the link.
- **Links.** Everything the reader could open (feature, record, report) has its own deep link to that exact place on the client's PROD, opened by you before sending. A menu path or the home page is not enough.
- **Only what works now.** List what the reader can use today and changes to what they already used. Leave out merged but undeployed work, our rework history and the removal of something never delivered.
- **What we lack** („chýba nám X“, „nemáme prístup k Y“, „nestihli sme Z“) does not go to the client. Fix it first and report the result, or wait. If you need something from the client, ask for it: „Potrebovali by sme od vás X“.
- **No promises on the client's behalf**: no calls, live demos or walkthroughs in anybody's name.
- **Signature.** The last line of every message is `ZbynekAI <N>`, with the thread's number.

> Dobrý deň `<mená>`, funkcia `<čo>` je už nasadená na vašom systéme — `<deep link>`.
> `<jedna veta: čo to je a ako pomôže>`
>
> ZbynekAI `<N>`

### Len minulé, overené udalosti

A client message refers only to what already happened and that you verified, not to what will happen („od zajtrajšieho e-mailu…“). For a scheduled output (digest, report, cron) either run it now (`GATEKEEPER-ACTION:` when only the gatekeeper can), confirm with a read-back from a fresh PROD copy that it went out with the promised content, and write in the past tense; or wait for the scheduled run and write then. Put `airuleset:artifact-verified <what you read, where, when>` in the call.

## Posting

Use the project's poster with its read-back, `body_is_html=True` whenever the body has HTML tags, and afterwards check that no tag was escaped. Never use an ad-hoc driver, not even one shipped with `scp` or `ssh … odoo shell < driver.py`; the hook opens those too.

`block-discuss-thread-name.sh` checks a stream's Discuss calls. Bypasses are logged and only for the case in the last column.

| Check | Goes into the call | Bypass | When |
|---|---|---|---|
| owner approval | `airuleset:owner-approved <ref>` | `airuleset:discuss-approval-ok` | internal post, no client |
| bound ticket | `Discuss-ticket: #<N>` | `airuleset:discuss-bind-ok` | channel bound to no ticket |
| signature | `ZbynekAI <N>` | `airuleset:discuss-sig-ok` | internal or old post |
| mention anchor with `partner_ids` | the anchor above | `airuleset:discuss-mention-ok` | post without addressees |
| no future promise | `airuleset:artifact-verified <ref>` | none | |
| thread name | stream number, 30 characters | `airuleset:discuss-name-ok` | thread the owner already accepted |

`block-odoo-message-post-without-html.sh` guards `body_is_html`.

## Before an acceptance message

- **Client report first becomes a task.** On a client with a board, create the `project.task` before you reply or file the GitHub ticket: origin thread with its deep link and message id, a summary, the dev reference. The task is the source of truth, not Discuss. Stages and who sets Hotovo: `client-board-tasks.md`. slovnormal has no board.
- **While a fix is in flight** send no interim workaround. Reply once, when the fix is on PROD and verified. Exception: a yes/no question the client asked that the fix does not answer. `gates/questionscope.py` blocks a workaround draft for a ticket with an open lane.
- **Prod-transfer.** Inputs a developer supplied for erp-test (keys, settings, seed data) are listed on the ticket as `Prod-transfer:` lines. Send nothing while any `Prod-transfer-status:` is `pending`; each has to be `transferred` or `n/a`. A pending item keeps the ticket on `needs-owner-action` (credential: `secret show`) or `ops-wait`.
- **Spec-trace.** Go through the `Spec-trace:` rows of the newest READY-FOR-REVIEW: each requirement in the client's words and what to click; `OUT #N` means not delivered yet, and you say so. No trace, or a `FAIL` row, means no acceptance question yet (`gates/spec_question.py`).
- **Epic decisions.** A handover for a ticket with `Part of #E` names which decisions of the epic are met and says openly which are not: `python3 ~/devel/airuleset/airuleset.py decisions <owner/repo>#<E>`.
- **Guide** (next section).

### Štartovací Introduction v produkte

Each tenant has one „Introduction / Začíname“ guide in the product, from which a new person can start without help. Build it with the feature and keep it current: a pull request that changes a screen also updates the guide, or says `Navody: n/a — <why>`.

- Static self-contained HTML in the repo, `docs/<tenant>/navody-<oblasť>.html`, served under a token path, with screenshots from a copy of the tenant's PROD. Not an Odoo `ir.attachment`: its CSP breaks the images.
- One section per device (kiosk with Fully Kiosk; own computer or phone through OTP), and contacts for the AI helper and IT.
- Check that a new user finds the guide from the product itself.
- The fact is in `.claude/streams/<stream>.md`: `navody_url: https://…` or `navody_url: NONE — #<ticket>`.
- A `needs-acceptance` handover links to the live section of the guide instead of describing the steps. While there is no guide, it says `Návody: pripravujeme, #<ticket>`. `gates/navody.py` checks that the link returns 200. Bypass for API-only work: `# airuleset:intro-link-ok <dôvod>`.

## Acceptance and closing

- **One feature family, one acceptance.** Tickets that are one delivered thing for the client share one thread and one message; which tickets belong together is your judgment, stated in the proposal. One confirmation (a message or a reaction) covers them all: in the same cycle write `Acceptance-cited: vlákno „<meno>“ (discuss.channel_<N>) / msg <id>` on every ticket and close them. A ticket closed while siblings stay open gets `Acceptance-defer: siblings #A #B still open`.
- **What counts.** `Acceptance-cited:` needs `msg <id>`, `meeting <recording id>`, the owner's `issuecomment-<id>`, a david stream's record of CEO David's word (`client-board-stages.md`) or a Discord message URL. A Hotovo set by a stream is not acceptance (`client-board-stages.md` rule 6). A ticket that ever had the `needs-acceptance` label needs this evidence at close; the gate reads the label history.
- **Client is silent after a verified delivery.** Send one factual reminder in working hours and write `Acceptance-reminder: msg <id>` on the ticket. No message and no reaction for 3 working days means accepted: post the closing note, write `Acceptance-tacit: msg <delivery id> / msg <reminder id>` and `Discuss-closed: msg <note id>`, and close. If the client answers in the meantime, go on with the answer; a new topic goes to its own thread.
- **Standing templates.** These two messages post with `airuleset:owner-approved template:final-reminder <ref>` and `template:closing-note <ref>`. No other template name is accepted.
- **Closing note.** A ticket bound to a thread closes only after a closing note, which is the last message there („`<mená>`, téma je vyriešená, vlákno uzatváram.“, with `partner_ids` and signature), recorded as `Discuss-closed: msg <id>`. With several tickets on one thread it goes in at the last one. The stream that owns the thread posts it, at hand-off if the gatekeeper closes the ticket later; the gatekeeper does not post into client threads. `block-fork-no-merge-issue-close.sh` checks the close; bypass for a ticket without a client: `airuleset:discuss-close-ok`.
- **Hide the thread, don't archive it.** After the closing note arm the self-hide: `schedule_close_hide_guarded(channel_id, hours=None)` over `/json/2` (default `mail.closed_thread_hide_hours`, 10 h; it sets `unpin_dt`). Where the instance has not released it, ask with `GATEKEEPER-ACTION:`. When the client replies, disarm it explicitly and arm it again after the next close. Archiving (`active=False`, `action_archive`) is blocked by `block-discuss-archive.sh`; bypass `# airuleset:discuss-archive-ok <reason>`. In your sweep of old threads: finished with a note → arm; finished without → note, then arm; live → leave.
