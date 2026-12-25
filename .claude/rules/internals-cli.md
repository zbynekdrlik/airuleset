---
paths:
  - "airuleset.py"
  - "cli_box_queue*.py"
  - "cli_autopilot_lock.py"
  - "cli_worktree_*.py"
  - "cli_lane_target_reclaim.py"
  - "cli_reclaim_guard.py"
  - "cli_scratch_*.py"
  - "cli_onboard*.py"
---

The full text of this rule is in `.claude/rules-reference/internals-cli.md`, which is not loaded automatically: before you change this area, grep that file for the topic, or take the line number from the index, and read that section there.

## Index of the full text (line number: section)

- 3: airuleset internals — airuleset.py CLI (install/push/plugins)
  - 7: **[Moved to archive]** #537/#555/#579/#562/#563/#583/#586/#591/#592/#593/#612/#613/#635 — grep…
  - 9: `airuleset.py push` log DIGESTING — two integration-round traps (2026-09-01 várka).
  - 11: #1474 (supersedes #942's label-event count) — `_bounce_round` uses the odoo-erp hand-off gate's definition: 1 + the comments whose FIRST…
  - 13: **#960:** same-box svc acct — deploy-target IP+user; cutover test bans user; per-human `preferred`.
  - 14: #969 — `cmd_handoff` must emit ALL fields the CONSUMER gate requires, detected by probing the target repo for…
  - 15: #967 — a box migration must carry every ROLE registry keyed on the old unix user, not only authority.
  - 16: #972 — install/push z worktree = dangling symlinky.
  - 17: [Moved to archive at the #1115 slice F cap — grep "#973"]
  - 18: [Moved to archive at the #1119 cap — grep "#975 (2026-09-10)"]
  - 19: #985 — extending the #264 ssh auto-attach to a NEW user+box-class pair: parameterize the block via `render_ssh_attach_block(session_target…
  - 20: #982 fix-forward — a provisioner that reads a live `/etc` path needs a `dest` seam or its tests only pass on a fresh box.
  - 21: [Moved to archive at the #1115 slice F cap — grep "#987"]
  - 22: #991 — install must PRUNE removed/dangling managed symlinks, not just link (sibling of #972).
  - 23: #972 reopen (2026-09-14) — `install` is a per-account operation from the MAIN checkout; a worktree install may only ever target an ISOLATED…
  - 24: [Moved to archive at the #1115 slice F cap — grep "#1031"]
  - 25: #1056 — a gh-dependent PreToolUse gate (`gates/labeledit.py`, cloning `gates/selfservice.py`) needs TWO seams: injectable `watch_fn` (unit)…
  - 26: #1101 — the `core-quals`/`slice-quals --list` obligation-column legend header (`_LIST_LEGEND` in `cli_quals_cmd.py`), + four test/hook…
  - 27: #1125 — mirror an external gate PER LABEL:
  - 28: #1037 — a DECLARED managed tmux window must run its launcher inside a login shell that SURVIVES `/exit`, and the create body's quoting is a…
  - 29: #1108 — a DECLARED tmux window's git checkout provisioned at install + a missing-cwd render guard…
  - 30: #1081 — the gk finding-id parser (`_GK_FINDING_ID_RE`/`_parse_gk_findings`) takes ids from finding SHAPES only, never a bare `[A-Z]\d+`…
  - 31: #1015 — the managed launcher OWNS the Claude Code mouse/altscreen env; a stray shell `export CLAUDE_CODE_*` is DRIFT, not configuration.
  - 32: #1116 slice 2 — a bashrc APPLIER LEAF owns its own non-fatal try/except + explicit `encoding="utf-8"`; the `cmd_install` call stays ONE…
  - 34: #1115 slice B — drop-lane go-live runs from the CONTROLLER (`cli_drop_golive.py`), and the order is Access FIRST, DNS SECOND.
  - 35: #1115 slice D — the 12 (in fact 14) PENDING generated access lanes get their `DROP_ACCESS_APPS` spec from ONE helper, and…
  - 36: #1115 slice E — the eligibility-lock TAUTOLOGY trap.
  - 38: #1115 slices E/F — every live Cloudflare write entry refuses a worktree, and the worktree predicate recognises a linked worktree by its…
  - 39: #1115 slice G — two drop-lane registry traps.
  - 41: #1119 — a fleet model-lineup swap (Opus 5.5 main + subagent default): sweep EVERY family check, not only `MODEL_TIERS`.
  - 42: #1248 — banning a model = leave `MODEL_TIERS` AND join `BANNED_MODELS`
  - 43: #1123 — a "local box" decision is the HOSTNAME, never a hard-coded fleet name.
  - 44: #1198 — an onboarding foundation check reads the TARGET through the runner, never the local disk, and a new check goes in a leaf module.
  - 45: #1115 reopen — an Access include list derives from WHO CAN OPEN THE ACCOUNT, not from a per-lane hand list.
  - 46: #1124 — tmux hooks are ARRAY options: a `set-hook -g` on the bare hook name CLEARS the whole array, so two managed writers of one hook…
  - 47: #1131 — to give an owner-box service a public hostname on the controller tunnel, add ONE `CONTROLLER_SERVICE_ROUTES` row in…
  - 48: #1171 box-queue (`cli_box_queue.py` + `cli_box_queue_proc.py`) — three reusable process/lock lessons.
  - 49: #1174 — a declared per-box policy laid over an existing runtime toggle store needs a recorded "last applied" set, and every writer must…
  - 50: #1194 — `cli_worktree_sweep.py` is a FACADE; the reclaimers live in stdlib leaves.
  - 63: #1195 — a reclaimer with real-home defaults refuses them under pytest (`cli_reclaim_guard`), and the refusal is its own leaf.
  - 64: #1195 item 5 — a reclaimer that ages a LIVE session's files must age them by USE, not by mtime.
  - 65: #1196 — an install step that walks `_checkout_roots` must be inert with the REAL runner under pytest.
  - 66: #1210 — the hand-off RFR diff base is the INTEGRATION branch: `origin/develop` first, then the `origin/HEAD` target, then main/master…
  - 67: #1288/#1291 — a gk BOUNCE belongs to a LANE, not to the ticket.
  - 68: #1361 box-queue `dirty_kind` = the reader contract, never `reason`.
  - 69: #1344 `--body-file` stamps `Verified-at-UTC:` (`cli_handoff_stamp`).
  - 70: #1333 audit precision — count by a DENY-list, never a parsed allow-list; read each account as itself.
  - 71: **#1396** `decisions <owner/repo>#N`: `cli_decisions.py` on `gates/decisions.py`, gate in `_handoff_epic_preflight`.
  - 72: #1425 — `onboard-project --host <account>@<box>` (a #1184 project account): the repo is created HERE, the account only pushes.
  - 73: #1469 — a `sys.exit` deep in a push step skips every later step.
  - 74: #1492 — an install never overwrites a value the OWNER sets in Claude Code (owner 16.12.2026).
  - 75: #1504 — swapping the managed main (`model_lineup.py`).

<!-- rules-split c1c47a23 9ce6bc9e e1707eb6 a029434f fcb41e30 8c4c2363 23e9f587 ee5f368e 5756f485 ffec67a1 ed77bf79 89b1e0ba da4c6bf1 e2f6a138 00939caa 75e6ce11 973cd171 056182df d2ad327d -->

## Newest sections, in full

### airuleset internals — airuleset.py CLI (install/push/plugins)

[… the earlier parts of this section are in the reference file]

- **#1131 — to give an owner-box service a public hostname on the controller tunnel, add ONE `CONTROLLER_SERVICE_ROUTES` row in `cli_service_routes.py` (re-exported by `cli_drop_lanes`).** Never add a static ingress line (the claudy line predates this table) and never add a fake drop lane. The render and `cli_drop_golive.reconcile_service_routes` (Access first, then a create-only CNAME, PENDING if the row is incomplete) both read the row. Test the real `_setup_controller_webterm` render by patching `profiles.LANE_HOST={}`, `harvest_local_controller_filedrop_port`, `tun._provision_managed_tunnel` (capture `config_text`) and `cli_drop_golive.reconcile_and_report`.
- **#1171 box-queue (`cli_box_queue.py` + `cli_box_queue_proc.py`) — three reusable process/lock lessons.** (1) "Is a detached job still running?" = an flock its children INHERIT (`pass_fds`), probed non-blocking — never a recorded pid: the CLI can be SIGKILLed while its command runs, and pids recycle. (2) Kill targets = lock OWNERS from `/proc/<pid>/fdinfo/<fd>` `lock:` lines (only the locking open file description and its inherited copies carry one; a process that merely opened the file does not); kill via `os.pidfd_open` + an ownership re-check after the pidfd is open; `killpg` a command's group only while its leader is an unreaped zombie (`os.waitid(..., WNOWAIT)`) so the group id cannot be recycled; then sweep other owners too — GNU `timeout` and setsid daemons leave the group. (3) A setsid test fixture must wait (bounded) until the daemon leads its own session (`ps -o sid=`) before the script exits, else the group sweep races setsid() (2/7 flakes under `-n 8`); every in-session lane records the SAME `claude` pid, so a lease — not the pid — is a lane's liveness.
- **#1174 — a declared per-box policy laid over an existing runtime toggle store needs a recorded "last applied" set, and every writer must keep keys it does not own.** Nudge profiles (`cli_nudge_profiles`, table `cli_fleet.NUDGE_PROFILES`) store `profile` + `profile_kinds` next to `on` in `nudges-kinds.json`. Apply is a 3-way merge: a state nobody ever switched (nothing on, no `since`) takes the whole profile, else a new account keeps "nothing" for ever (#1572); any other first adoption only records; a later table change applies only its delta, and runtime overrides survive. The footer says only `reminders off N`. `set_nudge_kind` rewrote the whole payload as `{on,since,by}` and would have erased the profile, so all writers go through `tmux_io.write_nudges_kinds` (atomic). Box type comes from ONE classifier (`cli_box_class`), shared with the box-class marker.
- **#1194 — `cli_worktree_sweep.py` is a FACADE; the reclaimers live in stdlib leaves.** Module map:
  - `cli_worktree_common` = shared plumbing: git runner, porcelain, base-branch, admin-dir, recency/live-use, #348/#513 gates;
  - `cli_worktree_stale` = #345 sweep + #348 locked-dead classification + #513 salvage + `cmd_sweep_worktrees`;
  - `cli_worktree_orphans` = #348 orphan branches;
  - `cli_worktree_reclaim` = #834/#939 disk-guard rung;
  - `cli_lane_target_reclaim` = #545 `target/` purge + `cmd_purge_lane_targets`.

  Put a fix in the leaf that defines the function, not in the facade.
  Patch seams follow the code: `patch.object(cli_worktree_sweep, X)` no longer intercepts a call made inside a leaf.
  During the split, 8 test functions patched the facade. 7 went red and 1 went GREEN silently.
  A missed seam in a CLI wiring test runs the LIVE command against the real `~/.claude`. Here a real `sweep_stale_worktrees(dry_run=False)` ran: all 200 rows were SKIP and it stamped the cadence state.
  So retarget the seams in the SAME commit as the split, or run the red phase with home, log and state injected. `test_worktree_sweep_facade_1194` bans facade patches and pins the 58-name surface.
  Split method (#830 kit): a generator reads the pinned base with `git show`, slices line ranges, and derives imports with `symtable`. Prove the move is verbatim by comparing `ast.get_source_segment`.
- **#1195 — a reclaimer with real-home defaults refuses them under pytest (`cli_reclaim_guard`), and the refusal is its own leaf.** Both reclaimers call `refuse_real_paths_under_pytest` right after resolving their paths, before the cadence gate. It raises when `home` is the real home or an ancestor of it, or when a path is inside its `.claude`. Real home = the passwd home + `CLAUDE_DIR.parent`, so a $HOME repointed to tmp passes. The detection is `disk_guard_escalation.running_under_pytest` (#1136). A new top-level name in a split leaf breaks the #1194 exact-surface lock, so shared additions go in a new leaf, imported lazily. A RED test that calls a reclaimer with real defaults must also make discovery raise and mock the log writer; then the unguarded run fails before any write. To find hidden callers, run the full suite with a `-p` plugin that records each exception `__init__` (placed in the worktree root: a PYTHONPATH prefix is refused).
- **#1195 item 5 — a reclaimer that ages a LIVE session's files must age them by USE, not by mtime.** The disk-guard scratch rung aged a live session's `scratchpad/` children by newest mtime, so a helper script executed hourly but never rewritten (`merge-one.sh`) looked days old and was deleted from under the session; `_target_in_live_use` sees only an open fd/cwd/exe, never "ran a minute ago". Fix: `cli_scratch_use.scratch_use_stat` = newest `max(mtime, atime)` over FILES (relatime trails a read by ≤ 1 day, inside the 2-day floor; noatime degrades to the mtime rule). Three traps: (1) never count a DIRECTORY's atime — the sweep's own `os.walk` listing bumps it, so the sweep would mark every dir used by itself (an empty dir falls back to its own mtime); (2) the scratch path must stat only, never open — `tests/test_scratch_atime_1195.py` spies `open`/`io.open`/`os.open`. (3) re-check at ACT time too: the drain deletes children one by one after the plan, so `scratch_session_live_recheck` refuses a `<uuid>/scratchpad/<child>` read or held open since (`child_in_use`); a child path used to fall through as not-a-uuid. `_scratch_stat` is now the mtime half of the same ONE walk (a duplicate walk is a review finding). The dead-session age stays mtime-only (liveness is authoritative there; a stray `grep -r` must not postpone real litter).
- **#1196 — an install step that walks `_checkout_roots` must be inert with the REAL runner under pytest.** Install tests patch `CLAUDE_DIR` to a tmp dir whose parent can be `/tmp`, so the walk would reach sibling fixtures and call real `gh`. `cli_git_identity.install_step` skips when `run is None` and `PYTEST_CURRENT_TEST` is set; tests inject a gh-faking runner (git real) and pin `GIT_CONFIG_GLOBAL` to a temp file to prove global config is never written.
- **#1210 — the hand-off RFR diff base is the INTEGRATION branch: `origin/develop` first, then the `origin/HEAD` target, then main/master; never `origin/dev`.** odoo-erp's origin/HEAD is `main` while stream branches target `develop`, so a `main...HEAD` diff fed the #1073/#1077 pre-flights every unreleased develop change (#8790/#8778 refused for files never on the branch). On a 2-branch repo HEAD is `dev` itself, so an `origin/dev` base gives an empty diff. A `run(argv)` fake that answers `symbolic-ref` + `diff --name-only <base>...HEAD` pins the order (`tests/test_handoff_diff_base_1210.py`).
- **#1288/#1291 — a gk BOUNCE belongs to a LANE, not to the ticket.** `cli_gk_watch` reads each RFR's `Branch:`/`HEAD:` and gives a bounce a `lane_branch`: its own `Branch:` line, else the lane of the RFR comment id it cites (`RFR: issuecomment-<id>` — live gk verdicts often carry no `@sha`), else the RFR whose `HEAD:` matches the bounce `@sha`, else the single lane of earlier RFRs (several lanes = unknown, never guessed). ONE predicate `rfr_answers_bounce` decides "answered" for gk-watch AND the label clear: the RFR names the bounce comment id (any lane, so a re-cut lane releases it), or it is on the bounce's lane; an unknown lane is answered by any later RFR in gk-watch but needs the id named to clear the label. All open bounces sit in `open_bounces`; the pre-flight checks the bounce the RFR names, else its own lane's, else an unknown-lane one (`pick_bounce`); the composer drops `prio:bounce` only when the RFR answers EVERY open bounce (`rfr_clears_all`). Compare branches via `norm_branch` (the composer stamps the `owner:branch` fork form). The legacy `F<n>` id stays line-anchored (#1219), and the regex keeps no two `[ \t]*`/star groups adjacent: a gk comment is untrusted input and the old shape was quadratic on blank runs. The RFR diff base is `upstream/develop` first (#1254).
- **#1361 box-queue `dirty_kind` = the reader contract, never `reason`.** Write state via `_set_state(st, state, reason, kind)` only: `released`/`reclaimed`/`refresh-failed`, `""` = pristine OR unknown (corrupt/old file; dirty+`""` is never "released"). A new dirty transition without a kind is a bug.
- **#1344 `--body-file` stamps `Verified-at-UTC:` (`cli_handoff_stamp`).** The gate reads labels inside fences too (first match wins), so a fenced copy is REFUSED, never left or rewritten; the receipt hashes the stamped file.
- **#1333 audit precision — count by a DENY-list, never a parsed allow-list; read each account as itself.** Counting only JS an HTML page served hid real UIs (multi-line `<script`, template `src`, pages in `.rs`/`.j2`, bundler entries): for an audit a silent false negative is worse than a visible false positive. Every hand-written JS/TS counts, minus known non-UI files (`_bg.wasm` pair / Trunk hash, lcov `coverage`, tooling dirs, gitignored paths via `git ls-files -o -i --exclude-standard --directory` in the same runner call). No `n <int>` = `StackCheckUnverified`, never clean. Pass the awk as an ARGV and test it under every awk on PATH (busybox via an `awk` symlink); `split` per line, never a substr loop (gawk: 34 s on one 0.8 MB line). A row's `account` picks the ssh login (`account_identity`).
- **#1396** `decisions <owner/repo>#N`: `cli_decisions.py` on `gates/decisions.py`, gate in `_handoff_epic_preflight`.
- **#1425 — `onboard-project --host <account>@<box>` (a #1184 project account): the repo is created HERE, the account only pushes.** The account has no gh over a non-login ssh (its App GH_TOKEN loads only in a login shell) and an App bot cannot create an owner repo, so `cli_onboard_account.create_account_remote` runs `gh repo create <declared repo> --<public|private>` with the controller's gh ("already exists" is reused), adds `origin` on the account, and a separate `step_push` (after the branch step, so `dev` goes too) pushes what origin lacks with the account's token. The target is `SERVICE_ACCOUNTS[acct]["repo"]`, never the path-derived name. Commits carry the owner noreply identity only when the repo has none; the registry row records the box (`account_box`), never the ssh target. A run that rewrote the registry auto-commits it (#946): read `git log -1` after any real onboarding before pushing. Every step result must come from the command's own return code (the CI gap ticket read `filed` while `gh issue create` failed).
- **#1469 — a `sys.exit` deep in a push step skips every later step.** `_deploy_to_all_remotes` exits 1 on any failed target; root legs now run from `_apply_root_legs()` before the re-raise (exit code 1 only). A new post-deploy step goes in that helper.
- **#1492 — an install never overwrites a value the OWNER sets in Claude Code (owner 16.12.2026).** `effortLevel` is `setdefault` only; `autoCompactWindow` and every `modelSettings.<model>.*` (where `/effort` and `/autocompact` persist) are left alone. The #751/#1260 unconditional set + strip reset them fleet-wide on every push, and sessions started after a push looked "dumber". Before adding any managed settings default, ask: can the owner set this key himself? If yes, a default only when absent, never an overwrite.
- **#1504 — swapping the managed main (`model_lineup.py`).** (1) Keep the previous main in `OWNER_SELECTABLE_MAIN_MODELS`, else the #1203 gate blocks every running session mid-turn; an owner-selectable main counts only while NO fallback marker is in force. (2) Deploy the lineup FIRST: until a box has it, the gate blocks the owner's new-model sessions there, and a full push takes ~1 h (the owner waited, angry). Run the lineup tests, then the post-test half of `cmd_push` (git push, `cmd_install`, `_deploy_to_all_remotes`, `_apply_root_legs`; ~6 min) and the full push right after, only on the owner's order. (3) `modelSettings.<model>` (`/effort`, `/autocompact`) does not carry to the new model and is never written by us (#1492): tell the owner. (4) An old CLI is probed with the official binary in scratch, never by upgrading a box.
