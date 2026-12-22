### Work you notice

- Part of what you are doing: fix it now, or add a `- [ ]` line to the description of its ticket. Steps of one deliverable never become separate tickets.
- A separate deliverable, or a real defect elsewhere: its own ticket, linked both ways (`Part of #P` / `- [ ] #C`). For another project use `gh issue create -R <repo>` with `Requested by owner/repo#N`, and one `peer_send`.
- A ticket that was your idea needs a real defect that hits a user or the business, with a line `Impact: <who is hit and how>`. A nit is fixed in the PR or dropped.

More: `skills/no-dropped-work-deep/DEEP.md`.
