---
paths:
  - "gates/**"
  - "cli_concurrency.py"
  - "cli_odoo_board.py"
  - "goal_registry.py"
  - "cli_lane_liveness.py"
---

### airuleset internals — gates/

`gates/` holds the pure-predicate leaves shared by the Stop hooks (`hooks/**`) and the
`airuleset.py` composer pre-flights (`_handoff_*_preflight`). Each leaf is a pure function +
`re` predicate; tests call the pure functions directly (no hook I/O). NEW gate lessons land here
until the ratchet cap, then the oldest move to `.claude/rules-reference/internals-archive.md`.

- **#1077 — `gates.agenteval` ties a guide-SOURCE change to a recorded agent eval.** A changed
  path matching the four globs (`docs/<tenant>/navody/**`, `docs/**/build-*-guide.py`,
  `docs/**/navody_*_sections.py`, `docs/**/*-qa.json`) makes the `airuleset.py handoff` composer
  pre-flight (`_handoff_agent_eval_preflight`, right after the `_handoff_guide_preflight` block in
  `cmd_handoff`) demand an `AI-eval: <fixture>-qa.json → <tally> (<report>)` line whose fixture AND
  report exist under `cwd`, OR `AI-eval: n/a — <why>`. The per-tenant fact `agent_eval: NONE — <why>`
  in `.claude/streams/<stream>.md` (read via the shared `gates.navody._read_stream_file`, same
  rename-alias resolution as `navody_url`) makes a bare `n/a` sufficient yet STILL mandatory. The
  RUNNER stays the project's (`services/agent/scripts/eval_navody.py` in odoo-erp — copy-target
  fail-closed, persona enrollment, effect verify+revert); airuleset defines the RULE, never a second
  runner. FAIL-OPEN when the diff is undeterminable (the sibling pre-flights' never-false-accuse
  convention). Rule text + `paths:` injection: `rules/guide-agent-eval.md` (+ profile line + a
  `situational-triggers.conf` row so it also lands at the hand-off action). Owner ruling 18.9.2026.
  **Five reusable gotchas (both fresh-context reviews):** (1) **a NEW composer pre-flight MUST be
  wired into BOTH `cmd_handoff` AND `_cmd_handoff_post_body_file`** — `cmd_handoff` early-returns to
  the pass-through for `--body-file` (~5407), the path the odoo-erp guide streams hand off through,
  and there is NO Stop-hook backstop, so a compose-only call site is a SILENT no-op for the target
  streams (the #1073/#1106 both-paths convention); lock BOTH with an `inspect.getsource` wiring test.
  (2) **a `\S+<literal>` regex under `.search` is O(n²)** on a long non-matching line (the fixture
  token: measured 36 s @ 80 KB) — extract by whitespace tokenisation, and a ReDoS test must feed a
  long NON-whitespace token (a whitespace-broken input never reaches it). (3) **parse the TRAILING
  `(...)` group for a report**, never the first — a natural tally `16/18 (2 skipped) (report)`
  false-blocks otherwise (fail-closed false-accuse). (4) **a rule's `paths:` frontmatter must be a
  SUPERSET of the gate's own source globs** or an operator edits a guide source without ever seeing
  the advisory rule on Read (dual-definition drift, #1073/#1099); when two frontmatter globs both
  cover a case a content-lock loses teeth for one, so lock each glob with a case ONLY it covers
  (mutation-verify catches this). (5) **`context-baseline --check` counts EVERY
  `profiles/universal.profile` line, incl. path-scoped `rules/*.md`** (`cli_context_baseline.
  _measure_repo_ceilings` reads the raw profile, not `categorize_entries`), so adding a `rules/` line
  — required to install a path-scoped rule to `~/.claude/rules/` — ALWAYS bumps `module_count` even
  though a path-scoped rule adds ZERO genuinely-always-on bytes, and `context-baseline --check`
  cannot stay "unchanged"; downstream `nudge-module-context-cost.sh` then exits 1 (2
  `test_context_diet_tier3` fails). The honest fix measures only `categorize_entries`'s modules half.
- **#1064 — the `Design-by:` stamp records the CONFIGURED (launch) model, the API-SERVED model
  is an optional ` (served: <id>)` audit suffix.** The stamp is the ONE token the design check
  (`gates.designdispatch.check_issue`), the anti-spoof gate (`gates.designbypost`) and the float
  audit (`cli_model_audit`) read. It USED to record the served model, so a Fable-LAUNCHED main
  served another model for a turn (a FLOAT) stamped the wrong id and the gate refused the main's
  OWN design — forcing an `airuleset:design-by-ok` bypass that also hid the class the gate exists
  for. Now `cli_authorship.configured_model(cwd)` resolves the LAUNCH id: implementer env alias
  (`AIRULESET_ROLE`+`ANTHROPIC_MODEL`) → pane argv `--model` (`_pane_configured_model`, a
  READ-ONLY reuse of `watchdog._pane_claude_pid` + `/proc/<pid>/cmdline`) → `MANAGED_MODEL` →
  `unknown`. `stamp_line` appends the suffix ONLY when the served model is known AND differs
  (normalised compare, so a `[1m]` tag never triggers a spurious suffix); byte-identical
  otherwise. `_DESIGN_BY_RE` tolerates + captures the optional suffix; `newest_design_by` stays a
  `(role, model)` 2-tuple (served is surfaced in `check_issue`'s refusal reason via
  `_newest_design_by_match`); the accepted set is unchanged (only the Fable id). The design-record
  `unknown` refusal now fires ONLY when NEITHER configured NOR served resolves.
  - **Dependency-light discipline (why the imports are lazy):** the design check never imports
    `cli_authorship`, and the anti-spoof gate calls ONLY `authorship_role` (never
    `configured_model`) — so `cli_authorship`'s `watchdog`/`airuleset` imports MUST stay lazy
    (inside `configured_model`/`_managed_model`/`_pane_configured_model`), else the two light gate
    hot paths would drag the whole import graph in. `_pane_configured_model` is best-effort/None on
    every failure (no tmux, cross-user `/proc` denial, malformed cmdline).
  - **WORKFLOW GOTCHA — `hooks/block-design-by-spoof.sh` blocks the literal `Design-by:`+`main`
    token inside ANY `gh issue comment` / `gh api …/comments` Bash command (incl. its `-F` body
    file) from a worktree/implementer cwd.** So a lane worker's `Anchors-confirmed:` / `Reviewed:`
    comment that QUOTES the token is blocked — reword to "main-role stamp". And write a TEST file
    that contains the token via the **Write tool**, never a Bash heredoc (`cat > f <<EOF … gh issue
    comment … Design-by: main … EOF` trips the hook on the heredoc's command text).

- **#1073/#1099 — the guide-maintenance gate (`gates/navody.py`) has TWO halves that must AGREE
  on where a guide file may live; change one, check the other.**
  - `_is_guide_file` / `_GUIDE_PATH_RE` — the diff-PATH predicate (`guide_maintenance` uses it to
    decide whether the RFR diff touched a guide). It matches the basename `navody-*.html` at ANY
    depth under `docs/<tenant>/`: `(?:^|/)docs/[^/]+/(?:[^/]+/)*navody-[^/]*\.html$`. The
    `(?:[^/]+/)*` segment is `/`-anchored, so matching is LINEAR (the repo's #577/#1010
    no-catastrophic-backtracking discipline) — keep any future widening `/`-anchored.
  - `_repo_static_ok` — the repo-static basename glob, which ALREADY resolves the guide by
    basename recursively (`glob.glob(.../docs/**/<base>, recursive=True)`).
  - #1099: the two disagreed — `_GUIDE_PATH_RE` matched exactly ONE segment under `docs/<tenant>/`
    while the glob matched any depth, so a nested tenant layout (montalu's
    `docs/montalu/prirucka/navody-vyroba.html`) false-blocked docs-only hand-offs and streams
    learned the `# airuleset:handoff-ok` bypass. Only the basename `navody-*.html` and the
    `docs/<tenant>/` prefix are the contract — never the depth.
  - Wording appears in FIVE spots to keep in sync: `gates/navody.py` module docstring (~22), the
    regex comment (~68), `guide_maintenance` docstring (~353) and its BLOCK message (~368); and
    `airuleset.py` `_handoff_guide_preflight` docstring (~4671) + the compose-path comment (~5266).
    All say `docs/<tenant>/**/navody-*.html` since #1099.

- **#1106 — spec anchoring: ONE hermetic `gates/spec.py` core wired into FOUR existing gates + a
  cache, all CONDITIONAL on a `Spec:` line so a non-spec repo is byte-identical.**
  - `gates/spec.py` is the sole home: `parse_spec_line`/`ticket_has_spec` (the `Spec: #N §x` /
    `Spec: none — <why>` line), `specs_for_stream` (the `specs:` fact in `.claude/streams/<x>.md`,
    reusing `gates.navody._read_stream_file` — the #1073 stream-fact pattern), the four gate token
    classifiers (`filing_spec_block_reason`, `classify_spec_design`, `classify_spec_check`), the
    settled-question overlap (`parse_settled_questions`/`content_tokens`/`settled_conflict`/
    `check_question_against_cache`) and the renderer
    `spec_partition_audit_clause` (#1137 retired `spec_status_line`). STDLIB-only at import; `gates.navody`/`gates.spec` imported
    lazily inside the fns so the classifiers.py review-gate change never circular-imports.
  - Wiring: FILING = a `spec_reason` tier in `gates/filing/__main__.py::classify_command` next to
    `stream_reason` (needs `_explicit_stream_labels` imported from `gates.filing.parse`). DESIGN =
    `cli_design_record.validate_body(raw, ticket_body=None)` — `cmd_design_record` fetches the
    ticket body once via `gates.ghread.read_issue` (fail-open). REVIEW = `classify_review_comment`
    gained an optional `ticket_body` param (None → unchanged for every pre-#1106 caller) +
    `airuleset.py::_handoff_spec_preflight` sibling of `_handoff_gk/guide_preflight`, wired into
    BOTH the compose path AND `_cmd_handoff_post_body_file`. QUESTION = `gates/spec_question.py`
    (Stop-hook runner, PYTHONPATH-invoked from `stop-check-question-quality.sh` after BLOCK
    extraction, before the #1006 shape checks; a cheap "no `~/.claude/spec-settled/` dir" short-
    circuit before any slug/git resolution so a non-spec repo pays nothing).
  - Cache: `cmd_tickets_status --refresh` writes `~/.claude/spec-settled/<name>.json` from open
    `label:spec` tickets (`_refresh_spec_settled_cache`, one cheap `--label spec` list that
    returns empty for non-spec repos → no second call) + records `spec_open`/`spec_missing` on the
    cwd entry for the OPTIONAL `_nudge_text` SPEC-ANCHOR clause (read back via
    `ops_wait_recheck._spec_missing_signal`). No gh on the Stop path.
  - CLI: `airuleset.py spec-change --spec N --section x --body-file <new>` (`cli_spec_change.py`,
    `edit_section` pure fn) is the ONE path a deviation takes: `gh issue edit --body-file -` +
    a `Spec-change:` comment. Overlap direction in `settled_conflict` is `|q∩block|/|q|`
    (fraction of the SETTLED question present in the block) so a long briefing never dilutes it;
    entries < 3 content tokens are skipped.

- **#1100 — the ONE stream-fact reader (`gates/navody._read_stream_file`) resolves the stream
  through the fleet rename alias, so a RENAMED base stream finds the file that kept the old name.**
  - `_current_stream()` returns the UNSPOOFABLE uid (`montalu1`/`david1` after the #537 rename) —
    it stays the uid, never a mapped name. The alias resolution lives in the READER, not the
    identity.
  - `_read_stream_file` builds `_stream_file_candidates(stream)` = `[stream] +
    _alias_equivalents(stream)`, EXACT name first, deduplicated; the FIRST candidate whose file
    exists wins. So `montalu1` finds `montalu.md`, `david1` finds `david.md`; both edge directions
    resolve (a future FILE rename `montalu -> montalu1.md` too).
  - `_alias_equivalents` reads `cli_fleet.STREAM_RENAME_ALIASES` LAZILY (a ZERO-import pure-data
    leaf) in a `try/except -> []`. A gate / Stop hook must NEVER import the `airuleset` facade or
    `cli_quals` (the 11k-line facade must not load in the hook) — this is the ONE place the alias
    is read differently from `cli_quals._stream_rename_equivalents` (which reads
    `airuleset.STREAM_RENAME_ALIASES` for test-patchability); the EDGE semantics are mirrored, the
    import source is not. It degrades to the exact name alone when the import is unavailable.
  - NO numeric-suffix heuristic: `montalu7` with no `montalu7.md` stays fail-closed UNKNOWN — a
    WRONG tenant's client guide is worse than UNKNOWN (Approach 3 rejected). Only the declared flat
    table resolves.
  - `gates.spec.specs_for_stream` inherits the fix FOR FREE (it reads via `_read_stream_file`); so
    does `tenant_surfaces`. The UNKNOWN block text (`_fix_unknown(candidates)`) names the candidate
    files so the next operator sees the alias, not a phantom file. Tests:
    `tests/test_navody_stream_alias_1100.py` (mutation-verified, 6/6 killed).

- **#1066 — the UNHANDLED-bounce Stop gate (`gates/bounce_unhandled.py` +
  `hooks/stop-check-bounce-unhandled.sh`) reads a CACHE, never gh; the derivation lives OFF the
  Stop path in `cli_bounce_unhandled.py` (the tickets-status refresh).** Split of concerns:
  - `cli_bounce_unhandled.derive_at_refresh` runs at `cmd_tickets_status --refresh` (one `gh` comment
    read per `prio:bounce` member, quota-guarded) and writes `entry["bounce_unhandled"] =
    [{"number": N, "verdict_ts": <epoch>}]`; the Stop gate only READS that cache field. So the Stop
    path stays gh-free (the sibling `gates.questionscope`/`gates.spec_question` discipline). Do NOT
    add a gh call to the gate.
  - **Fail-open has TWO shapes (#1066 R1) — keep them distinct.** WHOLE-slice read failure →
    `derive_numbers` returns None → the caller leaves the cache field ABSENT (never a false
    '0 unhandled'). PER-member failure → `unhandled_from_fetch` returns `(entries, read_ok,
    unreadable)`: the unreadable member is OMITTED (never reported unhandled, which would false-BLOCK,
    nor claimed handled) while a CONFIRMED-unhandled sibling is NEVER dropped, and `derive_numbers`
    LOGS `unreadable` so a persistently-unreadable bounce is surfaced, not silent.
  - **Reader substitution (design named `gates.ghread.read_comment_bodies`, which returns
    `list[str]` of BODIES only).** `cli_gk_watch.watch_issue` needs full `{id,body,login,created_at}`
    rows, so the leaf drives it over `airuleset._infra_ticket_comments` (the SAME reader
    `gk_watch_issue` feeds — genuinely ONE derivation), NOT `read_comment_bodies`. It deliberately
    passes `head_ts_fn=None` (the `bounce-unanswered` verdict ignores the PR head) and batches the
    rate-guard once, which is why it wires `watch_issue` directly instead of calling `gk_watch_issue`
    (that does a per-member `_pr_head_commit_ts` gh call and exposes no head-skip knob).
  - **The `prio:bounce` label constant is imported LAZILY** from
    `cli_quals._GK_HANDOFF_BOUNCE_OVERRIDE` inside `_bounce_numbers` (refresh path only) — never
    module-top, or importing the leaf for its `BOUNCE_GRACE_SECONDS` constant (the gate does) would
    drag `cli_quals` onto the Stop path.
  - **`gates.questionscope`'s infra-LABEL verdict is role-scoped (#1066 finding b):** the
    `verdict == "infra"` block applies only when `cli_concurrency.resolve_role(cwd) != "infra"` —
    from the INFRA window a bare `#N` naming an `infra` ticket is an ordinary owner question (passes);
    FLOW/review windows still route to infra. Only the LABEL verdict is scoped; the U-independent
    TEXT-shape trigger (`_is_release_block_shape`) stays unscoped. Fail-safe: an unresolvable role →
    None → keeps the FLOW route (only a CONFIRMED infra window is exempted).
  - Tests: `tests/test_bounce_unhandled_1066.py` (32, every lock mutation-verified). `cli_quals.py`
    is UNCHANGED — the #512 `NEEDS_ACCEPTANCE_GK_OVERRIDE_LABELS` override already pulls the 6474
    combo (`needs-acceptance,ops-wait,prio:bounce`) to workable, so the partition lock HOLDS
    (re-locked, not re-implemented).

- **#1161 — the epic-rehearsal composer gate (`gates/epic_rehearsal.py`, `airuleset.py::_handoff_epic_preflight`) and the post-release metric (`cli_post_release.py`, `slice-quals`/`core-quals --post-release`), four reusable facts.**
  - **A marker-comment gate must check the comment's EVIDENCE, not only the marker line.** The first cut passed a gk instruction `Epic-rehearsal: still missing -- rehearse #42` and a run with a `FAIL` row, the same trap #1053 closed for `Verified-on-copy:`. `rehearsal_evidence` now needs the copy it ran on, at least one PASS table row and no FAIL row. It reads each result cell by its LEADING token and skips the header row, so a `pass/fail` header or a `pass (was fail before)` cell does not flip it.
  - **A new composer pre-flight needs a BEHAVIOURAL test on every path.** An `inspect.getsource` count (the #1077 wiring lock) let the review delete the compose-path `return 1` and drop `**_ep` from two receipts with the suite green. Drive `cmd_handoff` (compose) and `_cmd_handoff_post_body_file` end to end: patch the gate dir/log, the sibling pre-flights, `gk_watch_issue`, `cli_handoff_template.compose_body`/`validate_passthrough_body` and `subprocess.run`, and give the gate's gh/git reads the `ghread._run` seam. The shared harness is `tests/test_epic_rehearsal_review_1161.py::_gated`.
  - **Scope a sub-dev composer gate with `resolve_authority != "full"` (the #1105 precedent).** That also keeps every EXISTING composer test (they run on the full-authority controller) off real gh without editing `tests/conftest.py` or `cli_remote.py`, both of which sit AT their ratchet ceilings. `--sign-only` reads the body's `HEAD:` line for freshness (`head_from_body`); the local HEAD is only the fallback.
  - **Worktree-guard trap:** a `python3 - <<EOF` heredoc whose TEXT names `git` (even inside Python strings) is refused as "too complex to verify". Write edit or mutation scripts to the scratchpad with the Write tool and run `python3 <file>`.

- **#1165 — dispatch-prompt ticket parsing lives in `gates/ticketrefs.py`; widen a fail-closed parser MONOTONICALLY.**
  - The number is 1-6 digits after an `issue`/`issues`/`#` prefix (the prefix disambiguates, never the width). `gates.designdispatch.issue_numbers` re-exports `ticketrefs.issue_numbers`.
  - Widening a pattern also widens WHICH LINE is the lead: a 1-digit `#N` (`Step #1`, `PR #7`) would have stolen the lead from `Work issue 1165`, and a PR lead is skipped as a PR, so the dispatch was ALLOWED unchecked (fail-open). Rule: the lead is the first line with a STRONG reference (an `issue` run or a >= 2-digit `#N`, the pre-fix set); a line with only 1-digit `#N`s leads only when nothing stronger exists. A 1-digit `#N` outside an `issue` run is read only on a lead line with no run.
  - For a fail-closed gate, an ambiguous follower (`issue 4, 7`) is over-checked, never dropped: dropping it fails OPEN.
  - Round 2: ONE parser for every consumer. `ticketrefs` drops each `PR #N` / `PRs #A, #B` / `pull request #N` run BEFORE the lead line is picked (a `PR #201` lead used to be skipped as a PR, so the ticket went unchecked). `cli_lane_liveness` via `branch_ticket_number` / `text_ticket_numbers`. A consumer that must still ALLOW a PR-only dispatch (#1070 item 2) falls back to `pr_numbers` and verifies each is a PR — dropping PR refs from the parser alone turned that allow into a "names no ticket" false block (caught by `test_gate_calibration_1070`). A SINGULAR `PR #50` owns ONE number (a run-owning PR regex swallowed `#43` in `issues #41, PR #50, #43` = design-gate fail-open); the `Work issue N` line leads over an earlier `follow-up of #1100` line; `(?<!/)issues?` so a scratch path is no run. Diff old vs new over a prompt battery before trusting a parser change.
  - Before changing a function a verbatim-move pin (`_MOVED_FUNCS`, #1107) covers, release it in its OWN test commit; `tests/size_ratchet.json` is never raised by a lane, so keep that edit line-neutral.

- **#1177 — a bundle detector scoped to the DELIVERED block misses what the model moves OUT of it;
  count client drafts in `gates/draftbundle.py`, the hook is a thin adapter.**
  - The 29.9 montalu4 stream put two client drafts ABOVE the `**Otázka —` head (the phone view is
    capped), so the #1006 counters on `$BLOCK` saw only the decision, and `ZbynekAI 4` missed the
    bare-signature regex. With approval intent in the block, the module reads the whole `$MSG`
    (stdin; block via `AIRULESET_QQ_BLOCK`), fail-open on any error.
  - The first cut (an inline awk in the hook) was refuted on 32 shapes by one fresh review. Four
    traps: a verb list is too narrow (`odpovedať`, `dať klientovi`, `súhlasíš`, `OK`) AND too broad
    (`po[sš]l` hits `poslednú`, `schv` hits past-tense `schválil`) — widen by CLIENT/DRAFT nouns and
    anchor verb suffixes; a line ENDING in the signature is prose (option bullet, `✅ Výstup:` line)
    — count signature-ONLY lines; a client quote or an already-sent message is context — skip runs
    headed by an incoming (`napísal`) or sent (`odoslaná včera`, `odišli`) cue; count unsigned drafts
    only from target HEADERS and merge groups sharing a thread/task/name key with a signed draft.
  - The review's probe messages became `tests/fixtures/draftbundle_1177/*.txt` (fb* pass, st* block)
    driven through the real hook: a review's reproductions are the cheapest regression corpus.

- **#1179/#1180 — a Stop gate that judges THIS TURN's tool calls (`gates/handover.py`); two fresh
  adversarial reviews found every trap below.**
  - **Turn = after the last genuine prompt.** Stop-hook feedback is `isMeta: true` and a
    `<task-notification>` is a user entry too; neither may reset the turn, or a blocked turn loses
    its own evidence. Pair every `tool_use` with its `tool_result.is_error`: a failed call never
    SETTLES, but a post inside a failed chained call still OWES when its own success line
    (`OK: mail.message N posted`, `issuecomment-`) is in the result.
  - **Reuse the family's shell primitives** — `gates.selfservice` `_capture_heredocs`/
    `_strip_prefix`/`_tokens_of`/`_apply_cd`/`_resolve_body` (as `gates.labeledit` does) +
    `split_top_level`. Resolve bodies from `$(cat F)`, `$VAR` assignments, stdin (`<`, `cat F |`,
    heredoc), `--body-file`, and files written earlier IN THE TURN (Write / `cat > f <<EOF`) — a
    deleted temp body file stays readable.
  - **Evidence must be an ACTION shape, never a keyword.** Round 1 let mentions settle debts
    (echo, grep, `# comment`, TodoWrite, an Agent prompt, the comment itself). Evidence = a task-CLI
    `move`/`--stage` token set, a python/curl script writing `stage_id` bound to the verification
    target (a word, or an injected `verif_id`: the per-box config id went with #1306), or an `mcp__*` write; shlex `comments=True` drops `#` tails.
  - **Scope content matches to a record LINE** (`^Acceptance-thread:`) so a LANE-RETURN / review
    quoting the token creates no debt. **Bound every gap regex**: a nested `(?:\w+GAP){0,2}` took
    35 s on 20 KB and one DOTALL lazy `.*?…​.*?` over a script went quadratic — keep a timing lock.
  - **Read the foreign contract live first** (read-only `gh api …/contents`): odoo-erp develop's
    poster already refuses a project.task post without `--handover`/`--no-stage-move` (odoo-erp
    8606), so the gate is the backstop for what the poster cannot see (a Discuss handover naming
    tasks, `Acceptance-thread:`, the `post()` API).
  - **The #1102 co-fire budget left `client-board-stages.md` ~6 B headroom**: new rule text is paid
    byte-for-byte by condensing unlocked prose — grep every `assertIn` lock (`montalu vocabulary`)
    first. A commit whose Bash text names a foreign `#N` is refused by the design gate; write the
    lesson with the Edit tool and cite foreign tickets without the hash.

- **#1203 — a Claude Code model FALLBACK is read from the transcript, never the payload, and one
  shared reader (`model_fallback.py`) serves the footer, the gate and the watchdog.** The live shape:
  an ASSISTANT entry whose `message.content` holds `{"type":"fallback","from":{"model":..},"to":
  {"model":..}}` and whose `message.model` is already the fallback model; every later reply carries
  that model; the statusline payload's `model.id` keeps naming the configured one. A typed `/model
  <id>` is a `user` entry with the `<command-name>/model</command-name> ... <command-args>` composite
  (a raw-text match never confirms a slash command: `watchdog/slash_command.py`). Skip `<synthetic>`
  and sidechain entries. `gates/modelfallback.py` (hook `block-model-fallback.sh`, matcher `*`) runs
  on EVERY tool call, so it must stay cheap: a bounded tail read and the lineup from the stdlib
  `model_lineup.py` (re-exported by airuleset.py) instead of `import airuleset` (~0.13 s). It fails
  OPEN on every read error (logged), exempts `agent_id` subagents and `AIRULESET_ROLE=implementer`,
  and a `/model <managed>` typed after the last reply reads as restored so the next reply's first
  tool call is never blocked. The CLI's own switch: `CLAUDE_CODE_DISABLE_REFUSAL_FALLBACK=1` in the
  managed settings env (2.1.284 `iL()`), not the broader `CLAUDE_CODE_NO_MODEL_FALLBACK`. Watchdog
  Job 54 (`watchdog/model_restore.py`, kind `model-restore`) skips only the transcript-liveness gate
  when typing `/model` (the blocked session's /goal loop never goes quiet; `/model` is idempotent,
  so the #855 type-ahead double-drain harm does not apply), never touches a non-Claude model, and
  since #1137 journals the confirmed restore instead of filing a re-review ticket.
  **Two review rounds, reusable:** (1) a plain model MISMATCH is not a fallback — an old-lineup
  session looks identical — so the word "fallback" needs a marker STILL IN FORCE (no later reply on
  another model; `find_marker(stop_model=managed)` stops at a later managed reply), else it is
  OFF-LINEUP: restore, journal. (2) the #1060 implementer window shares the
  main's cwd, so a cwd→newest-transcript mapping can hand both panes the same sid: skip the
  implementer BEFORE `seen.add(sid)` and exclude its session id from the lookup, or the main pane is
  silently dropped.

- **[Moved to `.claude/rules-reference/internals-archive.md` at the #1137 mode / session-scope removal, 2026-10-25 — grep "#1137 — flipping the ONE concurrency resolver's default" there]** the machinery it describes is removed.
- **#1203 subagent slice — a subagent's OWN transcript is `<session>/subagents/agent-<agent_id>.jsonl` and every entry in it is `isSidechain: true`.** A main-session reader that skips sidechain entries therefore sees nothing there; `model_fallback.tail_state(..., sidechain=True)` reads them. The hook payload's `agent_id` is the bare hash (the worktree pin name). Validate it as 1-64 alphanumerics before building a path, and prefer `agent_transcript_path` when the payload carries it. A subagent blocks only on a PROVEN fallback (a marker in force): per-dispatch models legitimately differ from the managed one. The controller had 12 real fallen-back subagent transcripts (25.9.). A character-class literal like `"abc…XYZ0123456789"` trips `block-sensitive-staging.sh` as a 32+ char blob, so build it from `string.ascii_letters + string.digits`. If a blocked `git add` already staged the literal, `git restore --staged` it first, because the hook re-scans the index on every staging command.
- **[Moved to `.claude/rules-reference/internals-archive.md` at the #1137 mode / session-scope removal, 2026-10-25 — grep "#1229 — the sequential gate counts ANY worktree lane" there]** the machinery it describes is removed.
- **#1258/#1259 (owner 24.10.2026) — an exempt filing reason is a decomposition door, and a per-account doctrine exception for a bash hook rides an install-written marker.** (1) `planned-work` was exempt from every cap, so one owner task became a pile of child tickets (david3: 8 of 12 PASS filings in 30 days; odoo-erp 348 issues in 30 days). It is retired: `ALLOWED` drops it, and its block reason (`planned-work-retired`) names the right action (a `- [ ]` checklist item in the parent). A retired criterion keeps a SPECIFIC reason; never let it fall into the generic `invalid-scope-gate`. Closing one exempt door opens the next: both reviews showed `user-request` became the split door (same owner quote on every child), so a child naming a parent is width-capped whatever its criterion and an unattended `user-request` is daily-capped; since #1137 nothing escapes (`architecture-rework` is retired, `architecture-rework-retired`). Retiring a doctrine also means sweeping every hook MESSAGE and deep companion that still orders it (`stop-check-untracked-work.sh` blocked "the rest stays in the #N checklist"). (2) Cap tests derive from `DAILY_CAP`/`CHAIN_WIDTH_CAP`, never hard-coded 8/9 or 2/3. Keep `CHAIN_WIDTH_CAP < DAILY_CAP`: at 2 = 2 the width cap can never fire and the per-parent scope is untestable, which is why width went to 1. (3) The presence quote (`_has_recent_owner_quote`) parses only `D.M.YYYY`; an ISO `2026-10-24` heading next to `verbatim` is still `presence-required`. (4) A client without an Odoo board (slovnormal, david1-4) is a per-user fact (`cli_odoo_board.NO_BOARD_USERS`). `_write_box_class_marker` writes `~/.claude/airuleset-client-board` = `off` (and removes a stale one), the question gate's Check 9 reads it, and `inject-situational-rule.sh` skips every `odoo-client-board*` row, so the board doctrine never reaches that session. Never detect the tenant from question prose.
- **#1298 — a label-time gate and the read-time rule it feeds must read the SAME evidence (`gates/opswait.py` + `cli_ticket_state.classify` fact `wait_unbacked`).** The first cut let the `ops-wait` gate pass on an issue BODY and an edited old comment (`updated_at`), while the footer reads only comments by `createdAt` — so a gate-passed ticket landed in I at once (review 🔴). Rule: decide the one source first (here: a COMMENT, aged by `created_at`), make the gate refuse every other shape (`create --label` included), and lock both halves with the same line parser. Three test traps: (1) in a FAIL-OPEN gate a fake read that RAISES is swallowed as "unreadable → PASS", so a `_no_read` probe must record calls and fail the test itself, not raise (it hid a missed `$(cat <<EOF)` body); (2) a party word list keyed on prefixes misreads real third parties (`Cloudflare Workers`, `repo owner`, `Marek Novák`) — keep anywhere-matches to names / our own machinery and put pronouns and role words in a WHOLE-party list; (3) the gate reads facts nowhere on the footer route, so a comment-derived fact is read by `cli_ticket_facts.refresh` from the existing batched W prefetch (no per-row gh) and served to the quals commands from the facts cache. A thin adapter for a rare label should exit in bash before python (`case "${PAYLOAD,,}"`): the python import cost ~0.2 s on every Bash call.

- **#1297 (owner 10.11.2026) — a filing CAP is a cramming pressure: once it fires, the work goes into an existing ticket as a comment the footer never counts.** #1259's 2/day cap, per-parent width cap and net-drain brake were removed; the anti-spam that stays is the part that targets SPAM, not VOLUME (`Dedup-checked:` + near-dup, chain-DEPTH, retired `planned-work`, presence for an away `user-request`). New criterion `separate-work`; `EXEMPT_FROM_CAP` became `PRESENCE_GATED` (its only remaining job). The counterweight is a CLOSE gate, not a filing gate (#1378 later added a filing-side worth-it bar + net-flow brake, see its lesson): `gates/closechecklist.py` + thin `hooks/block-close-with-open-checklist.sh` refuse `gh issue close` / `gh api …/issues/N -X PATCH state=closed` while the DESCRIPTION has an unchecked `- [ ]` line (child links `- [ ] #C` included). It reuses `hooks/close_guard_segment.analyze` (D_NUMS / D_NOTPLANNED / D_REPO_ARG / HAS_PATCH_CLOSE) instead of a second close parser, reads the body via `gates.ghread.read_issue` (REST), exempts not-planned, and FAILS OPEN (logged to `~/.claude/close-checklist-gate.log`) on every read error: a discipline gate must never wedge every close on a GitHub outage. `ratchet_counts.py` stays for the footer `▲` only. Reversing a doctrine means sweeping every hook MESSAGE and companion that still orders the old one (`grep -rn 1259` over modules/skills/hooks/agents), and the ~15 tests that pinned the caps are re-pinned in the GREEN commit (they assert the reversed owner ruling).

- **#1307 — a Stop gate that asks "was it ASKED this turn?" must read the turn's assistant TEXTS, and a question counts only where the notify hook delivers it (`gates/ownerdep.py`, wired at the "not a question turn" branch of `stop-check-question-quality.sh`).** `gates.handover.turn_tool_calls(texts=True)` interleaves `("_text", …)` per assistant text block and `("_resume", …)` per non-prompt user entry (Stop feedback, a task notification, an idle peer message); the default stays byte-identical for handover. A text settles only when it ENDED a stop (the next item is `_resume`, never a tool call) and carries an `❓ ASKED:` line or a last-line `❓ NEEDS YOU:` outside code; a bypass line in such a text settles too, or every later chained stop of a `/goal` / peer turn re-blocks. Five traps the three reviews found: (1) every exit a block message offers must be one the gate ACCEPTS ("remove the dependency" never cleared a debt already in the turn; it now pairs with the bypass line); (2) label keys must match write keys: a `create` is keyed by the issue number read from its result URL, a comment PATCH with no number (`#?`) settles with any U label; (3) a word-list negation window kills real dependencies phrased with a negated ACTION ("can't run until the owner approves", "isn't merged so it needs …"): cut clauses at conjunctions/subordinators and never cancel the until-form; (4) skip work cheaply BEFORE shlex: 1200 long commands took 6.3 s against the hook's 5 s timeout, and a substring test for `gh` matches "through"/"light" (use `\bgh\s`); (5) a retry cap that resets on the capped path cycles block×3/pass forever; reset it only on a clean evaluation. A prefilter grep in bash must be a superset of the python regex: the owner-name stem `zbyn` matches every `zbynekdrlik` URL, so match `zby(n[^e]|[^n])|zbynek[^d]` in bash and `zby(?:ně|ň|nek(?!drlik))` in python. **Follow-up (live FP 11.11.):** a whole-body re-send (`gh issue view N > F`, sed tick, `--body-file F`) judged every old line as new. A body edit from a file a read of THE SAME ticket filled this turn now counts only phrases the turn authored (Bash text, Write, Edit new lines); provenance is kept only through sed (no r/R/w/e) / readers / pipes via sed|jq|tr without file args / cp|mv, and dropped by any other write (`>>`, tee, scripts, heredoc scripts naming F, subagents, MultiEdit). An idle wake (`<task-notification>`/`<channel>` DIRECTLY after a text) bounds the turn; a wake after Stop feedback must not (3 review rounds: each provenance carve-out opened a fail-open the next review found, so enumerate the writers that KEEP it, never the ones that drop it). Tokenise only segments a bounded name regex hits: a file named `body` matched every `--body`.

- **#1329 — a gate that FORCES a turn shape must offer an exit its sibling gates accept, and a reworded `/goal` clause owes three re-pins.** (1) `gates.loopquestion` turns a final `❓ NEEDS YOU` (armed loop, footer I + C > 0) into ASK-AND-CONTINUE, but `stop-check-working-liveness.sh` refuses a `⏳ WORKING` with nothing running, so a dep-wait-only full box ping-ponged between the two (both reviews found it). The exit is a declared `Dispatchable: 0 — <why>` line the /goal evaluator can see; the Stop path has no dispatchable count (`--count-dispatchable` ~20 s vs the 5 s hook). Before shipping a gate that demands a shape, drive the shape it demands through every sibling Stop hook. (2) An ACK-style bypass needs the strict marker shape: a bare `❓` substring let `BOUNCE-ACK: #N ❓` re-ACK forever; match `❓ ASKED:`/`❓ NEEDS YOU:` on a line that is not the ACK, and let an ask exempt only one grace window from its first use (state in `~/.claude/bounce-ack/<cwd-key>.json`, pruned to the live verdicts). (3) Editing a goal clause: `goal-inventory --write`, re-pin the stream golden hashes in `test_goal_variants_998` (deliberate edit), and keep pre-change armed lines recognised for the janitor (`test_mode_removal_1137::TestDeployedGoalsKept` compares against `main`'s registry): keep the added text in one constant (`_ORDER_1329`) and strip it back out in `legacy_goal_line_variants` + `all_goal_line_variants`. Reusing `cmd_slice_quals` in-process (`argparse.Namespace(**flags)` + `redirect_stdout`, catch `SystemExit`) is safe because every flag is read via `getattr`; test it once through the REAL command (patch `_slice_mine_and_handed`/`_dep_wait_map_for`), or a renamed flag silently fails open.

- **#1335 — a phrase gate on the FINAL MESSAGE is built from a transcript corpus, and "already in U" is a cache fact, not a guess (`gates/ownerdep.py` final-message check + `statusbar.owner_court`).** (1) Measure before shipping: stream `~/.claude/projects/*/*.jsonl` of 5+ accounts read-only (`sudo -n`, bounded tail per file, line by line), judge the STOP texts (last assistant text before a genuine prompt, no delivered `❓`) with the REAL gate module copied next to the scanner (`python3 -B`, fresh dir: root-owned `__pycache__` from a previous sudo run blocks the next scp), print the FULL line + matched span, hand-classify. Bare keywords lose (`ručne` ~100 % description, bare `fyzick*` mostly description); every form needs a NEED word or a future presence clause, and `fyzicky` a hands-on verb after it. (2) Most hits are reminders of a question already in U, so the precision lever is the footer cache: own `#N` (bare, `<repo>#N`, `<word> issue N`, a GitHub issue URL; `PR #N`/`krok #N` are none) in label-U or a ping's refs, else U > 0; another project's ref or another session's question (`v relácii <project>`, `X is asking him`, `predloží ti ich X`) is that project's U. Unknown U (no cache, no number list, `stale_since`, > 30 min old) fails OPEN; the cache is looked up from cwd up to its git root only. Every exemption is a hole: each one needs a dasio-shape test that must still block (a done-word scan past the clause let "… keď bude niekto pri PC — krok je automaticky zapísaný" through). (3) A ref regex with an optional `[\w.-]+` qualifier is quadratic on a `-`/`.` run (60 KB: minutes); anchor it after a separator and bound the run. Look back for a name in a fixed 61-char window instead of an optional leading group. (4) Judge the FULL line: a 200-char display cut dropped `#106` and the "elsewhere" clause. (5) A block message must offer an exit the sibling Stop gates accept: label first (questionscope blocks a ❓ naming a ticket not in U), `⏳ WORKING` only when something runs. (6) The bash prefilter is locked as a superset by a test that compiles the hook's `OD_WORDS` and runs it on every positive fixture.


- **#1378 (owner 19.11.2026) — a filing BRAKE counts history with the SAME predicate it judges the live filing by (`gates/filing/worth.py`), and two fresh reviews broke the first cut six ways.** Claude-born = `separate-work` with no `Requested by <owner>/<repo>#N` LINE naming ANOTHER repo. It needs an `Impact:` line and passes only while every `stream:<x>` scope it carries drains (Claude-born created > COMPLETED closed in 72 h blocks; equal and 0/0 pass, the owner-approved "more than" — the lane first built >= from a mis-stated dispatch). Reusable: (1) **a per-invocation count cache must be BUMPED by every pass**, or one command files a whole review round past the brake (a block anywhere refuses the whole command, so the bump never over-counts). (2) **judge EVERY scope label**, never the first: #390 accepts own + foreign labels, so `-l stream:core,stream:david3` dodged a first-label brake; `gh api` filings carry labels as `-f labels[]=…` the parser never reads. (3) **a dismissive-word check matches the LEAD only, and a harm word anywhere keeps the value** ("konzistencia skladu je porušená", "the nightly cleanup job deletes orders" are defects); a placeholder is the WHOLE value `<…>`, and a bare `low`/`minor` lead must not swallow `low-stock`. (4) **a lazy `(.*?)[ \t]*$` and `^\s*` are quadratic** on whitespace runs; the brake scans up to 500 FOREIGN bodies, so use greedy `(.*)$` + strip and `[ \t]*`. (5) **a gate that offers "drop it with one line" needs its Stop-hook sibling to accept that drop** (`stop-check-untracked-work.sh` `DROP_OK`, dismissal group only, #1329). (6) the old `_fake_gh*` stubs answered `created:`/`closed:` with bare ints, which the brake reads as unmeasurable (fail-open) — make shared stubs answer real DRAINING JSON so legacy tests exercise the allow path. Live probe of a gh-reading hook with a temp HOME is unauthenticated; pass `GH_CONFIG_DIR=~/.config/gh`. All gh reads share one `BRAKE_BUDGET_S` deadline (hook timeout 10 s); an honoured `scope-gate-ok` bypass is now audited (`scope-gate-bypasses.log` in `CLI_BYPASS_LOGS`).

- **#1312 — a push gate judges the repo and refs the COMMAND sends (`gates/pushtarget.py`), and EVERY push in it.** The hook runs in the session cwd, but `git -C <wt> push`, `cd <wt> && git push` and `git push origin lane` push something else. `pushtarget.parse` returns one `(dir, srcs, skip)` per `git … push` (cd chain over `&&`/`;`/newline, `cd -P`, global `-C`, every refspec source; a delete exempts only itself); `resolved` falls back to the process cwd when a dir is no work tree (never a silent allow). Four traps both reviews reproduced on the first cut: (1) judging only the FIRST push let `git push origin --delete x && git push origin lane` skip the gate; (2) only the first refspec (`git push origin clean lane`); (3) `shlex` `whitespace_split` swallows newlines, so a push on line 2 fell back to the cwd (`lex.whitespace = " \t\r"` + `\n` in `punctuation_chars`); (4) `pushscope._PUSH_RE` needed every token before `push` to be a flag, so `git -C <dir> push` never reached the gate at all. A bypass marker is read from the PUSHED tip, never the cwd HEAD; pin it with a checkout on X (marker) pushing Y (skip). `gates/pushtest.py` (pre-push-test-check) and `post-push-ci-cleanup.sh`'s inline #1059 parser still resolve their own way: move them onto `pushtarget.resolved`.
- **#1331 — supersession by a verdict needs the FORMAL verdict, and an identity matcher must know every reader's login form.** The REST comment reader gives an App as `<slug>[bot]`, GraphQL as the bare slug, the stream identity is `app/<slug>`: `_is_own_login` missed the `[bot]` form, so no own RFR was ever seen on an App box and every old BOUNCE read as unanswered (odoo-erp 10100). `[bot]` matches only another App form, never a bare login. `classify_gk_comment` still reads a bare `ACCEPT` word as a verdict (for `gk_latest`), so letting ANY ACCEPT retire a BOUNCE failed open on prose ("I can't ACCEPT this yet") and on a shared-identity box; only `gk-state: ACCEPT` or the template heading `## Gatekeeper review verdict: ACCEPT` supersedes. Replay a live thread through `gk_watch_issue(N, repo_slug=…, self_login=…, rate_guard=False)` before trusting a fixture.

- **#1343 — a prose Stop check that needs per-line logic goes in a `gates/` module called ONCE behind a bash grep pre-screen, never a bash per-line loop (`gates/utctime.py`, raw UTC times to the owner).** The first cut stripped brackets per matching line in bash (`[[ =~ ]]` + `${s/…/ }`): 3000 exempt lines took ~14 s against the 15 s hook limit, 20k `(x)` 116 s. Now: grep pre-screen on `MSG_MENTION` (must stay a SUPERSET of the python regexes — `[[:space:]]` misses a no-break space that python `\s` matches, so it uses `.{0,4}`), then `python3 -P -m gates.utctime` (rc 2 block, other rc fail-open like navody/handover), linear regexes + a bounded bracket-pass count. Review traps: `UTC+1` is LOCAL time (exclude `+` after the zone, keep `UTC+0`); strip URLs first (query `since=…Z`); a bare `Z` only glued to the time (`7:30 Z Košíc`); bypass read from `MSG_MENTION` with a non-placeholder reason, logged through `gates.audit` + registered in `CLI_BYPASS_LOGS` (a private log is invisible to `count_cli_bypasses`).

- **#1342 — "other work than the asked ticket" needs the bucket's NUMBERS, not a superset.** `gates.loopquestion` subtracts the asked ticket (at most one) only when it is in `open_numbers` (I, written by `cli_ticket_route.record` on both footer paths) or `done_numbers` (C). The first cut used `question_cover_rows`, which holds EVERY counted row (W, skip, other roles' tickets), so a question naming a parked ticket lowered I (review 🟡). A cache field a Stop gate reads must mean exactly the count it adjusts; a cache written before the field exists subtracts nothing, and any odd shape or read error falls back to the full count (`try/except` + log), never a traceback in the hook.
- **#1345 — a nag branch in a Stop gate needs memory and must read `background_tasks`.** The #1329 repeat-ACK block fired on EVERY stop of a working session (david3 17.11.: each peer message and task notification re-blocked while two rework lanes ran). Now a running background task skips only the repeat branch, and each `N:verdict` blocks at most once per grace window (`block:<key>` in the same bounce-ack state). The prune strips the `ask:`/`block:` prefixes before matching live verdicts. Any gate that re-blocks the same condition must answer two questions: what stops it repeating every wake, and what in-flight work counts as progress. **#1354 follow-up:** the ACK itself must carry. The gate counted only THIS message's `BOUNCE-ACK` lines, so with 4 overdue bounces every stop had to re-ACK all four (david3: 339 blocks, the session ACKed a subset each time and was blocked for the rest). A key already in the ack state now joins the repeat path instead of `overdue`; only a never-ACKed bounce blocks every turn. Part 2: `cli_bounce_unhandled` counted only a later RFR as an answer, while the block text names `Anchors-confirmed:`/`LANE-*` as the exit; a self-authored line of that shape after the verdict now marks it handled for the Stop gate (the label gate still waits for the RFR). A gate's message and its derivation must name the same exits.
- **#1353 — to stop a gate scanning file CONTENT, REMOVE only what is provably safe; never extract the "real" part (`gates/commitmsg.py`, refs for the design commit gate).** Two review rounds broke a positive "extract the commit message" parser (shlex + `_capture_heredocs` + `split_top_level`) with ~11 under-checks: a quoted `cat <<EOF` line inside `-m`, a `# <<x` comment, `git -c k=v commit`, a `\`-newline continuation (shlex glues `\n-m`), `--tr`/`--me` abbreviations, `-F /dev/stdin` (reads the HOOK's consumed stdin), a msgfile rewritten as `./m.txt`/`$P.txt`/`git log --output=`. Each parser disagrees with bash somewhere, and each disagreement DROPPED a ref. A third round broke the remaining ENUMERATED checks too (a respelt `-F docs/x.m''d`, `cat docs/*.md > m`, `sh s.s''h`, an unquoted `<<EOF` body running `$(g''it commit …)`, a writer into `.git/MERGE_MSG` or `.git/hooks/`). Now `scan_text` = the whole command minus a heredoc body only when its start line is, in full, a top-level `[cd D &&] cat >[>] F <<'W'` (QUOTED delimiter; own quote/comment/continuation scanner, stop at any other `<<`), F has no `.git*`/`.husky`/`hooks` component (also after realpath), EVERY other top-level segment is `cd`, `git add|rm|status` or a `git commit` whose ARGS are whitelisted too (message / `-aqsvn` / `--allow-empty` / `--no-verify`; round 4 wrote `.git/MERGE_MSG` from a "safe" `git show :m >` and `git diff --output=`), no unquoted redirect token (shlex `punctuation_chars`), and no `$` but `$(cat <<`, backtick, `<` or backslash (`\ #` faked a comment); at most 50 bodies, 20 `cd` targets. `-F` files on disk are only ADDED (a stale read can only over-check). Replay every review probe through the new function (`refs(new) ⊇ refs(old)` minus the intended drops) before shipping; probes and fixtures need a real `git commit` at a statement boundary or the hook exits before the refs are read.

- **#1379 — `gates/ownerlang.py` (the owner-language Stop gate): its lessons are in `internals-hooks.md` (grep "#1379").** It reads machine-prompt prefixes from the stdlib leaf `machine_prompts.py` and the turn text via the public `gates.handover.entry_text`; it must never import `watchdog`.

- **#1333 — a technology gate (`gates/housestack.py`) judges what is NEW, where, and by STATE, never by command text.** (1) Only a framework FAMILY no other `package.json` of the git repo carries: a blanket "react = block" would have wedged odoo-erp's existing Expo `frontline/` monorepo fleet-wide (review 🔴). (2) Only where the CENTRAL registry says so: `cli_stack_scope.stack_for` asks git (`rev-parse --git-common-dir`, so a worktree resolves via its main checkout), maps origin name / path to the `projects-registry.json` row, a non-git path by longest prefix, an out-of-repo path through the session cwd; unknown = `house`; the injector honours the same field (`REGISTRY_SCOPED_TOPICS`). (3) A PreToolUse Bash parser of `npm`/`npx` commands was bypassed a dozen ways in two review rounds (`--prefix`, `-C`, `# x`, subshells, `npm pkg set`, `jq > package.json`): the #1220 lesson again. Write/Edit is judged by CONTENT; after Bash, `gates/housestate.py` (PostToolUse) compares the package.json files changed against the merge-base with `origin/HEAD` (else `@{upstream}`, else HEAD: a commit in the same call must not hide a framework) with that baseline (`cat-file --batch`, read only when a changed file names a framework) and exits 2 for a new family; it is wired on PostToolUseFailure too. A git failure under a `.git` fails open; only a cwd with no `.git` above gets a shallow scan, which skips every subdir that is its own checkout (round 5 🔴: dev1's non-git `~/devel` holds sveltekit / astro repos). One marker per technology. Trigger regex trap: two unanchored lookaheads under `re.search` are O(n²) (3.4 s on a 100 KB command); prefix `(?s)\A` and lock the timing.
- **#1396 — `gates/decisions.py` (epic-family ROZHODNUTÉ collector + `Decisions-checked:` gate, inside `_handoff_epic_preflight`).** GitHub search returns at most 1000 hits with rc 0 and `incomplete_results: false`: read `.total_count` and treat `total > read` or `>= 1000` as an error. Gate EVERY parent ref (a decoy first ref evaded), require the marker to name a decision, date markers by creation. `[ \t]*:?\**[ \t]*` is quadratic under `.match`; use one class `[ \t*:]*`.

- **#1422 — `gates/mcpaccess.py` (failed MCP machine access → owner question): MCP tool OUTPUT is not an access verdict.** A successful `mcp__fleet__Shell` returns the remote command's stdout, which often says "Connection refused" / `503` / `httpx.ConnectError` about a service ON a reachable machine. Count only a `PostToolUseFailure` (Claude Code sends real MCP errors there, with an `error` field; the `isError` branch was dead) or, on a successful call naming `tool_input.machine`, the gateway's OWN phrase (`unreachable through the gateway` / `upstream_unreachable`). Scope by an explicit machine-server list (`fleet`, `remoteos*`, `win-*`, `linux-*`), never "every mcp server except …" (github 503 counted). Per-session state written by parallel PostToolUse hooks needs `flock` + `mkstemp` (8 parallel failures kept 7 with a shared `.tmp`). A server that failed at session start offers no tools, so no hook can see it: the rule text carries that case. A subprocess hook test must set its own `HOME` or `test_hook_runner_env_lock_1046` fails push Pass A.
