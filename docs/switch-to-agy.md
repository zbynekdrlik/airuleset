# Switch a project between Claude Code and `agy`

For an account named in `AGY_ACCOUNTS` (`cli_agy.py`); today that is `dfb`.

**The step:** end the program in the project's window with `/exit` and start the other one in the same folder: `agy`, or `claude`. Nothing else is set up. `agy --continue` goes on with its last conversation in that folder; `claude` does so by itself.

Both programs then have the same:

- rules: the modules of airuleset, refreshed by every push, and the project's `AGENTS.md` (`CLAUDE.md` holds the one line `@AGENTS.md`);
- skills, from `~/.claude/skills`;
- guards, and most checks at the end of an answer (`NOT_FOR_AGY` in `cli_agy.py` names the ones left out, each with its reason);
- messages from other projects.

What does not come along:

- **The conversation.** Commit, and write on the ticket what the other program has to know.
- **An armed `/goal`.** After the return to Claude Code the owner types `/autopilot` again.

Never run both on one checkout at the same time.

## What `agy` 1.6.2 does (measured on dfb, 28.12.2026)

- It cuts one rule file or `AGENTS.md` at 24,000 bytes. A longer `AGENTS.md` loses its end; only `<truncated … bytes>` shows it.
- It looks for its login in another place when it was started over ssh, and then asks for a new one. Test it in the project's window or with `systemd-run --user --pipe --wait`.
- Its Stop event carries no last message; `agy/hook_adapter.py` reads it from the transcript.
- `agy usage` shows how much of the weekly quota is left.

## Another account

Add it to `AGY_ACCOUNTS`, push, and let the owner sign in once: `agy` in the project's window.
