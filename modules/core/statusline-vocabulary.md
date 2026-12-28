### Statusline Vocabulary — "issues N" is the footer

When the owner says "I N", "U N", "W N", "gk N" or "v pätičke", they mean the airuleset segment at the bottom of Claude Code. Read its cache, `~/.claude/tickets-status/<cwd-key>.json` (refresh: `python3 ~/devel/airuleset/airuleset.py tickets-status --refresh --cwd <dir>`); don't count tickets a different way.

| Segment | Meaning | Labels that put a ticket there |
|---|---|---|
| `I` | Work this box can do now, including hand-offs it must act on | everything open and not below; `prio:bounce` returns here |
| `P` / `M` / `C` | PR in CI / merged, no open line, not live / live, close it | none, read from GitHub |
| `U` | The owner must answer, approve or do something | `needs-answer`, `needs-decision`, `needs-owner-action`, `needs-acceptance` not yet sent |
| `W` | Sent, waiting for a third party or a named event | `ops-wait` (also a sent `needs-acceptance`) |
| `gk` | The gatekeeper has it (sub-dev boxes) | `ready-for-review`, `needs-gatekeeper`, `gk-processing` |
| `skip` | Excluded by the owner's word on the ticket | `autopilot-skip` |

- **Anything waiting for the owner is `U`, not `W`**, including a physical step or an event they run. An owner question also wins over a hand-off label.
- **`W` needs a line `Waiting-on: <3rd party> — <event> — <check>`**; without it, when it is over 3 days old, or after 7 days without an `Ops-wait-target: <event> by <date>` ahead, the ticket counts as `I`. Every 3 days ask whether it must wait at all: work it, or write `Must-wait: <what is left> — <why nobody can do it sooner>`. Push each `W` daily; before its date, look. An armed `/goal` holds until I, U and W are 0. For a deploy the event is the version live on PROD.
- `N rot` = fixes that are live but whose open lines nobody touched for 2 days. `disk NN%`, `quota NN%`, `shrink NM` and `reminders off N` describe the box.
- If your own `gh` count differs, the cache is stale (TTL 120 s) or the scope is per stream.
