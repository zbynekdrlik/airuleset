### Project playbook

Each project keeps its local knowledge in the repo:

| Where | What |
|---|---|
| `.claude/rules/<area>.md` with `paths:` | Facts about one area; loads when a matching file is read |
| `.claude/skills/<name>` | A procedure someone starts by name |
| Project `CLAUDE.md` | What every task needs: how to build, test and deploy, and a short router. Under 200 lines |
| Memory (not in git) | Preferences and transient notes |

Write down only what the code, tests and git history cannot show and what the next session would otherwise get wrong. Most tickets add nothing. Correct or replace the existing line instead of adding a second one, and delete what your change made untrue.

Claude receives only the first part of a long rule file (40,000 characters on a 200K context, 150,000 on 1M), so new text at the end of a big file is lost. `python3 ~/devel/airuleset/airuleset.py rules-split` moves the full text to `.claude/rules-reference/` and leaves an index.

Passwords, tokens and keys never go into these files, because they are committed: write `$VAR` or the name of the secret.
