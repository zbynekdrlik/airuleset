---
name: playbook-review
description: Record what a ticket taught about a project when the code cannot show it, or correct a note that turned out wrong.
user-invocable: false
---

# Playbook review

Most tickets add nothing here, and that is the normal result. These files are read by every later session, so each line has to earn its place.

**Write it down only when all three hold:**

1. The next session would get it wrong or lose real time without it.
2. The code, tests, git history and CI do not already show it.
3. It will come up again. One session's stumble is not a rule.

**Where it goes**

- About one area: `.claude/rules/<area>.md` with `paths:` for the files it is about. A new area also gets one line in the `## Playbook router` of the project's `CLAUDE.md`: `- <area> → .claude/rules/<area>.md`.
- Needed for every task (how to build, test, deploy): the project's `CLAUDE.md`, kept under 200 lines.
- A procedure someone starts by name: `.claude/skills/<name>/SKILL.md`.
- A personal preference: memory. Not a procedure, because memory stays on one box.

**How to write it**

- One or two plain sentences: the fact, and why it matters. No ticket numbers, dates or story of how it was found.
- Correct or replace the line that is already there. Delete what your change made untrue.
- If a linter, a test or a hook can check it, add that instead.
- Passwords, tokens and keys never go in, because these files are committed. Write `$VAR` or the name of the secret.

**Size.** Claude receives only the first 40,000 characters of a rule file on a 200K context (150,000 on 1M), so text at the end of a long file is lost. When a file is over the limit, run `python3 ~/devel/airuleset/airuleset.py rules-split --apply` in the project: the full text moves to `.claude/rules-reference/` and the rule keeps an index.

The change is committed with the ticket's work.
