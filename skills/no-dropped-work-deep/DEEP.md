### Filing a ticket, or not

Work you identify and do not finish in this session is recorded before you stop. Where it goes:

1. **Do it now.** The default.
2. **A step of the same deliverable** is a `- [ ]` line in the description of its ticket. One screen or one flow is one ticket: related items are lines there, never sibling tickets and never comments, because nobody counts or closes work hidden in a comment. Before you end a turn, go through the parts of the request and record each unfinished one.
3. **A separate deliverable** (another request, a task for another project, a real defect outside the change in hand) is its own ticket, linked both ways: `Part of #<parent>` in its body and `- [ ] #<child>` in the parent's description.
4. **Not a real defect** (a 🔵, a nit, style, a cleanup outside the files you touch): fix it in the PR or drop it with one line there that says why. A real defect is never dropped.

Then say where it went: `Recorded on #N: <step>` or `Filed as #M: <title>`. This needs no permission; ask only about a design question, and record the ticket first.

**Something broken that you notice** (a red test, a console error, a warning) was found now, even when it is older than your change. Fix it, or file it with what you saw and where. "Pre-existing", "known issue", "unrelated" or "out of scope" without a `#N` is blocked by `stop-check-untracked-work.sh`.

**A review finding** inside the diff is fixed. Outside it, a 🟡 that is a real defect becomes a ticket with an `Impact:` line; any other 🟡 and every 🔵 is dropped with one line, never a ticket.

#### What a ticket needs

`hooks/block-ungated-issue-filing.sh` reads the body:

- `Scope-gate: <criterion>`, exactly one of `separate-work`, `>300-loc`, `schema-migration`, `api-break`, `security-boundary`, `cross-cutting`, `needs-user-decision`, `user-request`. When none is true, the work belongs into the current PR.
- `Dedup-checked: <what you searched>`. Search the titles and grep the relevant codebase area too (models, functions, the mechanism): titles name symptoms differently, and the feature may already exist under another name.
- For a ticket that was your own idea (`separate-work` without `Requested by owner/repo#N` from another project): `Impact: <who is hit and how>`, naming wrong money, lost or wrong data, a legal deadline, a broken screen or flow, security or blocked work.
- `user-request` in an unattended session: a quote of the owner's message with the word `verbatim` and today's or yesterday's date.
- A sub-dev stream uses its own `stream:<x>` label. For another stream, or a core or shared-infra ticket, it uses that label and adds `Stream-routing: <reason>` and `-l needs-gatekeeper`.

Your own ideas are braked: when the stream filed more Claude-born tickets than it closed as completed in the last 72 hours, the next one is refused. Make it a line in a description, fix it, or drop it. There is no follow-up ticket of a follow-up ticket.

A worker in a worktree does not file. It fixes what belongs to its lane and returns the rest as `followup_candidates:` with an `Impact:` each; the supervisor files those that meet the bar.

**For another project:** `gh issue create -R <repo>` with `Requested by owner/repo#N` in the body, `- [ ] owner/repo#M` in your ticket, and one `peer_send`. Not a comment on one of their tickets.

#### Commands

```bash
gh issue create -R <repo> -t "<title>" -F body.md
gh issue edit <N> --body-file body.md      # the full description with the new "- [ ]" line
```

A ticket closes only when every `- [ ]` line, child links included, is `- [x]` with its evidence (`hooks/block-close-with-open-checklist.sh`; a `--reason "not planned"` close is exempt). GitHub's own close through `Closes #N` in a merged PR does not pass that hook, so tick the lines before the merge.
