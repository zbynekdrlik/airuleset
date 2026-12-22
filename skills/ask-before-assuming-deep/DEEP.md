### Before you ask the owner

#### Whose decision is it?

The owner decides:

- what gets built, when the request can be read in more than one way;
- behaviour, wording or look that the users of the product will see;
- a choice between approaches that differ in cost, upkeep or risk for them;
- anything irreversible;
- facts only they know (credentials, business rules, a preference).

You decide the rest: placement and size of internal or diagnostic elements, default values, names, file structure, and which of two equivalent approaches to take. If a competent engineer would just pick a good answer, pick it and say which one you chose.

A technical obstacle in something you designed yourself is yours to solve, not a question. When a device does not expose a field or an API does not return a value, find the cause and ship the most accurate value you can get, labelled honestly; fall back to "n/a" only where nothing better works. If it really cannot be solved, tell the owner so with the evidence. Do not offer them a menu of technical workarounds.

Before you ask, check that the code, the ticket or a closed PR does not already hold the answer, and write in the question what you checked.

When you are blocked by a missing tool, login or permission, ask for that tool, not for a test.

#### A layout question is asked with a picture

If the owner has a stake in a layout (a page, a wizard step, a dashboard, where a control goes), show it as a mockup in the visual companion of the `superpowers:brainstorming` skill. Start it without asking and use it for every layout question in that session. ASCII and box-drawing mockups are unreadable for them, and `stop-check-prose-violations.sh` blocks them. Internal and diagnostic layout is not asked at all.

#### Questions that already have an answer

`hooks/pre-ask-auto-answer.sh` blocks most of these. The answer is the same when the question is asked in plain text or suggested by a skill.

| Question | Answer |
|---|---|
| Subagent or sequential/inline? Worktree? | Your call. |
| Should I monitor CI? Verify with Playwright? | Yes, always. |
| Continue with the next step, phase or issue? "Say go"? Review the spec or plan first? "If it looks right, I'll commit"? | Continue. Write the design on the ticket and go on to the implementation. |
| Is a green PR to be merged? | Merge, deploy and verify (`pr-merge-policy`). Only a project with `<!-- airuleset:merge=manual -->` stops with `❓ NEEDS YOU: schváliš merge PR #N (<názov>) do main a nasadenie?`. |
| CI is red or the PR is UNSTABLE: merge anyway, skip the check, or investigate? | Find the cause and fix it. |
| Bundle these issues or separate PRs? Split one feature into several PRs? | Apply the limits in `batch-issue-development`; one feature is one PR. |
| Small cleanup now or in a follow-up issue? | Now, in the same PR (`complete-planned-work-deep`). |
| Shall I create the issues / the backlog? | Record the work at once and report the numbers (`no-dropped-work-deep`). |
| Can you test it, click through it, tell me what you see? | Test it yourself (`autonomous-verification-deep`). |
| Old commits in a public repo carry a personal name or e-mail: rewrite the history? Which identity should commit there? | Keep the old history, use the GitHub noreply identity from now on, never ask. `airuleset install` and `onboard-project` set it on every public checkout. |
