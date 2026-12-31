# airuleset — Project Instructions

## Overview

airuleset manages Claude Code rules, skills, hooks and settings for every project and account. Rules are plain Markdown modules that the global `~/.claude/CLAUDE.md` imports with `@path`; there is no build step.

## Services

- **File-Drop** (`filedrop/`, `:8788`) — `airuleset.py share` / `upload`: files to and from the owner as links.
- **Statusline** (`statusbar.py`) — the footer; its words are defined in `statusline-vocabulary.md`.
- **api-watchdog** (`watchdog/`) — a systemd user timer on every box, every 60 s. The docstring of `run_once()` in `watchdog/__init__.py` lists what each job does. `python3 airuleset.py watchdog --once [--dry-run --verbose]`.
- **Pages and questions** (`notify/`, `question_footer.py`): two pages ring on the owner's phone (`notify.PAGE_OF`), a question goes into the footer `U`; nothing else is sent.
- **Transcript retention** — old transcripts are compressed, never deleted. The install step only reports (30 days); the disk guard (watchdog job 40) compresses those older than 7 days when a disk is over 80 % full.

Details of each area are in `.claude/rules/internals-<area>.md`, which load when you read a file of that area. `.claude/rules/airuleset-internals.md` is the router, `.claude/rules-reference/internals-archive.md` the archive (grep it).

## Structure

- `modules/` — always-on rules; `profiles/` lists which ones load
- `rules/` — rules with `paths:`, loaded with matching files
- `skills/` — procedures, and companion texts that `hooks/situational-triggers.conf` injects on an action
- `hooks/` + `settings/hooks.json` — checks that must hold every time; a guard of Bash commands is one line in `hooks/pre-bash.sh`
- `mods/` — Claude Code mods, linked into `~/.claude/skills/` by install
- `agents/`, `airuleset.py` and `cli_*.py` (stdlib only)

## Commands

```bash
python3 airuleset.py validate          # every file exists and resolves
python3 airuleset.py diff | status     # preview / current state
python3 airuleset.py context-baseline  # always-on bytes; --check is the push gate
python3 -m pytest -q tests/test_x.py   # the tests for what you changed
python3 airuleset.py push              # full suite, GitHub, install here, deploy to all machines (~1 h)
```

## Deployment Policy

Deploy every change with `python3 airuleset.py push`, never with a bare `git push`: only `push` reaches the other machines. It hashes the tracked files, so don't edit the checkout while it runs; work in a worktree.

## Writing rules

These texts are read by Claude in every project, so each one has a cost and outdated ones mislead newer models.

- Say what is wanted and why, once, in a normal sentence. No capitals for emphasis, no incident history or ticket numbers, no lists of forbidden phrases.
- Leave out what Claude already does, what the code shows, and Claude Code's own documentation.
- Before adding a line, look for one to replace. The always-on size may only go down (`context-baseline --check`).
- On every new model generation go through the rules again with the `prompt-audit` of the `claude-api` skill and take out what the model no longer needs.

## Rule intake gate — where a new rule goes

1. A script can check it → a hook or a test, and at most one sentence in a module.
2. It matters only in some situations → `rules/` with `paths:`, or a row in `hooks/situational-triggers.conf`.
3. A procedure someone starts by name → a skill.
4. A module covers the topic → change that module.
5. Only a rule that every project needs in most sessions becomes a new module.

## Used, or removed

What airuleset ships has a use, or it goes. `python3 cli_usage.py` on the controller counts the use on all accounts; once a month the watchdog puts what nobody used in 90 days on the ticket "What airuleset ships and nobody used". Find out why it is unused, then remove, merge or mend it. A ticket titled `sota-upgrade: <repository>, …` is the report of a run of that command: change `skills/sota-upgrade/SKILL.md` by it, then close it.

## Changing hooks, the watchdog and other supervision

It runs unattended on every account, so: design comment first, a failing test before the fix, two independent reviews, and a check on a live box, because a green suite has missed real failures. Read structured state (transcript, hook events), not the rendered terminal. Fix the cause instead of adding an exception.

## Before closing a ticket

Tell a project's session only when it has to act or its behaviour changes: `peer_send` (the CLI `cli_peer_channel.py tell` has no links on the controller), one message with the ask and the link. A ticket comment wakes nobody.

## Skill Ownership

Skills that belong to other projects are not managed here: `win-mcp.md` (`winremote-setup`), `test-contact-form.md` (`website-bakerion.ai`).
