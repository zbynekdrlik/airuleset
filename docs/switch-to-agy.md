# Switch a project between Claude Code and `agy`

For an account named in `AGY_ACCOUNTS` (`cli_agy.py`): `dfb`, `songplayer` and `david5` (a stream box).

**The step:** the owner says in the project's window "prepni na agy" or "prepni na claude". The program there runs `airuleset.py switch agy|claude` (skill `switch-program`), ends after its answer, and the other one opens in the same window and goes on. The hand-over is `~/.local/state/airuleset/handover-<pane>.md`: the end of the conversation, what is not committed, and whether the loop of `/autopilot` runs. New words of the owner, Escape or `airuleset.py switch stop` before the end of the answer take the switch back. When it cannot go through, tmux says why at the bottom of the window.

**By hand it works too:** `/exit`, then `agy` or `claude`. Typed without anything, each goes on with whatever was done last in this folder: with its own last conversation, or, when the other program worked there later, with a hand-over from it (`cli_switch.py by-hand`). The loop of `/autopilot` goes along as with the switch, except one that the owner stopped with Escape in `agy`. While the other program still runs in this folder, nothing is handed over and a line at the bottom of the window says so; a second `agy` begins a new conversation. A `claude` that the watchdog opens again gets no hand-over. Neither asks for a permission.

Both programs have the same:

- rules: the modules of airuleset, refreshed by every push, the project's `AGENTS.md` (`CLAUDE.md` holds the one line `@AGENTS.md`; a project without `AGENTS.md` has its `CLAUDE.md` among airuleset's rules, as a copy from the last push and without following its imports), and the rules for one area of the project (`.claude/rules/` with `paths:`), which come with the first file they are for;
- skills, from `~/.claude/skills` and the project's `.claude/skills`, also `/autopilot`: in `agy` the loop lives in our Stop hook (`agy/loop.py`) and goes on until `stream-wait --left` says `I=0 U=0 W=0` and every workflow of the newest commit on the default branch is green. On a stream box it takes tickets from `slice-quals` and has no end of its own. `/autopilot stop` ends it. After five turns without any tool call, twenty with the same answer, or five waits that end at once, it rests (`loop rests` in the footer) until the owner writes;
- going on by itself: a failed model call is tried again in the Stop hook, and watchdog job 62 (`watchdog/agy_window.py`) wakes a loop that stands still or waited for its quota, and opens the window again after a restart of the computer or a crash. While its line brings no work it waits longer each time, and after eight of them the loop rests;
- guards and checks at the end of an answer (`NOT_FOR_AGY` in `cli_agy.py` names the ones left out, each with its reason), the hooks that the project's own `.claude/settings*.json` name (without `if`, `async` and the decision `ask`; two minutes at most), and keys in the output of a tool are hidden;
- messages from other projects, where the account has links, and the browser (`playwright`) of `~/.claude.json`;
- questions and finished work on Discord, where Claude Code sends them there; an answered question leaves the footer's `U`, whichever of the two programs asked it;
- the footer.

What does not come along:

- **An answer written on Discord.** It lands on the ticket after a quarter of an hour, not in the window.
- **The project's MCP servers** (`.mcp.json`), so no `fleet` either.
- **Work in the background,** subagents too. It ends with the program that started it.
- **A session in a git worktree.** Both programs start where the window's shell stands, so the switch refuses until the session has left the worktree.
- **`/goal`.** One of the owner's own (not `/autopilot`) goes into the hand-over as a task. A loop that began in `agy` the owner starts again in Claude Code with `/autopilot`; one that ran in Claude Code before comes back with its conversation, also when the owner ended it in `agy` meanwhile (`/goal clear`).

Never run both on one checkout at the same time.

## What `agy` 1.6.5 does (measured on dfb, 29.12.2026)

- The free plan has one weekly limit. One window with a few answers of the largest model (Helium XHigh) took roughly a tenth of it. Each step sends the whole conversation: with 380,000 tokens (Helium High) the loop of songplayer used three quarters of a week in six minutes on 30.12.2026. So a loop needs a paid plan.
- With `SSH_CONNECTION` or `SSH_CLIENT` set it says "not signed in", and every window of ours has them. The function `agy` in `agy/start.sh`, which `~/.bashrc` and the switch load, takes them away and adds what a start by hand needs (it reads its file again at every start, so an open shell gets a later version too); a program that starts it does the same or uses `systemd-run --user --pipe --wait`.
- Closed by its owner (`/exit`, Ctrl-C or Ctrl-D twice, SIGTERM, SIGHUP) it returns 0. After a crash it returns 2 without a word of the shell, its input box stays on the screen below the prompt, and the terminal stays in raw mode. So the function notes the crash for the watchdog and puts the terminal right. A shell that was open before the function came knows nothing of it until the switch or `. ~/.bashrc` has loaded it once, and after Ctrl-Z and `fg` the function has ended: there `agy` does not come back after a crash.
- A Stop hook may let it go on ten times in a row; the eleventh answer it drops without a word (`executionNum` counts them, new words or a finished background command start again at 0).
- A failed model call it tries again for about two minutes, then Stop comes with `terminationReason: ERROR`, and a hook that answers `continue` lets it go on.
- `--conversation <id>` with a prompt goes on in that conversation; SessionStart does not come then. An unknown id, or `--continue` in a folder without a conversation, opens a new one. `--continue` stays in the folder it is started in.
- It asks once in every new folder whether to trust it.
- The model gets the output of a tool only as our filter leaves it, also when the conversation is opened again. `agy` itself keeps the output as it was, keys too, in `~/.gemini/antigravity-cli/` (`conversations/`, `brain/`), which other accounts cannot read.
- It cuts one rule file or `AGENTS.md` at 24,000 bytes. A longer `AGENTS.md` loses its end; only `<truncated … bytes>` shows it.
- Its Stop event carries no last message; `agy/hook_adapter.py` reads it from the transcript.
- A finished background command wakes it with the invocation number 0 and the owner's old words, so `new_prompt` compares the time of the words.

## Another account

Install `agy` (`curl -fsSL https://antigravity.google/cli/install.sh`, read it first), add the account with its project's folder to `AGY_ACCOUNTS`, push, and let the person sign in once in the project's window: `agy login --no-browser` prints a link and waits for the code from the browser. When the owner wants the Google account of another project, its file `~/.gemini/antigravity-cli/antigravity-oauth-token-unified` is copied instead (mode 0600); the weekly limit is then common. The first start shows three screens that the owner answers: the colours, Google's terms and the trust in the folder. The handed-over work waits behind them.

**Where the data go.** Google's terms (https://antigravity.google/terms) say that prompts, code and output of a personal account may be read by people and used to improve its products, and ask not to send confidential data. A managed Google Workspace account has this off; with a personal one the person turns "Enable Telemetry" off in `/config` after the sign-in. It is saved with the Google account, so airuleset cannot set it. A project with data of clients uses the company's Workspace account.
