# Cross-stream protocol — gatekeeper and sub-dev streams

Read this when a ticket carries `prio:bounce`, `needs-gatekeeper`, `ready-for-review`, `gk-processing` or `verify-on-copy`, before filing a request to the gatekeeper, and for an epic that has sub-tickets.

On a multi-stream project the sub-dev streams deliver slices and the gatekeeper (gk) reviews, merges and releases them to prod. airuleset owns this protocol. The steps of a review are the project's own (odoo-erp: `.claude/commands/process-subdev.md`); they do not change these rules. Other files cite these rules by number, so keep the numbering.

1. **Work travels as tickets.** Findings, bounces and re-hand-offs are written in full on the ticket, where they survive a compaction and a fresh worker can read them. A tmux message is at most a line or two that names the ticket, never a payload prompt into a working session, because that derails the task it is on. A busy pane gets nothing: its loop re-reads the backlog every turn, so the label alone inserts the work.

2. **`prio:bounce` means one thing:** the gatekeeper returned this ticket to the sub-dev with findings to fix. Together with `stream:<name>` it goes first at the stream's next seed and never preempts a running unit. The sub-dev fixes it and hands it off again. Do not use the label to say "do this first" on any other ticket; it triggers cross-project nudges. An open `prio:bounce` without a hand-off next to it is the sub-dev's work and does not keep the gatekeeper's loop alive.

3. **Labels change hands with the work.** The `airuleset.py handoff` composer, the repo workflow `subdev-handoff-label.yml` and the maintainer set and clear them:
   - The re-ready hand-off comment adds `ready-for-review` and removes `prio:bounce`. A read-only collaborator cannot change labels, so the repo workflow does it; a `prio:bounce` left over after a valid hand-off is a gap in that automation, and the gatekeeper clears it at re-review.
   - A stream does not flip these labels by hand. `block-blind-label-flip.sh` blocks it while a bounce verdict is unanswered (bypass `# airuleset:labeledit-ok <reason>`). `airuleset.py gk-watch --issues <N>` shows the state: `bounce-unanswered`, `needs-disposition` or `rfr-current`.
   - While a `ready-for-review`, `needs-gatekeeper` or `gk-processing` ticket is open, it is the gatekeeper's obligation. `core-quals --count` then rightly stays above 0 and the full-authority loop keeps going until the hand-off is dealt with.

4. **The exchange ends when the ticket is closed**, for a branch-merge stream after its slice was released to main. Until then somebody always holds it:
   - The gatekeeper's review loop holds through the whole bounce cycle: the fix, the new hand-off, the re-review. A run that ends with anything outstanding for its stream must leave its review loop armed.
   - The full `/autopilot` loop holds through its stop-proof (`core-quals`), which counts every hand-off label of rule 3 whatever stream owns the ticket. It may stop while a sub-dev is still fixing a bare bounce.
   - The stream's loop has no end; with an empty slice it waits on `airuleset.py stream-wait`.
   - Who closes: on odoo-erp the delivering stream closes its own ticket with an evidence `--comment`, once the gatekeeper has posted the review verdict and every queue label is gone. In a repo without that arrangement the maintainer closes it. `block-fork-no-merge-issue-close.sh` enforces this.

5. **Backstop.** About every 30 minutes the api-watchdog looks for open `prio:bounce` tickets and nudges an idle session in that repo. The label is the delivery guarantee; a manual ssh or tmux nudge is only a courtesy.

6. **Nudge prefix.** An injected cross-stream nudge starts with exactly `Priorita: prio:bounce`. The watchdog recognises that prefix and auto-submits such a line when it is stuck in an input box, so never reword it and never use it for text a person wrote. After `send-keys`, capture the pane and check that the input box is empty; if the text stuck, leave it, the watchdog submits it.

7. **Asking the gatekeeper for an action — `needs-gatekeeper`.** When a stream needs something only the gatekeeper can do, it files a ticket. It does not go through the user and does not ssh to a foreign box:

   ```bash
   python3 ~/devel/airuleset/airuleset.py gk-request --title "..." [--body-file f]   # or: --issue N --comment "..."
   ```

   The command sets the label, or falls back to a `GATEKEEPER-ACTION:` title or comment when the token cannot label. The watchdog delivers the request to an idle gatekeeper session (`gk-request backstop:`); a busy one sees the label. Do not build your own poller for it. The gatekeeper triages it (rule 9), acknowledges it on the ticket, does the live intervention, comments the result, removes the label or closes, and nudges the stream (rule 6).

   **Which side takes the request:** Odoo, prod data and client-facing work (deploys, prod reads and writes, Odoo config, the client board) go to **gk** with plain `gk-request`. Infra outside Odoo (Cloudflare, DNS, GitHub repo administration, tailscale, box root or sudo, the stream's own tooling) goes to **airuleset** with `gk-request --repo zbynekdrlik/airuleset`, because a stream's app token gets a 403 when it files there directly.

8. **The same label also carries some hand-offs.** A carve-out stream has no shadow box, so its hand-off gate always strips `ready-for-review`; its code hand-offs arrive as `needs-gatekeeper` plus `stream:<user>`. An action-request (rule 7) carries `handed-by:<user>` and never `stream:<user>`. The review queue is therefore `ready-for-review` or `needs-gatekeeper`, limited to `stream:<stream>`; a queue built on `ready-for-review` alone lets carve-out hand-offs rot unseen. Labels carry queue state. The text of a `READY-FOR-REVIEW:` or `GATEKEEPER-ACTION:` comment does not, because a comment search matches far too much.

9. **Self-service comes first.** A question about the state of prod (a group membership, a row count, a config value, the content of a sent mail) is one the stream answers itself, over its read-only channel or on a fresh copy (`autonomous-verification.md`).
   - Filing: `block-gk-request-without-selfservice.sh` blocks an action request without a line `Self-service-checked: <what I tried, and which live prod intervention I need from gk>`. A request that reads like a prod read also needs `refresh <id> at <ISO-UTC>`, newer than the event it is about; an older copy is a reason to refresh, not to escalate.
   - Receipt: the watchdog bounces a request that has no such line. A request whose line names only a read you bounce yourself: remove `needs-gatekeeper`, add `prio:bounce` and `stream:<stream>`, and comment

   > 🔄 Vrátené (prio:bounce) — toto je prod-STATE READ, ktorý si vieš spraviť sám z čerstvej PROD kópie (`REFRESH-DEV-BOX-FROM-PROD: <stream>`) alebo cez vlastný read-only kanál (`has_group`/`search_read`). Gatekeeper robí len ŽIVÉ zásahy do PRODu. Ak naozaj potrebuješ živý zásah, zadaj to znova s riadkom `Self-service-checked:`, ktorý ten zásah pomenuje.

   A genuine live intervention (restarting a stuck queue, installing a runtime dependency, a migration) is worked.

10. **From pickup to verification on a copy.**
    - Pickup: the gatekeeper swaps `ready-for-review` for `gk-processing`, so the stream's `gk` count holds while the hand-off is reviewed, merged and deployed.
    - After the deploy is live and verified, the gatekeeper swaps its labels for `verify-on-copy` and posts one comment with the deployed version and the exact `REFRESH-DEV-BOX-FROM-PROD: <stream>` line. The ticket is then the stream's work again.
    - The stream refreshes its copy so that it contains the deploy, checks the changed feature there and posts `Verified-on-copy: refresh <id> at <ISO-UTC> — <what was checked>`. That comment is the precondition for closing (rule 4) or for `needs-acceptance`. After 24 hours without it the stream's Stop hook blocks.
    - Both labels must exist in the repo; the gatekeeper creates them once with `airuleset.py labels --ensure --repo <owner/name>`. A reduced-authority stream does not run that against a repo it does not own.

11. **An epic is rehearsed as a WHOLE on a fresh prod copy before its first gk hand-off.** Verified one sub-ticket at a time, an epic keeps producing defects after release that one full run on a copy would have shown.
    - **Tickets.** Steps of one deliverable are `- [ ]` lines in its ticket. This rule covers epics that already have sub-tickets. A sub-ticket's body carries `Epic: #N`, and its design quotes the epic acceptance line it serves. A sub-ticket that serves no acceptance line is a scope question to the owner, never an implementation.
    - **Rehearsal.** Before the first hand-off of any sub-ticket, take one fresh copy (`REFRESH-DEV-BOX-FROM-PROD: <stream>`), refreshed after the last commit of every included sub-ticket. Run it exactly as the release will: deploy, then every one-shot in release order; a second run must show 0 changes. Post one `Epic-rehearsal:` comment on the epic with the copy (refresh id and date), the run, a pass/fail row per epic acceptance item clicked through in the client's role, and the included sub-tickets (`#A #B …`).
    - **Together.** Hand the sub-tickets off in one gk iteration that cites the rehearsal; never hand off one sub-ticket alone and find the rest on prod.
    - **Checks.** `airuleset.py handoff` looks for an `Epic-rehearsal:` on the epic that is newer than the ticket's HEAD commit and lists the ticket. It warns by default and refuses with `AIRULESET_EPIC_REHEARSAL_GATE=enforce`. A ticket that is `Part of #E` or `Epic: #E` also needs a comment `Decisions-checked: #E (<n> read)`, newer than the last `ROZHODNUTÉ` in that family, or the hand-off is refused; `airuleset.py decisions <owner/repo>#<E>` prints the decisions to read.
    - **Defects.** File a defect in behaviour that is already released with `Defect-of: #N`. `slice-quals` / `core-quals --post-release` count reopen and rework loops per ticket, epic and stream; that number should fall.
