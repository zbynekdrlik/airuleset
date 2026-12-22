---
name: playbook-cleanup
description: Shrink a project's CLAUDE.md, rules and skills to what a session needs, when they grew long or no longer match the code.
user-invocable: true
---

# Playbook cleanup

Goal: a session gets what every task needs from `CLAUDE.md` (under 200 lines), what one area needs from a rule file it can read whole (under 40,000 characters), and finds everything else with one grep. Nothing is lost.

1. Work on a clean, up-to-date `dev`. If a PR from `dev` is already open, keep the cleanup in one commit without source changes and say so in the PR.
2. Run `python3 ~/devel/airuleset/airuleset.py rules-split` in the repo (add `--apply` to write). It splits oversized rule files mechanically.
3. Go through `CLAUDE.md` and keep: what the project is, how to build, test and deploy, the limits that must not be broken with their reason, and the router (area → rule file, a few words each). Take out: descriptions of the code and folders, history and ticket numbers, emphasis, anything the global rules already say, anything a linter or CI checks. Move area detail to its rule file.
4. Check the facts you keep against the code: paths, commands and flags exist, and two files do not say opposite things. The code wins.
5. Procedures found in memory move to the repo first; delete the memory note only after that. Secrets do not move: write `$VAR` or the name of the secret, and grep the changed files for credential values before you commit.
6. Text you take out but are not sure about goes to `.claude/rules-reference/`.

Report the sizes before and after and anything you could not verify.
