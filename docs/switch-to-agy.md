# Switch a project between Claude Code and `agy`

For an account named in `AGY_ACCOUNTS` (`cli_agy.py`): `dfb` and `songplayer`.

**The step:** the owner says in the project's window "prepni na agy" or "prepni na claude". The program there runs `airuleset.py switch agy|claude` (skill `switch-program`), ends after its answer, and the other one opens in the same window and goes on. The hand-over is `~/.local/state/airuleset/handover.md`: the end of the conversation, what is not committed, and whether the loop of `/autopilot` runs. By hand it works too: `/exit`, then `agy` or `claude`; then nothing is handed over.

Both programs have the same:

- rules: the modules of airuleset, refreshed by every push, the project's `AGENTS.md` (`CLAUDE.md` holds the one line `@AGENTS.md`), and the rules for one area of the project (`.claude/rules/` with `paths:`), which come with the first file they are for;
- skills, from `~/.claude/skills`, also `/autopilot`: in `agy` the loop lives in our Stop hook (`agy/loop.py`) and goes on until `stream-wait --left` says `I=0 U=0 W=0` and the default branch is green. `/autopilot stop` ends it. After five turns without any tool call it rests (`loop rests` in the footer) until the owner writes;
- guards and checks at the end of an answer (`NOT_FOR_AGY` in `cli_agy.py` names the ones left out, each with its reason), and keys in the output of a tool are hidden;
- messages from other projects;
- the footer.

What does not come along:

- **Work in the background.** It ends with the program that started it.
- **A `/goal` of its own** (not `/autopilot`) goes into the hand-over as a task. When the owner ends the loop in `agy`, the `/goal` of the older Claude Code conversation is still armed after the return: `/goal clear`.
- **Going on by itself** after an error, a crash, a restart or an empty quota: `agy` waits for the owner.

Never run both on one checkout at the same time.

## What `agy` 1.6.5 does (measured on dfb, 29.12.2026)

- The free plan has one weekly limit. One window with a few answers of the largest model (Helium XHigh) took roughly a tenth of it, so a loop needs a paid plan.
- With `SSH_CONNECTION` or `SSH_CLIENT` set it says "not signed in", and every window of ours has them. The function `agy` in `~/.bashrc` and the switch take them away; a program that starts it does the same or uses `systemd-run --user --pipe --wait`.
- It asks once in every new folder whether to trust it.
- It cuts one rule file or `AGENTS.md` at 24,000 bytes. A longer `AGENTS.md` loses its end; only `<truncated … bytes>` shows it.
- Its Stop event carries no last message; `agy/hook_adapter.py` reads it from the transcript.
- A finished background command wakes it with the invocation number 0 and the owner's old words, so `new_prompt` compares the time of the words.

## Another account

Install `agy` (`curl -fsSL https://antigravity.google/cli/install.sh`, read it first), add the account to `AGY_ACCOUNTS`, push, and let the owner sign in once: `agy` in the project's window.
