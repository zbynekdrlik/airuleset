---
paths:
  - "cli_webterm*.py"
  - "tests/test_webterm*.py"
---

The full text of this rule is in `.claude/rules-reference/internals-webterm.md`, which is not loaded automatically: before you change this area, grep that file for the topic, or take the line number from the index, and read that section there.

## Index of the full text (line number: section)

- 3: airuleset internals — webterm dashboard + tmux client sizing
- 9: ttyd/gateway bind invariant — loopback or UNIX socket, NEVER 0.0.0.0 (#681)
  - 11: **THE INVARIANT.** Every webterm ttyd (owner replica AND each lane) and the same-origin gateway binds LOOPBACK `127.0.0.1` (password mode)…
  - 23: MITIGATION IN CODE (#681).
  - 36: TEST HARNESS = loopback too, never 0.0.0.0.
  - 45: #661 rework — extending a per-human LANE SET (Marek: montalu2/miva1/montalu4 + dev1/dev2 + gatekeeper + forestshop)
    - 49: #1457 (owner 8.12.2026): Marek's set is DERIVED, never hand-edited.
    - 66: The set lives in `cli_webterm_profiles.<human>_inventory()` — a zero-import leaf.
    - 71: Every ssh entry MUST carry an explicit `identity`
    - 79: Do NOT grow the prereq gate a new key requirement for a LIVE lane
    - 82: Tab order/exclusivity for a lane = `LaneSpec.dashboard_human` → the lane render consumes `WEBTERM_DASHBOARD_TABS[human]`
    - 89: "Marek's tmux sessions on box X" = an entry with `preferred="marek"`
    - 92: Forestshop verdict (verified, not guessed):
  - 98: #867 webterm — adding a WHOLE NEW human lane (dominika), not just extending an existing one
    - 105: **`cli_webterm_<name>.py`** — a THIN module: per-user constants + `_spec()` + wrappers.
    - 110: `cli_webterm_profiles.py`
    - 115: **`cli_webterm.py`** — a `webterm_inventory` branch, a `maybe_setup_webterm` dispatch branch, and a `WEBTERM_DASHBOARD_TABS["<name>"]` list…
    - 118: **`cli_webterm_access.py`** — a `WEBTERM_ACCESS_APPS["<name>"]` entry (hostname + owner-provided `allowed_emails` — deny-by-default, a…
    - 120: **`cli_fleet.py`** — a `REMOTE_HOSTS` `<name>@subdev` entry (marek shape: same VPS + operator `gatekeeper_access` key, so `push` reaches…
    - 123: Non-obvious decisions #867 settled, reusable for the next lane:
    - 125: `identity_key=None` for an ssh-only OBSERVER lane too.
    - 132: Fleet classification of an OBSERVE-only, non-dev human.
    - 141: BUT `AUTHORITY_BY_USER` membership ALSO triggers INSTALL/PUSH-time STREAM provisioning — NOT just the ticket-path — so an observer needs a…
    - 155: `u_tenant` is decided by TENANT, never by "it's a tab" (#703).
    - 160: Tests: a whole new `test_webterm_<name>.py` (mirror `test_webterm_marek.py`) + extend the shared files
    - 168: #661 go-live (supervisor, 2026-08-25):
  - 169: #700 webterm — exact viewport fill: the integer-cell residual is killed at the IFRAME boundary, never inside the xterm document
    - 176: The "dead row" was a MISDIAGNOSIS — do the screenshot row-math before touching geometry.
    - 184: The ONE mouse-safe place for an EXACT fill is a transform on the IFRAME in the PARENT document
    - 203: **Harness gotcha:** extracted dashboard functions reference top-level consts — every shipping cap needs a matching `const` in…
  - 208: #703 webterm — per-tenant U-dot for lanes: scope at READ+SERVE, opt-in per entry, never in client JS
    - 213: Tenant scoping is enforced where data is READ and SERVED, never in the browser.
    - 218: "A lane's own sessions" = an explicit per-entry `u_tenant: True` OPT-IN in the profiles leaf, never "everything the lane can connect to".
    - 227: The owner/lane split is TWO DIFFERENT FLAGS, not one flag with account-conditional scope:
    - 236: A prefix-builder that can RAISE must sit INSIDE the per-item guard.
    - 240: The design-gate hook classifies your LAST comment only, by keyword shape
    - 245: A per-tenant lane feature that reuses the #680 host-key pin (marek's forestshop is pinned) raises the cadence of the `cli_remote` "shared…
  - 256: #694 webterm — the dashboard template lives in `cli_webterm_dash_template.py`, NOT inline
    - 258: Where the HTML/CSS/JS is:
    - 265: Sentinel set == subst keys, exactly.
    - 270: **Ratchet after a split:** the extracted-from file's ceiling is LOWERED and the new module enrolled in the SAME green commit…
    - 275: #798 REOPEN + #886 webterm fit — two gotchas from the 9th fit-area reopening (2026-09-05).
    - 276: #882 scope correction — stream removal is NOT lane removal.
    - 277: #870 F4a webterm controller consolidation — three reusable gotchas from the hermetic code phase.
    - 278: #938 — adding a new entry to `zbynek_inventory()` ALSO needs `WEBTERM_DASHBOARD_TABS["zbynek"]`.
    - 279: #958 — a declarative leaf duplicating fleet values MUST drift-lock EVERY duplicated field (host AND host_keys), not just the host.
    - 280: #870 incident 2 — a declarative desired-set builder mapping users to their OWN category misses CROSS-CATEGORY connections.
    - 281: #869 lane 2 — wiring the key manager into `cmd_install` + the hook: three reusable gotchas.
    - 282: #961 — a forced command `new-session -A -s "$P"` without `-c` creates the session in `$HOME` after reboot.
    - 283: #974 — `_webterm_apply_restarts` only checks file-change, NEVER live-argv; a unit started from a stale worktree path keeps running with the…
    - 284: #984 — serve `/` with `Cache-Control: no-store, max-age=0` + `Pragma: no-cache`.
    - 286: #983 — `cli_cloudflare_dns.py` replaces manual DNS runbook: idempotent upsert via `MANAGED_RECORDS` + `ensure_managed_records` in…
    - 287: #961 follow-on (verified live 2026-09-09) — an append-only key writer that is idempotent ONLY on the blob never picks up an options/comment…
    - 288: #1159 touch key bar (`cli_webterm_keybar.py`, sentinels `@@KEYBAR_CSS@@`/`@@KEYBAR_HTML@@`).
    - 289: #1164 — xterm PAUSES while its frame is hidden and QUEUES resizes until shown (its own IntersectionObserver), so never measure a…
    - 290: #1269 — tab reorder + hide menu (`cli_webterm_tabmenu.py`, sentinels `@@TABMENU_CSS@@`/`@@TABMENU_JS@@` INSIDE the main `<script>`).
    - 291: #1183/#1184 — a lane BORN on the controller + a tab to a PROJECT account.
    - 292: #1189 — never plain-restart a managed cloudflared tunnel; `cli_tunnel_apply` owns the provisioner's restart
    - 294: #1202 — a forced command baked into `authorized_keys` OUTLIVES the code that rendered it; `push` never re-bakes it.
    - 295: #1205 — a tab to a STREAM account needs its own key install.
    - 296: #1426 — retiring a lane = the inverse #867 touch set + the 85a8687f palo shape, and the account is NOT the lane.
    - 297: #1220 — a tab to a PROJECT account is ONE `project_account_entry(...)` wrapper (`fohmixer_entry`, `varos_entry`).
    - 298: #1256 — a deleted tmux socket must REVIVE the running server, never fork a second one.
    - 305: #1287 phone text view — Claude panes have NO tmux history; read the transcript.
    - 306: #1287 round 2 — `capture-pane -e`: tmux carries SGR state ACROSS lines
    - 307: #1341 — a new david-family stream is a DATA change in ~10 hand lists; `grep -rn david4` finds them.
    - 308: #1287 r3 — phone swipe = PC wheel.
    - 309: #1347 — the overlap saves the hostname, never a websocket; ingress goes remote.
    - 310: #1359 — NoNewPrivileges on what never needs sudo; a "safe no-op" setup test is not safe on the box it targets.
    - 311: #1670 — who is a phone, and what a red tab says.

<!-- rules-split 6817c74b 0d4ed69f 9ce6bc9e e9fc08f0 a5d08ab2 e1e78801 4db685e4 5646a458 e100f7c6 a910f2cf fbb82891 d4a7602f 8c086b50 4d63ee35 07110af8 4590ac50 9565006d 240cd066 -->

## Newest sections, in full

## ttyd/gateway bind invariant — loopback or UNIX socket, NEVER 0.0.0.0 (#681)

### #694 webterm — the dashboard template lives in `cli_webterm_dash_template.py`, NOT inline

[… the earlier parts of this section are in the reference file]

- **#1164 — xterm PAUSES while its frame is hidden and QUEUES resizes until shown (its own IntersectionObserver), so never measure a just-unhidden frame (the #886 fontSize kick never fixed it and was removed).** `fitShown(f)` is the one fit entry (dirty flag when not shown); `watchShown(f)` = our IO on `.xterm-screen`, fit one parent rAF later; the `#frames` observer goes through `applyFixedGrid` (re-attach). Wait past the 2000 ms `scheduleFill` pass before a slot-change test, or that pass re-fits and hides a broken observer. Proof harness: real gateway (`--cred`, 127.0.0.1) + throwaway loopback real ttyd, `tests/test_webterm_first_view_fit_1164.py`. `(any-hover: none)` matches in Chromium when ANY pointer can't hover; emulate a touchscreen laptop with a mouse by `--blink-settings=primaryPointerType=2,primaryHoverType=1,availablePointerTypes=6,availableHoverTypes=3`.
- **#1269 — tab reorder + hide menu (`cli_webterm_tabmenu.py`, sentinels `@@TABMENU_CSS@@`/`@@TABMENU_JS@@` INSIDE the main `<script>`).** The layout is stored by the gateway (`POST /tab-layout`: auth + `origin_allowed` + JSON-only, ids `fullmatch`) and INLINED into `/` at serve time (`/*wt-tab-layout*/null` mark), never a load-time GET: a static-server test (keybar 1159) logs the 404 as a console error, and the bar would flash. Drag gotcha: `setPointerCapture` on the DRAGGED tab is dropped the moment `insertBefore` moves it, and a release over a terminal iframe then never reaches the parent (drag stuck, tab follows the cursor) — capture on the never-moving strip and end a mouse drag on `!(e.buttons & 1)`. Touch: a non-passive `touchmove` `preventDefault` after a hold stops the pan without a `pointercancel`. A test fixture's tab alias comes from the ssh USER (8-char cap via `cli_aliases`).
- **#1183/#1184 — a lane BORN on the controller + a tab to a PROJECT account.** Copy the zbynek lane shape, not dominika's: `shared_tunnel=True` with dummy tunnel fields, `LANE_HOST[h]="controller"`, no REMOTE_HOSTS account for the human. DNS is a `MANAGED_RECORDS` CNAME to the controller tunnel, gated by `requires_access_hostname`. A tab to a project account (`fohmixer_entry`) is drift-locked to `cli_account_bootstrap.SERVICE_ACCOUNTS`. Its forced-command keys come from that declaration's bootstrap, and a render with a missing lane pubkey REFUSES. The bootstrap's uid boundary (`cli_account_hardening`: `pam_wheel deny use_uid`, polkit; the tcp/22 nft rule was removed by #1232) must land BEFORE authorized_keys.
- **#1189 — never plain-restart a managed cloudflared tunnel; `cli_tunnel_apply` owns the provisioner's restart** (local drop lanes too since #1191: `cli_drop_tunnel_restart`). A SIGTERMed cloudflared waits up to `--grace-period` (30 s; webterm websockets keep it the full 30 s), so stop-then-start = 30 s of 1033 on EVERY hostname of the shared controller tunnel. Restart only on a changed sha256 stamp (`<config>.applied`: config+unit+creds) or on-disk drift, and then via the `<unit>-overlap.service` replica: wait for its `TUNNEL_PIDFILE` (written only after the first registered connection), `restart --no-block` main, wait until main's pidfile == its MainPID, stop the overlap. `/ready` needs a fixed metrics port (collides across subdev accounts) — use the pidfile. Vault URLs (`cli_vault_delivery`): an Access lane answers 302 at the EDGE even with the tunnel dead, so there the probe cannot see a dead tunnel until the `<host>/healthz` Access bypass app exists (#1192: that bypass is the rescue; the tailscale fallback line was REMOVED by owner decision — see internals-filedrop.md #1192).

- **#1202 — a forced command baked into `authorized_keys` OUTLIVES the code that rendered it; `push` never re-bakes it.** montalu1's controller-lane line was baked by hand on 2026-09-09 with the `[ -d ]` chain of that day, so after a reboot the reconnecting webterm tab created the session in the bare parent `~/devel/odoo` and `claude -c` resumed a stale transcript. The start dir now comes from ONE source, `cli_session_cwd.session_chain_for` (declared window first, else a `.git`-only chain, else `$HOME`). Since #1256 every `install` re-renders such lines (`cli_forced_command_reconcile`); read `airuleset.py status` (`session cwd:` line) on the box.
- **#1205 — a tab to a STREAM account needs its own key install.** A stream (montalu6) is neither a #1184 project account (no bootstrap render) nor webterm-only (no desired-set rewrite): render `append_controller_lane_pubkey_command` for the one entry. Copy the owner's tab but DROP `u_tenant`. Keep the pubkey slot ABSENT until go-live (an empty value has blob=None and matches malformed lines in `stale_forced_commands`). A drop reader (`_webterm_readers`) counts only once the lane key is minted. (`controller_lane_spec`, the timo/palo factory, left with its last lane, #1426.)
- **#1426 — retiring a lane = the inverse #867 touch set + the 85a8687f palo shape, and the account is NOT the lane.** Remove the module, profile/leaf, LANE_HOST, dashboard tabs, `_HUMAN_TO_MODULE`, Access app, MANAGED_RECORDS, lane pubkey, privilege, project-account `webterm_sessions`, drop readers; one negative lock file (`test_webterm_retired_lanes_1426`). A kept account with no Claude gets `drop.disabled`, else `build_drop_lanes` GENERATES a fresh lane for it. Nothing prunes Access apps, DNS, units, tunnels or a stream's appended key line: those are a live step.
- **#1220 — a tab to a PROJECT account is ONE `project_account_entry(...)` wrapper (`fohmixer_entry`, `varos_entry`).** The full set is: the entry in each human's `<human>_inventory()`, the id in each `WEBTERM_DASHBOARD_TABS[human]`, the human in `SERVICE_ACCOUNTS[acct]["webterm_sessions"]`, and a drift-lock of the host constant. Then re-render the bootstrap as root, which writes the forced-command line. The drop-lane Access readers follow from the inventory by themselves (`_webterm_readers`). Before adding a human, read that lane's `allowed_emails`: marek.newlevel.media admits only Marek's address (`cli_webterm_access`).
- **#1256 — a deleted tmux socket must REVIVE the running server, never fork a second one.** A `/tmp` sweep `rm -rf`s `tmux-<uid>/`; the server keeps running unreachable and any `new-session -A` starts a second server, which means a hidden second Claude. `cli_tmux_revive.TMUX_REVIVE_SH` heads `_ATTACH_BODY` and the ssh attach block:
  - It runs on `[ ! -S ]` only, with no extra tmux round-trip.
  - It finds the listener in `/proc/net/unix`, which keeps the deleted path.
  - It `mkdir -m 700 -p`s the dir; tmux re-binds on SIGUSR1 but never mkdirs.
  - It signals ONE server (the Claude host, else the lowest pid) and keeps no backslash.
  - Baked lines re-render at install (`cli_forced_command_reconcile`, keeps `P=` and the chain). The single-session fallback skips another human's session (`HUMAN_SESSION_NAMES`).
  - Tests delete the socket DIR, not the file. The `AIRULESET_TMUX_SOCK` seam is per-run.
- **#1287 phone text view — Claude panes have NO tmux history; read the transcript.** Claude Code runs `"tui": "fullscreen"` (alternate screen), so `#{history_size}` is 0 and `capture-pane -S -N` returns one screen; scrolling Claude itself would scroll the shared PC pane too. History = the newest `*.jsonl` in `~/.claude/projects/<cwd with every non-alphanumeric char as ->/` of the pane's `#{pane_current_path}`, read from a byte offset and filtered at its source (#1659; no quote or backslash fits into the forced line, `[!-#]` stands for a quote). What was typed while Claude worked stands there only as an attachment `queued_command`, and a paste of four lines or 800 characters inside `<pasted_content>`. Every read rides the tab's OWN forced key: the attach body (`WEBTERM_READ_SH` in `cli_webterm_capture.py`) takes exact `SSH_ORIGINAL_COMMAND` verbs (`wt-capture`, `wt-history <digits>`) after `$T` resolves and before mouse/attach/create; #1256 re-bakes every forced line on install, so no second key is needed (a live probe showed most owner tabs have only the forced key). The gateway child must `exec` ssh (a python parent left ssh holding the pipe past the timeout and its atexit unlinked the shared host-key pin). A `<pre>` child resets `white-space` to `pre` even inside a `pre-wrap` parent — set it on the `<pre>` itself (live clipping, caught only on the real dashboard). Browser tests: `WEBTERM_TEST_PLAYWRIGHT=<node_modules/playwright>`; the controller has chromium in `/opt/ms-playwright` but no node playwright module (`npm install playwright-core` in scratch; the keybar/1164 tests need `HOME` with `node_modules/playwright` + `.cache/ms-playwright` links, set inside a python runner).
- **#1287 round 2 — `capture-pane -e`: tmux carries SGR state ACROSS lines** (no re-emit per line), so parse the whole capture as one stream, then tidy the runs' visible text. Never trim with `/\s+$/`: quadratic in node/older engines, yet fast in current Chromium, so only a source lock catches it. Cap a capture from a whole line (`tail_whole_lines`).
- **#1341 — a new david-family stream is a DATA change in ~10 hand lists; `grep -rn david4` finds them.** `cli_fleet` REMOTE_HOSTS + AUTHORITY_BY_USER (statusline, gk exclusion and watchdog `_REDUCED_STREAM_USERS` derive from it) + WEBTERM_ONLY_USERS; `cli_webterm_only` SUBDEV_ACCOUNTS_FALLBACK (== the `block-subdev-ssh-misuse.sh` table) and `_CONTROLLER_LANE_WEBTERM_ONLY_TARGETS` per dashboard human; `notify.STREAM_NOTIFY_OWNER`; `cli_odoo_board.NO_BOARD_USERS`; a fixed `_GENERATED_DROP_PORTS` port (check `ss -ltn` on the box); and per dashboard both the `*_inventory()` entry and the `WEBTERM_DASHBOARD_TABS` id. Quotas follow `/home/*` by themselves. The OS account comes first (gatekeeper `/new-subdev`); until it exists the REMOTE_HOSTS entry carries `"pending": True`, else `push` ssh-es to a missing user. The webterm leaves never read REMOTE_HOSTS, so `webterm_inventory()` and the lane U collector drop pending/paused accounts via `cli_fleet.unreachable_accounts` (the first #1341 merge: open dashboards' U collectors ssh-ed the missing david5-8 and subdev fail2ban banned the controller). A new ssh consumer of a declarative list filters the same way.
- **#1287 r3 — phone swipe = PC wheel.** Claude (alt screen, SGR any-event) gets `ESC[<64/65;x;yM` via tmux `mouse on`. xterm forwards a SYNTHETIC `WheelEvent` (line mode) like a real one, so dispatch it (`keybarAttachSwipe`), never hand-written bytes. Proof: CDP `Input.dispatchTouchEvent` + an app logging stdin.
- **#1347 — the overlap saves the hostname, never a websocket; ingress goes remote.** A socket is bound to its process, so any restart drops every tab. With `~/.secrets/cloudflare-tunnel-config`, `cli_tunnel_remote_config` PUTs ingress (hot, ~2 s) and the connector runs a static bootstrap. A connector learns "remote" only at registration: conversion = one restart. No SIGHUP reload. Scratch tunnel: create via dev2 `cert.pem`.
- **#1359 — NoNewPrivileges on what never needs sudo; a "safe no-op" setup test is not safe on the box it targets.** The cloudflared tunnel + overlap units, the shared gateway template and the ttyd of every lane whose inventory has NO local tab carry `NoNewPrivileges=yes` (`render_ttyd_unit` derives it from `webterm_inventory(profile)`; a lane with the local `ar` tab may start the account's tmux server under ttyd, and those sessions need sudo). Verify on the RUNNING process (`grep NoNewPrivs /proc/<MainPID>/status`), not the unit file: an unchanged unit is never restarted. That is how the leak showed: test_webterm_david/dominika/marek "safe no-op" setup tests pass the prerequisite gate ON the controller and wrote the real lane inventory, launcher and units mid-run (no daemon-reload), so the later push saw "unchanged". `lane.write_artifacts` now calls `cli_reclaim_guard.refuse_real_paths_under_pytest` first. Find such leaks by running each test file while watching the real artifacts' mtimes (`stat -c %Y … | md5sum` before/after).
- **#1670 — who is a phone, and what a red tab says (owner 2.1.2027).** The pointer queries cannot tell a touch-screen notebook from a phone: the owner's Chrome on Windows matched `not (any-hover: hover)` with no mouse at all. `wtHandheld()` in the key bar's script asks for the device's system (Android, iPhone, iPad as a Macintosh with touch points, a plain Linux with them = a phone asked for the desktop page, or a big Android tablet, which asks for it by itself), `wtTouch()` adds the query; the bar, the swipe, the keyboard fit, the microphone and the phone's page all use it. A phone in a browser test needs a phone's `userAgent`. A tab is red when the footer of a LIVE window in its tmux session has a `U` (`cli_webterm_waits.py`, run on the box over stdin). It reads the numbers of the folder the footer shows: the `cwd` of the conversation's last line, not the folder Claude was started in. Never judge these numbers by age: GitHub is hardly read for a window at rest (every hour while a question waits, `REST_TTL_S`), so the age limit of #686 put out exactly the marks that mattered.
