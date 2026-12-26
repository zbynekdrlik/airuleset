---
name: verify-issue-still-valid
description: Verify a GitHub issue is still real before implementing. Reproduce LIVE, close/rescope with evidence if already overcome.
user-invocable: false
---

### Is the ticket still true?

The code and the running system decide, not the text of the ticket.

1. **Current state.** Find the symbols, files and behaviour the ticket names in today's code. Did a later commit or PR change them (`git log --since=<created>`, `gh pr list --state merged --search "<term>"`)?
2. **Reproduce it now** with the running app, MCP tools, curl, SSH or a quick test.
   - A bug: the failing regression test is the best proof. If it passes without a fix, the bug is gone.
   - A feature: it is still missing, and the described approach still fits today's structure.
   - Data on PROD: a stream box works on a snapshot that ages while the client renames and edits records. Before any statement about current PROD data refresh the copy (odoo-erp: `REFRESH-DEV-BOX-FROM-PROD: <stream>`) and state source and time ("fresh copy from 14:20"). A quick recreate of the old snapshot is enough only for testing code.
3. **Already solved, obsolete or wrong:** don't implement it as written. Close or rescope it with the evidence (what you ran, what you saw, the commit that fixed it).
4. **Has it been closed before?** Search the closed tickets for the same root problem (`gh issue list --state closed --search "<key terms>"`). One predecessor: mention it in the design comment. Two or more: the way it is being fixed does not work, so another patch of the same kind is not allowed. The design comment lists the chain, says why each fix did not hold, and either fixes the root (often an explicit event instead of a heuristic) or links the ticket to the one that will.
5. Then implement.

**Before you ask the owner something about a ticket**, check the same way that the code or a closed ticket does not already answer it, and say in the question what you checked.

#### The verdict

`/autopilot` gives every ticket one of four words before it is worked, and says what follows from each: STILL_VALID, PARTIAL (say what is still missing), OVERCOME, UNCLEAR (neither the code nor the system settles it). OVERCOME closes a ticket somebody may still need, so it takes a concrete proof: a merged PR that solved it, or a reproduction you ran. What you only infer is a question for the owner.

A ticket with `Spec: #N §x`: read that spec section first. If the section or its `Settled questions` covers the ask, the ticket is overcome. If the ticket contradicts it, the owner decides and `airuleset.py spec-change` records it.

#### Repos with several streams (`stream:*` labels)

A ticket can be valid against `main` and still collide with work that is not merged. Check also:

- **Other streams' work in flight:** `git fetch`, `git branch -r`, `gh pr list --state open --json number,headRefName,files`. If another stream is working on the same files or area, link the tickets and wait instead of starting blind. In a shared addon look for two open PRs that raise the manifest to the same version or use the same `migrations/<version>/` directory.
- **The governing epic and open `needs-design` or `needs-decision` tickets:** a settled direction is followed and cited in the design comment; a contradiction is for the owner to decide.

A conflict in either holds the ticket even when it is otherwise STILL_VALID.
