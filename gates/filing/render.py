"""gates.filing.render -- what the gate for new tickets answers (#1020 Part 2, #1588).

`WORKER_MSG` goes to a subagent. `render_block` names each refused ticket with its reason and adds, once
per kind of reason, what to do about it. It used to print all rules for every reason: 4,600 characters,
2,900 times in 90 days.
"""

SUMMARY_HEADER = "\U0001f6ab BLOCKED \u2014 per-item reason:"

WORKER_MSG = 'BLOCKED: you are a worktree WORKER (subagent) — you may NOT `gh issue create`\n(nor a `gh api …/issues` POST, nor a `gh api graphql … createIssue`) a new\nGitHub issue. A worker FIXES what it finds in-lane, in THIS branch — a small\nadjacent problem, a flaky test, a review finding all land here.\n\nA genuinely separate deliverable you found (a different request, a task for\nanother project, a defect outside this change) goes in your RETURN block as a\n`followup_candidates:` line (title + why it is separate + its\n`Impact: <who is hit and how>` + est. LoC). The SUPERVISOR files only a real\ndefect (#1378) and drops the rest with a line, never the worker (#842). A\nreturn containing a `filed:` line is REJECTED at integration and the lane is\nsent back.\n'

_GATE = """The text of a ticket has these lines, exactly so:
  Scope-gate: separate-work   (another deliverable: a different request, a task for another project, a defect outside this change)
  Dedup-checked: <what you searched for in the open and the closed issues>
  Impact: <who is hit and how>   (not for a task from another project, that one has `Requested by owner/repo#N`)
`Scope-gate: user-request` when the owner asked for this ticket. Also accepted: >300-loc, schema-migration, api-break, security-boundary, cross-cutting, needs-user-decision.
A step of the same deliverable is no ticket: it is a `- [ ]` line in the description of the ticket it belongs to. A small fix is made now."""

# how the reason starts -> what to do; a reason that says it itself is not listed
HELP = (
    (("no-scope-gate", "invalid-scope-gate", "none", "unspecified"), _GATE),
    (("body-unresolved",), "Write the text to a file and pass it with `--body-file <absolute path>`, in `gh api` with `-F body=@<absolute path>`."),
    (("no-dedup-line",), "Search the open and the closed issues, then add the line `Dedup-checked: <what you searched for>`."),
    (("near-duplicate:in-this-batch",), "Two tickets of this command look alike: make them one ticket, or file the second one in a call of its own."),
    (("near-duplicate:#",), "Write it on that issue, or name it as `#N` in the text when this one really is another thing."),
    (("chain-depth-cap",), "The ticket this one follows up is itself the follow-up of a review. Fix it in this change, or put it on the first ticket."),
    (("loc-mismatch",), "The text claims `>300-loc` and names 300 lines or fewer: fix it in this change."),
    (("missing-stream-label",), "Add `-l stream:<your own stream>`."),
    (("stream-routing",), "The label names another stream. If that is a slip, correct it; else keep it, add the line `Stream-routing: <why it belongs there>` and `-l needs-gatekeeper`."),
    (("presence-required",), "Quote the owner's message in the text, with the word `verbatim` and its date, today or yesterday, written like 26.12.2026, or use the criterion that fits."),
    (("net-flow-brake",), "Fix it now, or put it as a `- [ ]` line into the DESCRIPTION of the ticket it belongs to, or drop it. The brake is on because the stream filed more Claude-born tickets than it closed in 72 hours."),
)
LAST = "A wrong refusal: append `# airuleset:scope-gate-ok <reason>` to the command (it is logged)."


def render_block(results):
    """The text for stderr. `results`: (verdict, title, reason, parents, target repo, dedup claim) per ticket."""
    refused = [(title, reason or "none") for verdict, title, reason, _p, _r, _d in results if verdict == "BLOCK"]
    help_ = [text for starts, text in HELP if any(reason.startswith(starts) for _t, reason in refused)]
    return "\n".join([SUMMARY_HEADER, *('  - "%s" -> %s' % r for r in refused), "", *help_, LAST]) + "\n"
