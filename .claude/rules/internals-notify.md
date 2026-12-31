---
paths:
  - "notify/**"
  - "question_footer.py"
  - "cli_notify.py"
  - "cli_owner_notice.py"
---

### airuleset internals — notify: the pager and the question map

Until 1.26.0 this package also posted questions, finished work and cards to Discord and read the answers there. That is gone (#1646, #1648); older notes in `internals-archive.md` describe it.

- **What rings is a list of names, `notify.PAGE_OF`**, judged by the account that sends (the relay puts the account before the name, so another project's `lost-` is refused). A name a project invents never rings: `page:<any>` once let 420 messages of one project through in a week. Everything else that calls `send()` is logged as `suppressed`, and its marker counts as delivered (`marker_delivered`), so no gate and no job asks again.
- **Before you narrow what rings, list the senders** (a GitHub code search for `notify` and `dedup` in the owner's repos), not only last week's messages: a watcher that was quiet that week lost its page for 20 minutes.
- **Before a message is sent "to" somebody, read back that they can see it.** 1700 messages went to a channel their reader had no access to; the send said `sent` each time.
- **An alarm about our own machines goes through `cli_owner_notice.tell(send_fn, text, slug, cwd)`** into the footer `U` of that project until `clear`. Whoever adds one adds the `clear` at the end of the episode, or the notice stays. It hashes the realpath of the project but stores the caller's spelling as `cwd`, because the footer compares raw strings.
- **`question_footer.py` runs beside the gates that may refuse the same turn.** It waits for their block markers (`stop-check-question-quality`, `stop-check-owner-language`), and only for those two: a wider pattern once let an unrelated gate swallow a real question. Every question that is not recorded leaves a line in `~/.claude/notify-delivery.log`.
- **A lookup that failed is not the answer "no".** `gh issue view` that timed out and a ticket without the label both read as `None`; keep them apart, or the failure takes the wrong branch silently.
- **Whose an account is** (`STREAM_NOTIFY_OWNER`, `stream_redirect`): a new class of accounts gets a line there or the marker of a project account, never the name of its tmux session (a project account's session is named after the account).
- **Tests:** `_prune_dedup` ages markers by their real mtime against `time.time()`, so a faked clock stays near the real one (`int(time.time()) // 600 * 600`), else every fresh marker is pruned and the test fails for the wrong reason.
