### Migrating a legacy newlevel project to its own account (#1184)

A legacy project lives in the shared `newlevel` account (weak shared password, NOPASSWD sudo, every fleet key in its home). The owner froze these projects on 2026-09-29: every project gets its own unix account, with sudo declared explicitly (no network reach rule, #1232). All legacy projects are tracked on airuleset #1187, and airuleset migrates them from that ticket with this recipe; a project session never files its own ticket for it. Ask the owner before each move, one project at a time, also when the project lies idle. The new account is on dev1: dev2 is not our machine, so nothing gets an account there and what lies on it is offered to the owner for a move to dev1. `airuleset.py accounts status` lists what is still legacy. The recipe:

1. Declare the account in `cli_account_bootstrap.SERVICE_ACCOUNTS` in airuleset: host (dev1); sudo (default NO); secrets (default none); webterm humans; repo, project_dir and tmux_session.
2. Root runs `airuleset.py account-bootstrap --render <acct>` on the host. It creates the user and applies the declared sudo and a su/polkit lockout (so the account can never become `newlevel` through su/pkexec). Then it clones the repo and starts the tmux session.
3. Push `dev` first, then move the work to the new account:
   - add its `<acct>@<box>` `REMOTE_HOSTS` entry;
   - flip the registry row's `account`;
   - lower `cli_accounts.LEGACY_CEILING` by one.
4. Carry the Claude conversation over (#1190). After no claude runs in the old checkout any more, run `airuleset.py accounts transfer-session <acct> --from-dir <old checkout>` on the host. The dry run lists what moves. Then run it with `--render | sudo bash`. Resume with the printed `claude --resume <uuid>` in the account's tab. Before the owner starts it, prove the transcript loads as the account: `claude --resume <uuid> --fork-session -p "Reply with exactly: LOADED" < /dev/null`, then delete the probe's new jsonl. Without `< /dev/null` a heredoc-fed `bash -l` hands its stdin to `claude -p`: no output, stray forks (#1488).
5. Carry what lives outside the checkout (#1488): the project's tokens in newlevel's `~/.claude/settings.json` `env` (into the account's store and its own settings `env`), its files in `~/uploads`, its `~/.claude/work-products/<project>*`. Prove each token with one API call as the account.
6. A project with units, a runner or a new name (#1187, the move of `camera-box` to `mediabox`: 18 minutes, plus the release with the new name beside it). In this order: the window closes at rest, units and runner off, state folders copied, the runner signs off, the repository is renamed, checkout, units, runner, conversation, peer links, `accounts verify`.
   - The runner signs off (`config.sh remove`) before the repository is renamed, its service uninstalled first; afterwards GitHub answers 404 and only `remove --local` with a new registration helps. Its `.path` and `.env` are written by hand: `~/.local/bin`, `/opt/rust/cargo/bin`, `RUSTUP_HOME=/opt/rust/rustup`.
   - User units do not know `~/.local/bin`, where a project account has its `gh`: `~/.config/environment.d/10-airuleset-path.conf` with `PATH`, then `systemctl --user daemon-reexec`. A watchdog without it reports `UNKNOWN`, not an error, so compare one run of each unit with its last run in the old place.
   - Links in the checkout that name the old home: `.mcp.json`, `.claude/rules/*`. Branches and stashes that were never pushed go over as `refs/archive/*`.
   - A conversation over 200 MB is shrunk (`session-shrink`) before the copy: afterwards it is refused, because the folder it records is another one.
   - The owner's `modelSettings` go along. The two first-start questions of Claude in a new account (trust of the folder, work without asking) are the owner's: tell them before the move that they have to answer them.
   - Projects that send peer messages by themselves need the new name the same day. The old checkout stays until the project says that nothing is missing.

Never add a new project, a new credential or new access to `newlevel`.
