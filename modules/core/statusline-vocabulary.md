### Statusline Vocabulary — "issues N" is the footer

When the owner says "I N", "U N", "W N", "gk N" or "v pätičke", they mean the airuleset segment at the bottom of Claude Code. Read its cache, `~/.claude/tickets-status/<cwd-key>.json` (refresh: `python3 ~/devel/airuleset/airuleset.py tickets-status --refresh --cwd <dir>`); don't count tickets a different way.

| Segment | Meaning | Labels that put a ticket there |
|---|---|---|
| `I` | Work this box can do now, including hand-offs it must act on | everything open and not below; `prio:bounce` returns here |
| `P` / `M` / `C` | PR in CI / merged but not live / live, close it | none, read from GitHub |
| `U` | The owner must answer, approve or do something | `needs-answer`, `needs-decision`, `needs-owner-action`, `needs-acceptance` not yet sent |
| `W` | Sent, waiting for a third party or a named event | `ops-wait` (also a sent `needs-acceptance`) |
| `gk` | The gatekeeper has it (sub-dev boxes) | `ready-for-review`, `needs-gatekeeper`, `gk-processing` |
| `skip` | Excluded by the owner | `autopilot-skip` |

- **Anything waiting for the owner is `U`, not `W`**, including a physical step or an event they run. An owner question also wins over a hand-off label.
- **`W` needs a line `Waiting-on: <3rd party> — <event> — <check>`** on the ticket; without it, when it is over 3 days old, or after 7 days without an `Ops-wait-target: <event> by <date>` still ahead, the ticket counts as `I`. Push each `W` daily with a concrete request. An armed `/goal` holds until `I`, `U` and `W` are 0. For a deploy the event is the version live on PROD, not the end of the run.
- Acceptance drafts of one feature are one proposal.
- `N rot` = fixes that are live but whose open lines nobody touched for 2 days. `disk NN%`, `quota NN%`, `shrink NM` and `nudges …` describe the box.
- A number that differs from your own `gh` count usually means a stale cache (TTL 120 s) or the per-stream scope. Explain it.

Details load by themselves with these commands: `skills/statusline-vocabulary-deep/`.
