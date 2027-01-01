#!/usr/bin/env bash
set -euo pipefail
# The hook's own start: the #1250 Spec-trace read below measures its budget from it.
_QQ_T0="${EPOCHREALTIME:-}"

# Hook: Stop — HARD gate on the SHAPE of every ❓ question turn.
#
# The owner reads the final question block in the terminal, often on a phone,
# after hours in other projects. Four live failures this gate kills
# (user, 2026-07-05 + 2026-07-25 + 2026-08-24, after the block-delivery fix):
#   1. NO ÚVOD — a question block with no briefing ("Po zmazaní hneď overím…"
#      — deleting WHAT? which project? why?). The reader is on a phone with
#      ZERO terminal context; user-questions-slovak.md mandates the briefing,
#      sessions kept skipping it → enforce the template line.
#   2. MULTI-QUESTION PILE — one ping carrying several decisions ("Odpovedz
#      na ktorékoľvek z 3 … (1) … (2) … (3) …"). Unanswerable: the
#      answer lands in the session as ONE prompt and nobody knows which sub-question it answers. ONE ping = ONE decision;
#      ask the NEXT question after the first answer arrives.
#   3. HISTORY ALLUSION (#45) — a still-unanswered question, after an
#      intervening conversation, referenced by allusion ("pýtal som sa skôr",
#      "jediné otvorené rozhodnutie je X") instead of restated in full. This is
#      DIFFERENT from the VERBATIM-repeat re-poke bypass below (no user input
#      since the last ask) — anything reaching Check 5 already failed that
#      bypass, so it is either a genuinely new ask or a lazy reference to an
#      old one; user-questions-slovak.md mandates the full block either way.
#   4. CLIENT-POSTING WITHOUT A NAMED THREAD (#650) — a ❓ approval ping to
#      SEND/APPROVE a client Discuss message (incl. a reply into an EXISTING
#      thread, and a closing/handover message) that names its target only by a
#      GENERIC description ("výrobné vlákno"), never the exact quoted thread
#      name. The owner reads the ping on their phone and cannot tell WHICH
#      thread it goes to (montalu1 2026-08-24: "napriek pokynu … to tu znova
#      nie je!!!"). The prose rule (skills/odoo-client-messaging/handover-
#      compose.md #632, of the #596/#609/#628 tool-call-gate family) failed
#      AGAIN; Check 6 escalates it to the CHAT surface — the block validated
#      here IS the phone ping, so the name is checked exactly where it must
#      appear. Only fires on a client-posting INTENT (a send/reply verb
#      adjacent to a Discuss/thread token, or a closing/handover phrase) with
#      NO thread name — an ordinary question never trips it.
#
# Required shape of the delivered block (user-questions-slovak.md):
#   **Otázka — projekt <meno> (<čo projekt robí>):** <čo sa deje — 2–4 vety>
#   • <možnosť A> (odporúčam) — <dôsledok>
#   • <možnosť B> — <dôsledok>
#   ❓ NEEDS YOU: <jedno jasné rozhodnutie>
#
# The gate inspects EXACTLY what the pending hook will deliver (same block
# extraction: contiguous paragraph ending at the marker; a bare short marker
# pulls in the one paragraph above). HARD-blocks via {"decision":"block"}
# with a per-session retry cap so it can never loop forever.
#
# #292 — every `grep -q`/`grep -m1` decision below reads from a HERE-STRING
# (`<<<"$var"`), never from a `printf … | grep -q` PIPE. `grep -q` exits at
# its FIRST match without draining the rest of stdin; if it is fed by a pipe,
# the still-writing `printf` can take SIGPIPE, and `set -o pipefail` then
# reports the WRITER's 141 as the whole pipeline's exit status — flipping a
# genuine match into an apparent "no match" (the exact `stop-check-prose-
# violations.sh` mechanism #190/#194 already fixed once, reproduced live
# here: `test_verbatim_repeat_of_the_same_blocked_question_still_passes`
# flaking under full-suite load, 1-in-500-to-8000 CPU-saturated runs, rc=141
# captured directly). A here-string has no live WRITER PROCESS the reader
# can SIGPIPE — bash materializes it as a temp file on older builds, or an
# already-fully-written anonymous pipe under capacity on bash 5.1+; either
# way the whole document exists before the reader's first read, so the race
# cannot exist structurally, regardless of which check fires early. The
# ONE exception is the BLOCK-extraction `awk` below (the paragraph-pull that
# builds `$BLOCK` itself): its only `exit` calls live inside `END { … }`,
# which by definition never runs until awk has already consumed all of
# stdin — genuinely safe, left as a pipe on purpose (`tests/
# test_question_gate_pipeline_race.py` locks this distinction explicitly).

command -v jq &>/dev/null || exit 0

INPUT=$(cat 2>/dev/null || echo "")
MSG=$(echo "$INPUT" | jq -r '.last_assistant_message // empty' 2>/dev/null || echo "")
SID=$(echo "$INPUT" | jq -r '.session_id // "unknown"' 2>/dev/null || echo "unknown")
SID=$(printf '%s' "$SID" | tr -cd 'A-Za-z0-9._-')
[ -z "$SID" ] && SID="unknown"
[ -z "$MSG" ] && exit 0

# #1250: question-to-footer.sh (a PARALLEL Stop hook) waits while this
# marker exists before it reads RETRY_FILE, so a block decided after its 3 s
# settle (the synchronous Spec-trace read below, a slow #1027 read) still keeps
# the rejected draft out of the footer. Held from here until the hook exits;
# a hook killed at its timeout leaves one the other hook ignores by age.
_PENDING_QQ="/tmp/airuleset-question-quality-pending-${SID}"
if [ "$SID" != "unknown" ] && [[ "$MSG" == *❓* ]] && [ ! -L "$_PENDING_QQ" ] \
        && { : > "$_PENDING_QQ"; } 2>/dev/null; then
    trap 'rm -f "$_PENDING_QQ" 2>/dev/null' EXIT
fi

# _qhash for the delivery-log fingerprint of a refused repeat (#740,
# hooks/lib-qhash.sh). Diagnostic-only: every use is guarded with `type _qhash`, so a
# missing lib degrades the log's qhash to empty, never the Stop decision.
_LIB_QHASH="$(cd "$(dirname "${BASH_SOURCE[0]}")" 2>/dev/null && pwd)/lib-qhash.sh"
# shellcheck source=hooks/lib-qhash.sh
[ -r "$_LIB_QHASH" ] && . "$_LIB_QHASH"

# Durable trace of a BLOCKED repeat-asked-question (#740) into the SAME
# notify-delivery.log the pending hook writes — a suppressed ping and a blocked
# repeat for the SAME question then share a qhash and line up. Guarded so a
# read-only $HOME can never turn logging into a failed Stop decision.
_delivery_log_blocked_repeat() {
    local log stamp qh size
    qh="${1:-}"
    log="$HOME/.claude/notify-delivery.log"
    mkdir -p "$(dirname "$log")" 2>/dev/null || true
    # #740 review 🔵c — mirror _pending_log's 512000-byte rotation on the SAME
    # file so a blocked-repeat storm can never grow it unbounded.
    size=$(stat -c %s "$log" 2>/dev/null || echo 0)
    case "$size" in ''|*[!0-9]*) size=0 ;; esac
    [ "$size" -gt 512000 ] && mv -f "$log" "$log.1" 2>/dev/null || true
    stamp=$(date -Iseconds 2>/dev/null || echo '?')
    { printf '%s blocked kind=question-quality reason=repeat-asked-question key=%s qhash=%s\n' \
        "$stamp" "$SID" "$qh" >>"$log"; } 2>/dev/null || true
    return 0
}

# The /goal ARM question is a MACHINE question — the api-watchdog auto-arm
# types the printed /goal itself and the Discord ping is suppressed for it, so
# the away-user Slovak template has no audience here. Enforcing it looped the
# Stop hook and killed the gk session (2026-07-20). 'ž' via ALTERNATION, never
# a bracket class (grep splits multibyte chars inside []).
if grep -qiE '❓.*(vlož|vloz|pastni|paste).*/goal' <<<"$MSG"; then
    exit 0
fi

RETRY_FILE="/tmp/airuleset-question-quality-block-${SID}"
RETRIES=$(cat "$RETRY_FILE" 2>/dev/null || echo 0)
MAX_RETRIES=3

LAST_LINE=$(printf '%s\n' "$MSG" | grep -vE '^[[:space:]]*$' | tail -1 || true)
ASKED_RX='❓[[:space:]]*\**[[:space:]]*ASKED[[:space:]]*\**[[:space:]]*:'
# #1461: a report that names `❓ ASKED:` in a code span asks nothing.
# question_footer.py reads the marker from the same text, line for line.
MARK_MSG=$(sed -E 's/`[^`]*`//g' <<<"$MSG")

# #1531: the owner answers in the chat, also when he is at the terminal and in any
# message, not only a question (gates.answerplace; the words below only save a start).
# It counts its own refusals; the touched file only tells question_footer.py about the block.
if grep -qiE 'ti(c?)ket|issue|github|#[0-9]' <<<"$MSG"; then
    _AP_RC=0
    env PYTHONPATH="$(dirname "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)")${PYTHONPATH:+:$PYTHONPATH}" \
        python3 -P -m gates.answerplace "/tmp/airuleset-answer-place-${SID}" <<<"$INPUT" || _AP_RC=$?
    if [ "$_AP_RC" -eq 2 ]; then
        echo "$RETRIES" > "$RETRY_FILE"
        exit 2
    fi
fi

# Which line is the ❓ marker? As in question_footer.py:
# an ❓ ASKED body line first, else a ❓ starting the last non-blank line.
# MARKER_RAW = the marker line's content (as question_footer.py takes it) — used for the verbatim-repeat bypass below.
N=""
MARKER_RAW=""
if grep -qiE "$ASKED_RX" <<<"$MARK_MSG"; then
    N=$(printf '%s\n' "$MARK_MSG" | grep -inE "$ASKED_RX" | tail -1 | cut -d: -f1)
    MARKER_RAW=$(sed -n "${N}p" <<<"$MSG" \
        | sed -E 's/.*❓[[:space:]]*\**[[:space:]]*ASKED[[:space:]]*\**[[:space:]]*:[[:space:]]*//I')
elif grep -qE '^[[:space:]]*[*_>~#-]*[[:space:]]*❓' <<<"$LAST_LINE"; then
    N=$(printf '%s\n' "$MSG" | grep -nvE '^[[:space:]]*$' | tail -1 | cut -d: -f1)
    MARKER_RAW=$(printf '%s' "$LAST_LINE" | sed -E 's/.*❓[[:space:]]*//')
fi
if [ -z "$N" ]; then
    rm -f "$RETRY_FILE" 2>/dev/null || true
    # #1307 — a turn that wrote an OWNER DEPENDENCY into a ticket must ask it
    # (gates.ownerdep reads this turn's tool calls). Prefilter on the transcript
    # tail (process substitution, #1180 shape); rc 2 = block, any other rc =
    # infra hiccup → fail OPEN. Retry cap: after 3 blocks the same debt passes
    # (never a wedge) until a clean evaluation resets the counter.
    OD_TP=$(echo "$INPUT" | jq -r '.transcript_path // empty' 2>/dev/null || echo "")
    OD_RETRY="/tmp/airuleset-owner-dep-block-${SID}"
    OD_N=$(cat "$OD_RETRY" 2>/dev/null || echo 0)
    case "$OD_N" in ''|*[!0-9]*) OD_N=0 ;; esac
    # #1335: the FINAL message is judged too (an owner / person-at-a-machine
    # step), so its own words open the gate even when the transcript has none.
    OD_WORDS='next|alš|ALŠ|owner|zby(n[^e]|[^n])|zbynek([^d]|$)|your|potrebuj|tvoj|teba|tebe|vlastn|niekto|fyzick|mus|treba|stoj|someone|somebody|person|physical|manual|on.site|hands|bud|you|technik|miest|human'
    if { [ -n "$OD_TP" ] && [ -f "$OD_TP" ] \
            && LC_ALL=C grep -qiE "$OD_WORDS|body-file|body=@" <(tail -c 4000000 "$OD_TP" 2>/dev/null); } \
            || LC_ALL=C grep -qiE "$OD_WORDS" <<<"$MSG"; then
        _OD_ROOT="$(dirname "$(cd "$(dirname "${BASH_SOURCE[0]}")" 2>/dev/null && pwd)")"
        _OD_RC=0
        env PYTHONPATH="${_OD_ROOT}${PYTHONPATH:+:$PYTHONPATH}" \
            python3 -P -m gates.ownerdep <<<"$INPUT" || _OD_RC=$?
        if [ "$_OD_RC" -eq 2 ]; then
            [ "$OD_N" -ge 3 ] && exit 0
            echo "$((OD_N+1))" > "$OD_RETRY"
            exit 2
        fi
    fi
    rm -f "$OD_RETRY" 2>/dev/null || true
    exit 0                       # not a question turn — nothing to gate
fi

# --- #1007 (miva1 ×5, 2026-09-12): live-lane NEEDS YOU + degenerate decision --
# Both run BEFORE the #740 verbatim-repeat bypass below, on purpose: that bypass
# exits 0 for a bare `❓ NEEDS YOU:` line matching LASTQF regardless of live
# lanes or decision quality — which is exactly what waved the miva1 spam through.
#
# (A) A turn ending on `❓ NEEDS YOU:` while the harness lists a RUNNING
# background lane is a state lie — `❓ NEEDS YOU` means "I stopped, nothing else
# workable", which a running agent contradicts; the correct form is
# ASK-AND-CONTINUE (`❓ ASKED` + `⏳ WORKING`). background_tasks is read EXACTLY
# as stop-check-working-liveness.sh reads it (#120): the KEY may be absent on an
# older harness (nothing to check → skip), and only a status=="running" entry
# counts (the list holds only in-flight tasks; a lingering completed entry is not
# a live lane). Keys on the LAST non-blank line being a NEEDS YOU marker, so an
# ASK-AND-CONTINUE turn (ends on `⏳ WORKING`) is never touched.
NEEDS_YOU_RX='❓[[:space:]]*\**[[:space:]]*NEEDS[[:space:]]+YOU[[:space:]]*\**[[:space:]]*:'
if grep -qiE "$NEEDS_YOU_RX" <<<"$LAST_LINE" && [ "$RETRIES" -lt "$MAX_RETRIES" ]; then
    if [ "$(echo "$INPUT" | jq -r 'has("background_tasks")' 2>/dev/null || echo false)" = "true" ]; then
        RUNNING_BT=$(echo "$INPUT" | jq -r \
            '[.background_tasks[]? | select(.status == "running")] | length' \
            2>/dev/null || echo 0)
        [ -n "$RUNNING_BT" ] || RUNNING_BT=0
        if [ "$RUNNING_BT" -gt 0 ] 2>/dev/null; then
            echo "$((RETRIES+1))" > "$RETRY_FILE"
            printf '%s\n' "Tvoj ťah končí na \`❓ NEEDS YOU:\`, ale harness eviduje ${RUNNING_BT} bežiacu(e) background lane/agenta — \`❓ NEEDS YOU\` znamená „zastavil som sa, nič iné sa nedá robiť\", čo pri živých agentoch NEPLATÍ. Použi ASK-AND-CONTINUE: otázku napíš ako \`❓ ASKED: <otázka>\` v TELE správy (celý \`**Otázka — projekt …:**\` blok) a ťah ukonči POSLEDNÝM riadkom \`⏳ WORKING: <čo pokračuje>\`. Otázku polož RAZ; ďalej ju nesie footer U N + label needs-answer (#1007)." >&2
            exit 2
        fi
    fi
    # #1329: NEEDS YOU inside an ARMED /goal loop while the footer I > 0 ends
    # the loop with work left (david3: 28 dispatchable) — gates.loopquestion,
    # cache + pane read only, fail-open.
    _LQ_RC=0
    env PYTHONPATH="$(dirname "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)")${PYTHONPATH:+:$PYTHONPATH}" \
        python3 -P -m gates.loopquestion <<<"$INPUT" || _LQ_RC=$?
    if [ "$_LQ_RC" -eq 2 ]; then
        echo "$((RETRIES+1))" > "$RETRY_FILE"
        exit 2
    fi
fi

# (C) The ❓ marker must NAME the decision — enforced INSIDE the #740 bare
# re-poke bypass below (the ONE place a bare marker reaches an exit-0 PASS): a
# first-time bare marker with no briefing is already blocked by Check 1, so
# gating it here too would only change that block's shape (stdout→exit 2) and
# regress test_question_gate_pipeline_race; the degenerate `voľba 1/2/3?` line
# only slips through as a bare RE-POKE, which is exactly the miva1 case.

# VERBATIM REPEAT of the already-delivered question → PASS without shape
# checks. A /goal re-poke while still blocked replies with EXACTLY the one
# previous ❓ line (message-status-marker.md) — the device path dedups it, and
# re-gating it on shape would force a rewrite = the block→rewrite→ping churn
# this whole pipeline exists to kill (camera-box chat wall, 2026-07-05).
# LASTQ holds the delivered question's dedup key (same derivation as the
# pending hook's strip_md + codepoint cap).
# A question the owner wrote after is no repeat, also when it was stored late (gates.askedagain).
LASTQF="/tmp/claude-discord-lastq-${SID}"
LASTQ_OLD=0
if [ -n "$MARKER_RAW" ] && [ -f "$LASTQF" ]; then
    env PYTHONPATH="$(dirname "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)")${PYTHONPATH:+:$PYTHONPATH}" \
        python3 -P -m gates.askedagain "$LASTQF" <<<"$INPUT" 2>/dev/null || LASTQ_OLD=1
fi
if [ -n "$MARKER_RAW" ]; then
    if [ "$LASTQ_OLD" = 1 ]; then
        KEYLINE=$(printf '%s' "$MARKER_RAW" \
            | sed -E 's/\*\*//g' \
            | sed -E 's/^[[:space:]]*(NEEDS[[:space:]]+YOU|Question|DONE)[[:space:]]*:?[[:space:]]*//I' \
            | sed -E 's/^[[:space:]]+//; s/[[:space:]]+$//' \
            | jq -Rrs 'rtrimstr("\n") | .[0:1500]')
        if [ -n "$KEYLINE" ] && [ "$(cat "$LASTQF" 2>/dev/null)" = "$KEYLINE" ]; then
            # KEYLINE matches the already-delivered, still-unanswered question.
            # #740 recidíva (miva1 re-emitted ONE question 27x in 8 h): a
            # delivered question is carried by the footer U N + the needs-answer
            # label — it is NOT re-typed into the chat every wake. Split the
            # match by SHAPE:
            #   * BARE BLOCKED re-poke — the ONLY ❓ marker is a trailing
            #     `❓ NEEDS YOU:` line (no `❓ ASKED:`, no `**Otázka — projekt`
            #     block, no `⏳`/`✅` STATUS marker): the ONE re-emission still
            #     allowed, because /goal stop-condition (A) needs the marker as
            #     the turn's last line to hold a genuinely BLOCKED loop -> exit 0
            #     (#740). ACCEPTED RESIDUAL (#740 review 🟡6/🔵a): the design's
            #     ABSENCE-based marker-only test also lets a PARAPHRASED prose
            #     preamble + a bare `❓ NEEDS YOU: K` line through (exit 0), and an
            #     incidental ✅/⏳ in PROSE (a status word mid-sentence) is NOT a
            #     status marker — only a ✅/⏳ that STARTS a line is. The
            #     `**Otázka` block and the `⏳ WORKING`/`✅ DONE` status-marker shapes are
            #     the ones caught; a chatty prose bare-repoke is not (doctrine
            #     says "the bare line and NOTHING else" — that residual is prose,
            #     enforced by prose, not this gate).
            #   * ANY OTHER shape (a `❓ ASKED:` line, the full block, or the
            #     matching marker alongside a `⏳ WORKING`/`✅ DONE` status marker) -> BLOCK (exit
            #     2): re-emitting an already-delivered question is pure noise the
            #     owner already has. This runs BEFORE the present-user bypass
            #     below, so the repeat-block applies REGARDLESS of presence (the
            #     owner sees the chat spam in the webterm even when present); only
            #     the shape checks below stay presence-aware.
            # PRECEDENCE RESIDUAL (#740 review 🔵f): a malformed two-marker turn
            # `❓ ASKED: <new>` + trailing `❓ NEEDS YOU: K` resolves MARKER_RAW to
            # the ASKED line (a NEW question), so a K repeat can slip past this
            # match — accepted: the two-marker shape is already banned by
            # message-status-marker.md, and MARKER_RAW taking the ASKED line means
            # the NEW ASKED question is shape-checked normally below.
            # EMPTY-MARKER PARITY (#740 review 🔵g): the pending hook falls back
            # key=$payload for an empty marker; this gate requires a NON-empty
            # KEYLINE (the `[ -n "$KEYLINE" ]` guard above), so an empty marker is
            # simply NOT detected as a repeat here — a non-detection (fall through
            # to shape checks), never a false block.
            IS_BARE_REPOKE=1
            # #740 review 🔵b — alternation, NOT bracket classes: under LC_ALL=C
            # a `[áa]`/`[—–-]` class splits the multibyte char into raw bytes and
            # silently stops matching (this file's line ~107 convention + the awk
            # at ~215 already use `(á|a)`/`(—|–|-)`); LC_ALL=C.UTF-8 forced.
            if grep -qiE "$ASKED_RX" <<<"$MARK_MSG"; then IS_BARE_REPOKE=0; fi
            if LC_ALL=C.UTF-8 grep -qiE 'Ot(á|a)zka[[:space:]]*(—|–|-)[[:space:]]*projekt' <<<"$MSG"; then IS_BARE_REPOKE=0; fi
            # #740 review 🔵a — match the STATUS-MARKER KEYWORD (`⏳ WORKING`,
            # `✅ DONE` / `✅ Work Complete`), NOT a bare ✅/⏳ char: a bare
            # `grep -qF '✅'` blocked on an incidental prose ✅ ("✅ merged #5"
            # above a bare re-poke), and even a line-start ✅ anchor would still
            # trip that exact line (it starts with ✅) — keying on the DONE /
            # WORKING keyword is what lets a prose checkmark line pass as bare
            # while a real terminal status marker still counts as non-bare.
            if grep -qiE '⏳[[:space:]]*WORKING' <<<"$MSG"; then IS_BARE_REPOKE=0; fi
            if grep -qiE '✅[[:space:]]*(DONE|Work[[:space:]]+Complete)' <<<"$MSG"; then IS_BARE_REPOKE=0; fi
            if [ "$IS_BARE_REPOKE" = 1 ]; then
                # #1007 (C) — even the ONE allowed bare re-poke must NAME the
                # decision. KEYLINE (derived above, minus the NEEDS YOU: prefix)
                # is the decision text; a line < 25 codepoints, or one that
                # STARTS with a bare voľba/option/choice/<digit>, names nothing —
                # the footer U N carries the ticket, so `voľba 1/2/3?` is refused
                # (the miva1 spam line). Rolling pushback like the repeat-block.
                _DEC_LEN=$(printf '%s' "$KEYLINE" | jq -Rrs 'rtrimstr("\n") | length' 2>/dev/null || echo 0)
                [ -n "$_DEC_LEN" ] || _DEC_LEN=0
                _DEGEN=0
                if [ "$_DEC_LEN" -lt 25 ] 2>/dev/null; then _DEGEN=1; fi
                # #1007 review 🟡: the digit arm matches ONLY a bare numeric
                # enumeration ("1/2/3?", "1 / 2 / 3"), never a decision that
                # merely STARTS with a digit but names it ("3 verzie … ktorú
                # nasadiť?", "2FA chceš zapnúť?"). `-` last in the class = literal.
                if LC_ALL=C.UTF-8 grep -qiE '^(voľba|volba|option|choice)\b|^[0-9][0-9[:space:]/.,)?-]*$' <<<"$KEYLINE"; then _DEGEN=1; fi
                if [ "$_DEGEN" = 1 ]; then
                    if [ "$RETRIES" -lt "$MAX_RETRIES" ]; then
                        echo "$((RETRIES+1))" > "$RETRY_FILE"
                        printf '%s\n' "Riadok \`❓ NEEDS YOU: ${KEYLINE}\` nepomenúva rozhodnutie — „${KEYLINE}\" sa nedá prečítať samostatne. Footer U N nesie ticket, NIE samotný riadok, tak napíš rozhodnutie zrozumiteľne bez kontextu (≥ 25 znakov, nie holé „voľba 1/2/3\"): napr. \`❓ NEEDS YOU: schváliš nasadenie verzie X na PROD?\`. Ak je to výber z možností, pomenuj ČOHO sa výber týka (#1007)." >&2
                        exit 2
                    fi
                    rm -f "$RETRY_FILE" 2>/dev/null || true
                    exit 0
                fi
                rm -f "$RETRY_FILE" 2>/dev/null || true
                exit 0
            fi
            # Non-bare repeat of an already-delivered question -> BLOCK. #740
            # review 🟡2: this reuses the shape-check RETRY_FILE/MAX_RETRIES, but
            # its cap behaviour DELIBERATELY DIFFERS. The shape path leaves the
            # counter AT the cap (so it blocks 3x then passes FOREVER until a
            # clean turn clears it); the repeat path CLEARS the counter at the cap
            # and lets that one through -> the NEXT repeat re-blocks. That is
            # intentional ROLLING pushback ([2,2,2,0,2,2,…]): the owner priority
            # is "no repeats", so a stubborn re-emitting session must KEEP getting
            # pushed back until it stops, not be waved through after 3 tries. The
            # per-cap single pass-through is only the anti-wedge safety valve so a
            # Stop hook can never loop forever within one cap window.
            if [ "$RETRIES" -lt "$MAX_RETRIES" ]; then
                echo "$((RETRIES+1))" > "$RETRY_FILE"
                QH=""
                if type _qhash >/dev/null 2>&1; then QH=$(_qhash "$KEYLINE"); fi
                _delivery_log_blocked_repeat "$QH"
                printf '%s\n' "Otázka už bola doručená a je nezodpovedaná (qhash ${QH:-?}) — nesie ju footer U N + label needs-answer, takže ju NEOPAKUJ. Zmaž riadok \`❓ ASKED:\` / celý \`**Otázka — projekt …**\` blok a ukonči ťah len \`⏳ WORKING\` / \`✅ DONE\` podľa reálneho stavu ostatnej práce. Ak je to NOVÁ otázka k INÉMU ticketu, marker riadok musí byť ODLIŠNÝ — uveď #N v texte otázky, inak byte-match s predošlou otázkou vyzerá ako opakovanie. Ak si NAOZAJ blokovaný (nič iné nie je workable), napíš IBA holý riadok \`❓ NEEDS YOU: ${KEYLINE}\` a nič iné (#740). Starší blok vypíše \`python3 ~/devel/airuleset/airuleset.py question-block\` — nikdy nečítaj vlastný transkript (#1224)." >&2
                exit 2
            fi
            # Retry cap reached — CLEAR the counter and let this one through, but
            # the reset means the NEXT repeat re-blocks (deliberate rolling
            # pushback, above), unlike the shape path which leaves the counter at
            # the cap and passes forever.
            rm -f "$RETRY_FILE" 2>/dev/null || true
            exit 0
        fi
    fi
fi

# #878 — semantic same-question key: a reworded full block / ❓ ASKED for the
# SAME #N set is a repeat even if the prose differs. Fires ONLY when LASTQF
# exists (a delivered unanswered question) AND the turn is a full-block /
# ❓ ASKED shape (not a bare re-poke — those pass at the byte-match above).
LASTQ_REFS="/tmp/claude-lastq-refs-${SID}"
if [ -n "$MARKER_RAW" ] && [ "$LASTQ_OLD" = 1 ]; then
    # 🟡4: capture the full owner/repo#N token when present so odoo-erp#356
    # and bare #356 do NOT conflate to the same key.
    ASKED_REFS=$(printf '%s' "$MARKER_RAW" | { grep -oE '(([A-Za-z0-9_.-]+/)?[A-Za-z0-9_.-]+)?#[0-9]{1,5}\b' || true; } | sort -u | tr '\n' ' ' | sed 's/ $//')
    if [ -n "$ASKED_REFS" ] && [ -f "$LASTQ_REFS" ]; then
        STORED_REFS=$(cat "$LASTQ_REFS" 2>/dev/null || echo "")
        if [ -n "$STORED_REFS" ] && [ "$ASKED_REFS" = "$STORED_REFS" ]; then
            IS_FULL_OR_ASKED=0
            if grep -qiE "$ASKED_RX" <<<"$MARK_MSG"; then IS_FULL_OR_ASKED=1; fi
            if LC_ALL=C.UTF-8 grep -qiE 'Ot(á|a)zka[[:space:]]*(—|–|-)[[:space:]]*projekt' <<<"$MSG"; then IS_FULL_OR_ASKED=1; fi
            if [ "$IS_FULL_OR_ASKED" = 1 ]; then
                if [ "$RETRIES" -lt "$MAX_RETRIES" ]; then
                    echo "$((RETRIES+1))" > "$RETRY_FILE"
                    QH=""
                    if type _qhash >/dev/null 2>&1; then QH=$(_qhash "$MARKER_RAW"); fi
                    _delivery_log_blocked_repeat "$QH"
                    printf '%s\n' "Otázka k rovnakým ticketom (#N sada: ${ASKED_REFS}) už bola doručená a je nezodpovedaná (qhash ${QH:-?}) — nesie ju footer U N + label needs-answer. Preformulovaný blok je stále tá istá otázka. Zmaž riadok \`❓ ASKED:\` / celý \`**Otázka — projekt …**\` blok a ukonči ťah len \`⏳ WORKING\` / \`✅ DONE\` podľa reálneho stavu ostatnej práce. Ak je to SKUTOČNE NOVÁ (druhá) otázka k tomu istému ticketu, ponechaj label \`needs-answer\` + napíš novú otázku ako \`gh issue comment <N>\` a doruč ju až po zodpovedaní prvej; teraz ukonči len holým markerom (#878)." >&2
                    exit 2
                fi
                rm -f "$RETRY_FILE" 2>/dev/null || true
                exit 0
            fi
        fi
    fi
fi

# The block the device ping will carry — SAME extraction as the pending hook
# (contiguous paragraph ending at the marker; a bare marker under 200 chars
# pulls in the one paragraph directly above, minus headings/rules).
BLOCK=$(printf '%s\n' "$MSG" | LC_ALL=C awk -v m="$N" '
    function cplen(s,  t) { t = s; return length(s) - gsub(/[\200-\277]/, "", t) }
    NR <= m { L[NR] = $0 }
    END {
        if (m < 1 || !(m in L)) exit
        # HEAD-ANCHORED extraction first (2026-07-18) — SAME as the pending
        # hook: a structured question (briefing / options / decision as
        # separate paragraphs) is bounded by its "**Otazka —" head line; when
        # present within 40 lines, block = head..marker verbatim (blank lines
        # kept, chrome dropped), no 600cp pull gate — a long options paragraph
        # never drops the briefing, so the gate validates the same block the
        # device ping will actually carry.
        h = 0
        for (i = m; i >= 1 && i > m - 40; i--)
            if (L[i] ~ /Ot(\303\241|a)zka[[:space:]]*(\342\200\224|\342\200\223|-)/) { h = i; break }
        if (h) {
            blk = ""
            for (i = h; i <= m; i++) {
                if (L[i] ~ /^[[:space:]]*(#|---)/) continue
                blk = blk (i > h ? "\n" : "") L[i]
            }
            print blk
            exit
        }
        s = m
        while (s > 1 && L[s-1] !~ /^[[:space:]]*$/) s--
        blk = ""
        for (i = s; i <= m; i++) blk = blk (i > s ? "\n" : "") L[i]
        # Pull paragraphs ABOVE while the block is short (a bare marker, or
        # marker+options split from their briefing by blank lines) — max 3
        # pulls / 600 cp, stopping once the paragraph carrying the
        # "Otazka —" briefing head is in: the uvod the phone must never
        # lose (david@gk 2026-07-09; the old single-paragraph pull kept the
        # options but dropped the briefing two paragraphs up). NOTE: under
        # LC_ALL=C a bracket class splits multi-byte chars — diacritics and
        # dashes go through ALTERNATIONS, never [aa] classes.
        p = s - 1
        for (pulls = 0; pulls < 3 && cplen(blk) < 600 \
                 && blk !~ /Ot(\303\241|a)zka[[:space:]]*(\342\200\224|\342\200\223|-)/; pulls++) {
            while (p >= 1 && L[p] ~ /^[[:space:]]*$/) p--
            if (p < 1) break
            q = p
            while (q > 1 && L[q-1] !~ /^[[:space:]]*$/) q--
            pre = ""
            for (i = q; i <= p; i++) {
                if (L[i] ~ /^[[:space:]]*(#|---)/) continue
                pre = pre (pre != "" ? "\n" : "") L[i]
            }
            if (pre != "") blk = pre "\n" blk
            if (pre ~ /Ot(\303\241|a)zka[[:space:]]*(\342\200\224|\342\200\223|-)/) break
            p = q - 1
        }
        print blk
    }')

# --- #1106 Check 10: a settled question is NOT re-asked. On a repo with a
# per-repo settled-questions cache (`~/.claude/spec-settled/<slug>.json`,
# refreshed off the tickets-status refresh — no gh on this Stop path), a ❓
# block whose question overlaps >= 60% of a spec's `Settled questions` entry is
# BLOCKED, quoting the settled answer. The token-overlap logic lives in
# gates.spec (hermetic, testable); this hook just runs the runner over the
# already-extracted BLOCK and blocks on rc=2. FAIL-OPEN in every direction
# (cache absent / no slug / any error -> rc 0). Runs BEFORE the #1006 shape
# checks; the #740 verbatim-repeat bypass above already exited 0 for an
# already-delivered question, so Check 10 only ever fires on a question's FIRST
# emergence. Under the shared RETRY_FILE cap so it can never wedge.
if [ -n "$BLOCK" ] && [ "$RETRIES" -lt "$MAX_RETRIES" ]; then
    _HOOK_DIR_1106="$(cd "$(dirname "${BASH_SOURCE[0]}")" 2>/dev/null && pwd)"
    _REPO_ROOT_1106="$(dirname "$_HOOK_DIR_1106")"
    _CWD_1106=$(printf '%s' "$INPUT" | jq -r '.cwd // empty' 2>/dev/null || echo "")
    SPEC_REASON=$(env PYTHONPATH="${_REPO_ROOT_1106}${PYTHONPATH:+:$PYTHONPATH}" \
        python3 -P -m gates.spec_question --cwd "$_CWD_1106" <<<"$BLOCK" 2>/dev/null) \
        && SPEC_RC=0 || SPEC_RC=$?
    if [ "$SPEC_RC" = 2 ] && [ -n "$SPEC_REASON" ]; then
        echo "$((RETRIES+1))" > "$RETRY_FILE"
        jq -n --arg reason "$SPEC_REASON" '{decision: "block", reason: $reason}'
        exit 0
    fi
fi

# --- #1006 / #1177 (montalu 2026-09-12, montalu4 2026-09-29): ONE ❓ approval
# question = ONE client text. Owner rule „jedna správa / jedna otázka a potom
# ďalšia, nie naraz": show the FIRST draft, queue the rest on their tickets
# (needs-answer), show the next one after the answer. #1006 counted signatures /
# `Text …` headers / ❓ markers inside `$BLOCK` only; the 29.9 montalu4 message
# evaded it by putting both drafts ABOVE the `**Otázka —` head (the phone view is
# capped) and signing them `ZbynekAI 4`. The counting now lives in
# `gates/draftbundle.py` (pure functions, unit-tested; module docstring = the
# counting rules): with client-approval intent it reads the WHOLE message `$MSG`
# (stdin; the block via AIRULESET_QQ_BLOCK), counts signature-only lines and
# target-headed unsigned quote runs, and skips sent / incoming context. THIN
# ADAPTER like #1106/#1025: exit 2 + the split instruction on the module's rc 2;
# any other rc = FAIL-OPEN. Runs BEFORE the present-user bypass (the owner in the
# webterm sees the bundle too) and under the shared RETRY_FILE cap (never wedges).
if [ -n "$BLOCK" ] && [ "$RETRIES" -lt "$MAX_RETRIES" ]; then
    _DB_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" 2>/dev/null && pwd)"
    _DB_REPO_ROOT="$(dirname "$_DB_DIR")"
    _DB_REASON=$(env AIRULESET_QQ_BLOCK="$BLOCK" \
        PYTHONPATH="${_DB_REPO_ROOT}${PYTHONPATH:+:$PYTHONPATH}" \
        python3 -P -m gates.draftbundle <<<"$MSG" 2>/dev/null) && _DB_RC=0 || _DB_RC=$?
    if [ "$_DB_RC" = 2 ] && [ -n "$_DB_REASON" ]; then
        echo "$((RETRIES+1))" > "$RETRY_FILE"
        printf '%s\n' "$_DB_REASON" >&2
        exit 2
    fi
fi

# --- #1025 (odoo-erp#6883): a ❓ ASKED/NEEDS YOU turn NAMING a same-repo #N must
# point at a ticket THIS box's `U` (owner-court) surface actually shows — the
# owner's ONLY question surface since the #795 re-ask retirement. If the
# needs-answer/needs-decision/needs-owner-action label never landed on #N (or #N
# is out of this box's scope / closed), the owner sees `U 0`/`U N` without it and
# has nowhere to click. THIN ADAPTER over gates.questionscope (cache-first, ONE
# gh call at most, FAIL-OPEN on any gh error). Runs BEFORE the present-user
# bypass, like #740/#1006/#1007 — the footer U lies regardless of presence. The
# gate module re-derives the marker + bare #N refs from the payload itself, so it
# no-ops on a ticketless / cross-repo-only turn (the bash pre-check just skips the
# subprocess when there is neither a digit ref NOR a #1026 STRONG release-block
# token — deploy-prod / startup_failure / hotfix-main / release-fasttrack-exception
# — so an infra-caused release block with no #N still reaches the text-shape
# trigger; bare `fast-track` is intentionally NOT here, matching the python
# strong-token-only trigger, #1026 review 🟡1). Retry-capped like the sibling
# checks (#292: a here-string, never a `printf | grep` that pipefail can flip).
# All logic in the python module (gate-family #1020).
#
# --- #1027 (NO INTERIM WORKAROUND, owner directive miva1 2026-09-14): the SAME
# gates.questionscope invocation ALSO enforces the no-interim-workaround rule
# (NOT a new hook, NOT a fork). A ❓ proposing a client reply whose inline text
# carries workaround phrasing (zatiaľ / medzitým / dovtedy / obísť / ručne /
# workaround) while a referenced open-lane #N is still in flight (the ticket is
# OPEN — the lane closes it when the fix is on PROD) is BLOCKED: the stream
# replies ONCE, after the fix is on PROD and verified. Same cost discipline
# (cache-first, ONE gh call at most, FAIL-OPEN), same retry cap. The rule needs
# a #N (the open-lane ticket), so the `#[0-9]` pre-check below already routes it;
# bypass `airuleset:client-reply-ok` for the sanctioned client yes/no exception.
if [ "$RETRIES" -lt "$MAX_RETRIES" ] && grep -qiE '#[0-9]|deploy-prod|startup_failure|hotfix-main|release-fasttrack-exception' <<<"$MSG"; then
    _QS_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" 2>/dev/null && pwd)"
    _QS_REPO_ROOT="$(dirname "$_QS_DIR")"
    _QS_RC=0
    env PYTHONPATH="${_QS_REPO_ROOT}${PYTHONPATH:+:$PYTHONPATH}" \
        python3 -P -m gates.questionscope <<<"$INPUT" 1>&2 || _QS_RC=$?
    if [ "$_QS_RC" -eq 2 ]; then
        echo "$((RETRIES+1))" > "$RETRY_FILE"
        exit 2
    fi
fi

# --- #1250: a CLIENT ACCEPTANCE question waits for a current passing
# `Spec-trace:` in its ticket's newest READY-FOR-REVIEW (missing / a FAIL row /
# only an older round's trace = bad). ENFORCED since 21.12.2026 (the ticket's
# ROZHODNUTÉ after a 10-day WARN soak that ran it detached): synchronous, rc 2 +
# the module's reason = block; every other rc and every read error = FAIL-OPEN
# with its cause in ~/.claude/spec-trace-gate.log (one line per verdict). ORDER
# (measured with a sleeping fake gh): LAST, so nothing waits behind its gh read
# -- after #1006/#1025/#1027 above and after the shape checks below (a block
# there exits before any trace read); a present user skips the shape checks but
# still gets this one (an untraced acceptance question is wrong whoever is at
# the terminal, like #1006). Its read budget is measured from the hook's start
# (`--hook-start`) and ends by +4 s, the last second of the 5 s timeout left for
# python's exit and the block line. A block can land after
# question_footer.py's 3 s settle (measured 3.2-3.3 s with all Stop hooks
# running on a loaded box): it waits on the PENDING marker this hook
# holds from its start (see the top). It reads the WHOLE message (a client
# draft may sit above the question head), the ❓ block in AIRULESET_QQ_BLOCK. The
# pre-screen (a quoted line naming our signature word) is a superset of the
# python check's quoted-signature condition. Shared RETRY_FILE cap (never
# wedges): once capped the module logs the skip and reads nothing.
_trace_check_1250() {
    [ -n "$BLOCK" ] || return 0
    grep -qE '^[[:space:]]*>.*(ZbynekAI|MarekAI)' <<<"$MSG" || return 0
    local hook_dir cwd capped="" reason rc
    hook_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" 2>/dev/null && pwd)"
    cwd=$(printf '%s' "$INPUT" | jq -r '.cwd // empty' 2>/dev/null || echo "")
    [ "$RETRIES" -lt "$MAX_RETRIES" ] || capped=1
    reason=$(env AIRULESET_QQ_BLOCK="$BLOCK" \
        PYTHONPATH="$(dirname "$hook_dir")${PYTHONPATH:+:$PYTHONPATH}" \
        python3 -P -m gates.spec_question --acceptance --cwd "$cwd" \
        --sid "$SID" --hook-start "$_QQ_T0" ${capped:+--capped} \
        <<<"$MSG" 2>/dev/null) && rc=0 || rc=$?
    if [ "$rc" = 2 ] && [ -n "$reason" ] && [ -z "$capped" ]; then
        # the marker silences the notifier, so it is written when the block is ready
        reason=$(jq -n --arg reason "$reason" '{decision: "block", reason: $reason}') || return 0
        echo "$((RETRIES+1))" > "$RETRY_FILE"
        printf '%s\n' "$reason"
        exit 0
    fi
    return 0
}

# #1651 — a question that puts a DESIGN before the owner says what it takes from the
# shared stacks (`Spoločné časti:`, gates/stackparts.py); only in a house-stack project.
# For a present user too: wall-bridge's design of 1.1.2027 was asked in a live chat.
if [ "$RETRIES" -lt "$MAX_RETRIES" ] && LC_ALL=C.UTF-8 grep -qiE '❓.*(n(á|a)vrh|dizajn|design|architekt|(š|Š)pecifik)' <<<"$MSG"; then
    _SP_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." 2>/dev/null && pwd)"
    _SP_CWD=$(printf '%s' "$INPUT" | jq -r '.cwd // empty' 2>/dev/null || echo "")
    _SP_RC=0
    _SP_REASON=$(PYTHONPATH="${_SP_ROOT}${PYTHONPATH:+:$PYTHONPATH}" \
        python3 -P -m gates.stackparts --cwd "$_SP_CWD" <<<"$MSG" 2>/dev/null) || _SP_RC=$?
    if [ "$_SP_RC" = 2 ] && [ -n "$_SP_REASON" ]; then
        _SP_REASON=$(jq -n --arg reason "$_SP_REASON" '{decision: "block", reason: $reason}')
        echo "$((RETRIES+1))" > "$RETRY_FILE"
        printf '%s\n' "$_SP_REASON"
        exit 0
    fi
fi

# PRESENT USER → no shape enforcement. The template exists for the AWAY
# user's phone ping (zero context, cold read). When the user typed a REAL
# prompt within the last 10 min they are AT the terminal, mid-conversation —
# hard-gating that dialog re-printed questions + hook errors into their chat
# ("Hruza", camera-box 2026-07-05). clear-question-dedup.sh (UserPromptSubmit)
# stamps the marker; goal re-pokes / hook feedback never do.
ACTIVE="/tmp/claude-user-active-${SID}"
if [ -f "$ACTIVE" ]; then
    AM=$(stat -c %Y "$ACTIVE" 2>/dev/null || echo 0)
    if [ $(( $(date +%s) - AM )) -lt 600 ]; then
        _trace_check_1250
        rm -f "$RETRY_FILE" 2>/dev/null || true
        exit 0
    fi
fi

VIOLATION=""

# Check 1 — the briefing line. The block must open the question with
# '**Otázka — projekt <meno> (<čo to je>):** …' so a phone reader with zero
# terminal context understands WHAT project and WHAT is going on.
# #735 — LC_ALL=C.UTF-8 forced (same convention as Check 6 below): this
# bracket class contains multibyte chars ([áa], [—–-]) and, under a
# POSIX/C-locale calling env with no locale forced, grep splits them into
# raw bytes and the class silently stops matching a genuine diacritic head.
# Residual (adversarial review, shared by Check 6): a box with NO C.utf8
# locale installed at all makes grep silently fall back to plain C, which
# reopens this same byte-splitting bug with zero warning — accepted, same
# exposure Check 6 already carries fleet-wide.
if ! LC_ALL=C.UTF-8 grep -qiE '^[[:space:]]*\**[[:space:]]*Ot[áa]zka[[:space:]]*[—–-][[:space:]]*projekt' <<<"$BLOCK"; then
    VIOLATION="briefing"
fi

# Check 2 — one ping = one decision. An enumerated (1)/(2) list WITH multiple
# question marks, or "ktorékoľvek z N", is a multi-question pile. (1)/(2)
# STEP descriptions with a single final '?' stay allowed.
if [ -z "$VIOLATION" ]; then
    QMARKS=$(printf '%s' "$BLOCK" | tr -cd '?' | wc -c)
    # #735 — LC_ALL=C.UTF-8 forced: [éú]/[ľl] are multibyte bracket classes,
    # broken under a POSIX-locale calling env exactly like Check 1's above.
    if LC_ALL=C.UTF-8 grep -qiE 'ktor[éú]ko[ľl]vek[[:space:]]+z' <<<"$BLOCK"; then
        VIOLATION="pile"
    elif grep -q '(1)' <<<"$BLOCK" \
            && grep -q '(2)' <<<"$BLOCK" \
            && [ "$QMARKS" -ge 2 ]; then
        VIOLATION="pile"
    fi
fi

# Check 3 — the briefing must be SHORT: 2–4 plain sentences, ~600 chars max.
# Live failure (camera-box, 2026-07-05): ~700 chars of thread/lock jargon as
# the intro — a wall of text, not "štruktúrované a ľahko čitateľné". The
# briefing = the block's lines BEFORE the first option bullet / the marker.
# NOTE the option-line regex uses (•|-) ALTERNATION, never a bracket class:
# mawk brackets are BYTE classes, so `[•-]` split the multi-byte `•` and the
# terminator silently never matched — option lines got counted INTO the
# briefing and GOOD ~300-char questions false-positived as walls, looping
# block→rewrite→block live in camera-box (2026-07-05, the user's "velke
# zhorsenie" report).
if [ -z "$VIOLATION" ]; then
    # #1098 (Review 1): a `Prílohy:` line (Check 9's mandated attachment
    # statement) is a MANDATED line, not briefing prose — exempt it from the
    # brief count so a multi-attachment citation cannot trip briewall and push
    # the model to drop attachment values. `Pr(í|i)lohy` ALTERNATION, never a
    # `[ií]` byte-splitting bracket class; the `[*-]*` prefix (no multibyte `•`)
    # tolerates `**Prílohy:` / `- Prílohy:` without an awk byte-class trap.
    BRIEF=$(awk '
        /^[[:space:]]*[*-]*[[:space:]]*Pr(í|i)lohy[^:]*:/ { next }
        /^[[:space:]]*[*-]*[[:space:]]*Spolo(č|c)n(é|e) (č|c)asti[^:]*:/ { next }
        /^[[:space:]]*((•|-)[[:space:]]|[0-9]+[.)][[:space:]])/ { exit }
        /^[[:space:]]*[*_>~-]*[[:space:]]*❓/ { exit }
        { print }' <<<"$BLOCK")
    BRIEF_LEN=$(printf '%s' "$BRIEF" | jq -Rrs 'rtrimstr("\n") | length')
    # #1461: 600 is the advice, a wall is half as much again (a 614-character
    # briefing cost a turn and read no better after it).
    if [ "${BRIEF_LEN:-0}" -gt 900 ]; then
        VIOLATION="briefwall"
    fi
fi

# Check 4 — options must be BULLET lines ("ziadne odrazky" complaint): the
# block needs at least one `• `/`- ` option line. Even an open question
# offers candidate answers plus "• iné — napíš vlastnú odpoveď". Same
# alternation-not-bracket rule as Check 3 (locale-independent multibyte `•`).
if [ -z "$VIOLATION" ]; then
    if ! grep -qE '^[[:space:]]*((•|-)[[:space:]]|[0-9]+[.)][[:space:]])' <<<"$BLOCK"; then
        VIOLATION="options"
    fi
fi

# Check 5 — never reference an old unanswered question by ALLUSION instead of
# restating it (#45). The VERBATIM-repeat bypass above already exits for the
# ONE legitimate case that reuses old wording (a re-poke with no user input
# since the last ask) — so anything still reaching this check is a genuinely
# NEW ask, and a shorthand reference here means the model skipped restating
# the full question after an intervening conversation. Banned Slovak
# referencing phrases (user-questions-slovak.md), all rewordings apply.
if [ -z "$VIOLATION" ]; then
    # #735 — LC_ALL=C.UTF-8 forced: every alternative below carries multibyte
    # bracket classes ([ýy], [ôo], [žz], [šs], [íi], [áa], [čc], [ďd], [ée]) —
    # same broken-under-POSIX-locale bug as Check 1/2 above.
    if LC_ALL=C.UTF-8 grep -qiE \
        '(p[ýy]tal[a]?[[:space:]]+som[[:space:]]+sa[[:space:]]+(sk[ôo]r|u[žz]|vy[šs][šs]ie))'\
'|(ako[[:space:]]+som[[:space:]]+(sa[[:space:]]+)?(u[žz][[:space:]]+)?(p[ýy]tal|spom[íi]nal|p[íi]sal|uviedol))'\
'|(vr[áa][ťt].{0,12}(sa[[:space:]]+)?k[[:space:]].{0,20}ot[áa]zke)'\
'|(st[áa]le[[:space:]]+[čc]ak[áa]m[[:space:]]+na[[:space:]]+odpove[ďd])'\
'|(ot[áa]zka.{0,40}st[áa]le[[:space:]]+plat[íi])'\
'|(jedin[éy][[:space:]]+otvoren[ée][[:space:]]+rozhodnutie[[:space:]]+je)' <<<"$BLOCK"; then
        VIOLATION="reference"
    fi
fi

# Check 6 — a CLIENT-POSTING approval question must NAME the exact target
# thread (#650). Owner incident (montalu1, 2026-08-24): an approval ping to
# SEND a client Discuss message into an EXISTING thread named its target only
# by a generic description ("výrobné vlákno"), not the exact quoted name — the
# prose rule (skills/odoo-client-messaging/handover-compose.md #632, in the
# tool-call-gate #596/#609/#628 family) failed AGAIN. This is the CHAT-surface
# escalation: the $BLOCK validated here IS the phone ping, so the name the owner
# reads is checked at the exact place it must appear.
#
# Fires only when the delivered block carries CLIENT-POSTING INTENT — a
# send/reply VERB present together with the DIRECTIONAL "do … vlákn/discuss"
# ("into the thread"), OR a closing/handover-message phrase — AND the block does
# NOT name the thread with a QUOTED name ending in the stream number (the #632
# form). Deliberately narrow: it runs only on ❓ question turns past Checks 1-5,
# and the directional "do …" is the discriminator that keeps the omnipresent
# montalu Discuss-thread MENTIONS ("v/vo vlákne …", a status/design question)
# from tripping the gate — only a genuine posting says "do … vlákna" (reviewer-A
# false-positive finding). LC_ALL=C.UTF-8 per the repo's #319 diacritic-safe
# convention; here-strings not `printf|grep -q` pipes per #292.
#
# Accepted residuals (this is a WORD-FAMILY heuristic, not a parser — a genuine
# occurrence outside these families needs its own follow-up, never a blanket
# rewrite): (1) a client-posting approval that mentions NO thread word at all
# ("chcem to poslať klientovi") — nothing signals Discuss, so it is
# indistinguishable from an ordinary e-mail/other send; the closing-message arm
# still catches an "uzavieracej správy" phrasing (reviewer-A thread-word-
# dependency FN); (2) a thread named only by its INTERNAL channel number
# ("„vlákno 250"", a bare "Vlákno: 288", or the #697-accepted deep URL
# discuss.channel_<N> with no human name next to it) — accepted as a specific
# identifier, though #632 prefers the human name (the create-time gate #596 +
# prose enforce that separately); (3) intent SPLIT ACROSS LINES, or a posting phrased with the
# locative "vo vlákne" rather than "do vlákna"; (4) a `Vlákno:` line placed
# ABOVE the "Otázka —" head, which the head-anchored $BLOCK extraction drops —
# the standard compose ordering puts the name AFTER the briefing, so it is
# in-block. The present-user (~10 min) bypass above also still applies BY
# DESIGN: these approval pings are away-user autonomous asks whose ACTIVE file
# is never stamped, so the bypass does not reach the montalu1 case.
if [ -z "$VIOLATION" ]; then
    # A send / post / reply VERB (kept to genuine posting verbs; the earlier
    # broad list's inform/posun/ozn[áa]m collided with common nouns —
    # informácia / posunúť termín / oznámenie — reviewer-A finding).
    SEND_VERB_RX='po[šs]l|odo[šs]l|posiel|odosiel|zverej|odoslan|zasl|nap[ií][šs]|napis|odpoved|odp[ií][šs]|reaguj'
    # … directed INTO a thread: the DIRECTIONAL preposition "do … vlákn/discuss"
    # (accusative "into the thread") — NOT the LOCATIVE "v/vo vlákne" ("in the
    # thread") that ordinary status/design questions use. This is the clean
    # discriminator (reviewer-A): montalu client comms run through Discuss, so
    # away-user ❓ questions constantly MENTION a thread ("v Discuss vlákne …");
    # only a genuine posting says "do … vlákna". `.` not `[^\n]` (the grep-
    # bracket newline trap: `[^\n]` excludes the letter 'n', not a newline).
    DIR_THREAD_RX='(^|[^[:alpha:]])do[[:space:]]+.{0,25}(vl[áa]kn|discuss)'
    # … OR a closing / handover CLIENT message ("odovzdávacia", not the verb "odovzdával správy").
    CLOSING_RX='uzavierac.{0,25}spr[áa]v|(odovzd[áa]v(ac|k|aj[úu]c)|handover).{0,25}spr[áa]v'
    # NAMED = a QUOTED thread name ending in the stream-number digit (the #632
    # canonical „<human name> <N>"). A bare `Vlákno:` LABEL with a generic value
    # („výrobné vlákno") is deliberately NOT accepted — accepting the label
    # alone let the fix instruction's own remedy defeat the check (reviewer-A
    # DODGE-1).
    THREAD_NAMED_RX='[„“"][^„”“"]{0,60}[0-9][[:space:]]*[”“"]'
    # #697 — two MORE satisfying-evidence forms, aligned with the #657 doctrine
    # (owner-facing thread references carry name + deep URL). Both only ADD
    # acceptance (a block can only stop firing, never start), so the false-
    # BLOCK risk is zero and the analyzed direction is under-block:
    #   (a) the machine-exact deep URL discuss.channel_<N> — the #657 canonical
    #       identifier; it cannot appear by accident, and it is MORE specific
    #       than a human name (a block carrying only it was over-blocked);
    #   (b) an explicit `Vlákno:` marker LINE whose value carries a digit (the
    #       stream-number suffix of the #632 „<name> <N>" form) within 60
    #       chars, with no `#` before the digit — so the natural unquoted
    #       `Vlákno: Tabula objednavok 1` passes while DODGE-1 stays dead
    #       (a digit-less generic label still blocks; the digit is the SAME
    #       discriminator THREAD_NAMED_RX already uses) and a ticket-ref
    #       `Vlákno: pozri ticket #650` still blocks (the [^#] exclusion).
    THREAD_DEEPURL_RX='discuss\.channel_[0-9]+'
    #       Reviewer 🔵-1: `\**` also admitted around the colon so the bold
    #       markdown variants (`**Vlákno:**`, `**Vlákno**:`) pass too.
    #       Reviewer 🔵-2/-3 residuals (probed, accepted — same word-family
    #       class as the list above): an INCIDENTAL digit in a generic label
    #       ("Vlákno: výrobné vlákno (odpoviem do 2 dní)") satisfies the digit
    #       discriminator — identical weakness to THREAD_NAMED_RX's „…do 2
    #       dní"; and evidence is PRESENCE-checked, not bound to the TARGET
    #       thread (a different thread's deep URL elsewhere in the block
    #       satisfies) — semantic binding is beyond a word-family heuristic,
    #       and the quoted-name form always shared this property.
    THREAD_VLAKNO_RX='^[[:space:]]*\**[[:space:]]*vl[áa]kno[[:space:]]*\**[[:space:]]*:[^#]{0,60}[0-9]'
    intent=""
    if LC_ALL=C.UTF-8 grep -qiE "$CLOSING_RX" <<<"$BLOCK"; then
        intent=1
    elif LC_ALL=C.UTF-8 grep -qiE "$SEND_VERB_RX" <<<"$BLOCK" \
        && LC_ALL=C.UTF-8 grep -qiE "$DIR_THREAD_RX" <<<"$BLOCK"; then
        intent=1
    fi
    if [ -n "$intent" ] \
        && ! LC_ALL=C.UTF-8 grep -qiE "$THREAD_NAMED_RX" <<<"$BLOCK" \
        && ! LC_ALL=C.UTF-8 grep -qiE "$THREAD_DEEPURL_RX" <<<"$BLOCK" \
        && ! LC_ALL=C.UTF-8 grep -qiE "$THREAD_VLAKNO_RX" <<<"$BLOCK"; then
        VIOLATION="thread"
    fi
fi

# Shared constant — an Odoo project.task deep URL (/odoo/project/<pid>/tasks/<tid>).
# Check 9 (attachments-required) reads it. The former Check 7 (a task URL or a
# forced no-task line on every odoo-erp question) is gone: owner 26.10.2026
# (#1137) — a question with no board task carries no task line at all.
TASK_URL_RX='/odoo/project/[0-9]+/tasks/[0-9]+'
# #1258: a client WITHOUT an Odoo board (slovnormal, david1-4 — owner 24.10.2026)
# never looks up a task, so Check 9 does not apply there. install writes the
# marker from cli_odoo_board.NO_BOARD_USERS; any other value keeps the check.
CLIENT_BOARD_OFF=""
if [ "$(head -1 "${HOME:-/nonexistent}/.claude/airuleset-client-board" 2>/dev/null | tr -d '[:space:]')" = "off" ]; then
    CLIENT_BOARD_OFF=1
fi

# Check 8 — an APPROVAL question must carry the proposed client message body
# INLINE in the chat, never a file-path pointer or "na tikete" reference (#936).
# Owner escalation (montalu 2026-09-07): "opakovane napises ze niekde v nejakom
# subore ku ktoremu nemam pristup si mam pozriet a schvalit nieco!!!"
# The prose rule (skills/odoo-client-messaging/handover-compose.md) failed twice;
# this is the mechanical backstop. Fires only when ALL three conditions hold:
#   (a) APPROVAL INTENT — approval/send keywords present
#   (b) POINTER indicator — a filesystem path or redirect phrase
#   (c) NO inline body — no fenced code block or blockquote >= 40 chars
# Same fail-safe as Check 6: away-user turns past Checks 1-6, narrow scope,
# over-block is safe (model re-adds the body). LC_ALL=C.UTF-8 per #319.
# Accepted residuals (#936 Fable review): (1) any >= 40-char blockquote
# satisfies (c), even a quoted CLIENT message that is NOT the proposed reply
# (under-block); (2) a technical question mentioning .md + a send verb
# ("upraviť CLAUDE.md a potom poslať") false-positives (over-block, safe);
# (3) unterminated fence counts everything after it; > inside a fence is
# double-counted (under-block, rare).
if [ -z "$VIOLATION" ]; then
    # (a) Approval intent — approval/send verb families in the block.
    APPROVE_INTENT_RX='schv[áa][ľl]|schvaľuje|po[šs]l[ai]|posiel|odosiel|odpoved.{0,20}(klient|z[áa]kazn[íi]k|do[[:space:]]+vl[áa]kn)|spr[áa]v.{0,20}(klient|z[áa]kazn[íi]k|schv[áa]l|po[šs]l)'
    # (b) Pointer — a filesystem path, redirect phrase, OR share/file-drop URL
    # (the incident shapes: #936 filesystem paths, #977 share URLs).
    POINTER_PATH_RX='~/|/tmp/|\.md([[:space:]]|$)|work-products/'
    POINTER_PHRASE_RX='na[[:space:]]+tikete|v[[:space:]]+drafte|v[[:space:]]+s[úu]bore|v[[:space:]]+koment[áa]ri|pozri[[:space:]]+(s[úu]bor|draft|koment[áa]r)'
    # #977 — share/file-drop URL patterns: per-uid share port (:8788-:8819,
    # from filedrop DEFAULT_PORT + uid % 1000, managed uids 1000-1014 +
    # collision fallback), drop-<host>.newlevel.media (public drop gateway).
    # TEXT_APPROVAL_RX detects a text/message approval context so a
    # screenshot/image share URL does NOT trip this check. Accepted
    # residuals: TEXT_APPROVAL_RX stem-broad (správne, kontext match) =
    # over-block, safe; drop-<host> anchored to //drop- to avoid "drop-in".
    POINTER_URL_RX=':(878[89]|879[0-9]|88[01][0-9])/|//drop-[a-z]'
    TEXT_APPROVAL_RX='(n[áa]vrh|text|spr[áa]v|odpove)'
    # (c) Inline body evidence: a fenced code block (``` ... ```) or blockquote
    # (> ...) with at least 40 chars of content (for path/phrase pointers), or
    # >= 2 blockquote lines (for URL pointers — #977).
    approve_intent=""
    if LC_ALL=C.UTF-8 grep -qiE "$APPROVE_INTENT_RX" <<<"$BLOCK"; then
        approve_intent=1
    fi
    pointer=""
    pointer_url=""
    if [ -n "$approve_intent" ]; then
        if LC_ALL=C.UTF-8 grep -qiE "$POINTER_PATH_RX" <<<"$BLOCK"; then
            pointer=1
        elif LC_ALL=C.UTF-8 grep -qiE "$POINTER_PHRASE_RX" <<<"$BLOCK"; then
            pointer=1
        elif LC_ALL=C.UTF-8 grep -qiE "$TEXT_APPROVAL_RX" <<<"$BLOCK" \
            && LC_ALL=C.UTF-8 grep -qiE "$POINTER_URL_RX" <<<"$BLOCK"; then
            pointer=1
            pointer_url=1
        fi
    fi
    if [ -n "$approve_intent" ] && [ -n "$pointer" ]; then
        # Check for inline body: fenced code or blockquote with >= 40 chars.
        # Extract fenced body (between ``` lines) or blockquote lines (> ...).
        INLINE_BODY=$(printf '%s\n' "$BLOCK" | awk '
            /^[[:space:]]*```/ { fence = !fence; next }
            fence { body = body $0 }
            /^[[:space:]]*>/ {
                line = $0; sub(/^[[:space:]]*>[[:space:]]*/, "", line)
                body = body line
            }
            END { print body }')
        # LC_ALL=C.UTF-8 so ${#} counts CHARS not bytes (#936 review 🔵5).
        INLINE_LEN=$(LC_ALL=C.UTF-8; echo ${#INLINE_BODY})
        if [ -n "$pointer_url" ]; then
            # #977 — for share/file-drop URL pointers, require >= 2 blockquote
            # lines OR a fenced block with >= 40 chars (the draft text must be
            # inline, either as `> ` quoted lines or a ``` fenced block).
            QUOTE_LINES=$(printf '%s\n' "$BLOCK" | grep -cE '^[[:space:]]*>' || true)
            if [ "${QUOTE_LINES:-0}" -lt 2 ] && [ "${INLINE_LEN:-0}" -lt 40 ]; then
                VIOLATION="approvebody"
            fi
        elif [ "${INLINE_LEN:-0}" -lt 40 ]; then
            VIOLATION="approvebody"
        fi
    fi
fi

# Check 9 — an Odoo BOARD-TASK question must state what the task's ATTACHMENTS
# contained (#1098). Incident: a client put the spec as an IMAGE inside a
# project.task description (montalu task 1010 "Sieťka robust", att 37652,
# 20.9.2026); the stream's text-only board read missed it and parked its ticket
# on needs-answer asking for the very data the screenshot carried. Owner
# 21.9.2026 verbatim: „preco tuto ulohu vobec neriesis tam v popise je
# screenshot", „aj ostatne ulohy skontroluj popis fotky".
# ROZHODNUTÉ #1098 (supervisor, 2026-09-21): Option A — UNIVERSAL. The trigger is
# a project.task deep URL ($TASK_URL_RX, the shared constant above) ALONE, never
# a project-name detector: the incident's OWN shape is headed
# „projekt montalu (Odoo ERP…)", which a name detector missed (Review 1).
# Any /odoo/project/N/tasks/M block MUST carry a `Prílohy:` line whose VALUE is one of: `žiadne`/`ziadne`/`none`, OR `att`
# followed by an id digit, OR a read-evidence word (prečítané/screenshot/…) — a
# vague „pozriem neskôr" or a bare „att" do NOT discharge (Review 1 🔵 / Review 2
# 🔵). An action URL references no board task (nothing to read), so is exempt. The line MAY sit BELOW the option bullets
# (Check 3 exempts it from the brief count). Anti-cheat: a `Prílohy:` line inside
# a ``` fence does NOT discharge — the block is fence-stripped first (same awk as
# Check 8). `Pr(í|i)lohy` is an ALTERNATION, never a `Pr[ií]lohy` multibyte
# bracket class (#735 convention; Review 1); the markdown-tolerant anchor mirrors
# Check 6's THREAD_VLAKNO_RX so `**Prílohy:**` / `- Prílohy:` pass. Same fail-safe
# as Checks 6 and 8: away-user turns past the earlier checks, over-block is safe.
# Accepted residuals (#1098 review, informational — this is a TEXT heuristic, not
# a security boundary; the fail direction is UNDER-block by design, "model re-adds
# the values"): (1) the read-evidence branch discharges on a Prílohy line that only
# MENTIONS a read-word without genuine reading (`Prílohy: je tam screenshot,
# nestihol som otvoriť` passes) — a session that lies on this line defeats it, the
# same way it could lie in any doctrine line; (2) the Check-3 exemption anchor uses
# `[*-]*` (no multibyte `•`) while this anchor uses `[*•-]*`, so a `• Prílohy:` line
# is not matched by the Check-3 EXEMPTION regex, but it IS matched by Check 3's
# option-bullet EXIT rule, so the net effect ("not counted toward the brief") holds.
if [ -z "$VIOLATION" ] && [ -z "$CLIENT_BOARD_OFF" ]; then
    # Fence-stripped block — a `Prílohy:` inside a ``` fence must not count.
    BLOCK_NOFENCE=$(printf '%s\n' "$BLOCK" | awk '
        /^[[:space:]]*```/ { fence = !fence; next }
        !fence { print }')
    ATTACH_LINE_RX='^[[:space:]]*[*•-]*[[:space:]]*Pr(í|i)lohy[[:space:]]*\**[[:space:]]*:[[:space:]]*\**[[:space:]]*((žiadne|ziadne|none)|att[^[:alnum:]]*[0-9]|.*(pre(č|c)(í|i)tan|screenshot|obr(á|a)zok|foto|tabu(ľ|l)k|excel))'
    if LC_ALL=C.UTF-8 grep -qiE "$TASK_URL_RX" <<<"$BLOCK" \
        && ! LC_ALL=C.UTF-8 grep -qiE "$ATTACH_LINE_RX" <<<"$BLOCK_NOFENCE"; then
        VIOLATION="attachments"
    fi
fi

if [ -n "$VIOLATION" ] && [ "$RETRIES" -lt "$MAX_RETRIES" ]; then
    echo "$((RETRIES+1))" > "$RETRY_FILE"
    TEMPLATE="\nShape: **Otázka — projekt <meno> (<čo robí>):** <úvod 2–4 vety> · • <možnosť> (odporúčam) — <dôsledok> · ❓ NEEDS YOU: <jedno rozhodnutie>. See user-questions-slovak.md."
    case "$VIOLATION" in
        briefing)
            REASON="Your ❓ block has no briefing — the away phone reader cannot tell which project or what happened. Open it with the '**Otázka — projekt …:**' line + 2–4 vety kontextu.${TEMPLATE}" ;;
        pile)
            REASON="Your ❓ ping crams MULTIPLE decisions into one question. ONE ping = ONE decision — the owner answers with one number, which fits one question. Ask only the FIRST question now; the next one after its answer arrives.${TEMPLATE}" ;;
        briefwall)
            REASON="Your ❓ briefing is a wall of text (${BRIEF_LEN:-?} > 600 chars before the options). Úvod = 2–4 KRÁTKE vety; technical detail belongs in the ticket, not the phone ping.${TEMPLATE}" ;;
        options)
            REASON="Your ❓ question has no option bullets (odrážky). Add '• <možnosť> (odporúčam) — <dôsledok>' lines; an open question offers candidates + '• iné — napíš vlastnú odpoveď'.${TEMPLATE}" ;;
        reference)
            REASON="Your ❓ block references an OLD question by allusion (\"pýtal som sa skôr\" / \"ako som spomínal\" / \"jediné otvorené rozhodnutie je X\") instead of restating it. If a conversation happened since it was last asked, this is a NEW ask — write the FULL self-contained block again (briefing + options + decision); the away user cannot see your history. Your last delivered block: \`python3 ~/devel/airuleset/airuleset.py question-block\` (never read your own transcript, #1224). A byte-identical VERBATIM repeat of the SAME still-blocked question is fine and does not hit this check.${TEMPLATE}" ;;
        thread)
            REASON="Your ❓ block asks to SEND/APPROVE a client Discuss message (or a closing/handover message) but does NOT name the exact target thread — the away owner sees only a generic description on their phone. Name the thread on its OWN line: Vlákno: „<presný názov vlákna vrátane čísla streamu>\" — a per #657 pridaj aj deep URL …/odoo/discuss?active_id=discuss.channel_<N> (samotný deep URL tiež stačí) — aj pri EXISTUJÚCOM vlákne, nie len druhový opis ako „výrobné vlákno\". See skills/odoo-client-messaging/handover-compose.md (#632/#650/#697)." ;;
        approvebody)
            REASON="Your ❓ block asks to APPROVE/SEND a client message but the message body is NOT inline — it points at a file path, ticket comment, or share/file-drop URL instead. The owner reads the ping on their phone/webterm and has NO access to your filesystem, terminal scrollback, or external URLs. INLINE the FULL proposed text as a blockquote (> ...) right in the ❓ block (>= 2 quoted lines for a share URL, >= 40 chars for a path pointer). NEVER 'text je v súbore ~/…' / 'pozri draft na tikete' / 'Návrh textu: http://…:8795/…'. A share URL may ACCOMPANY the inline text (e.g. for an attachment), never REPLACE it. See skills/odoo-client-messaging/handover-compose.md (#936/#977)." ;;
        attachments)
            REASON="Your ❓ block is about an Odoo board task (it carries a /odoo/project/<pid>/tasks/<tid> URL) but does NOT state what the task's ATTACHMENTS contained. Per #1098 (owner montalu 2026-09-21: „tam v popise je screenshot\", „aj ostatne ulohy skontroluj popis fotky\"): a client often puts the spec as an IMAGE/spreadsheet in the project.task DESCRIPTION — a PRIMARY source. BEFORE parking a task on needs-answer, read its attachments (the ir.attachment rows with res_model=project.task, every /web/image|content/<id> in the description, and the task's message attachment_ids) and add a 'Prílohy:' line: 'Prílohy: att <ids> prečítané (<hodnoty z prílohy>)' — alebo 'Prílohy: žiadne' ak task žiadne prílohy nemá. Hodnota musí byť 'žiadne', 'att <ids>', alebo obsahovať dôkaz čítania (prečítané/screenshot/obrázok/tabuľka) — vágne „pozriem neskôr\" ani holé „att\" NESTAČÍ. Riadok 'Prílohy:' MÔŽE byť aj POD možnosťami (nie je súčasť úvodu — Check 3 ho nepočíta). This is Check 9. How to read them: skills/odoo-client-messaging/read-with-attachments.md; the rule: client-board-attachments.md." ;;
    esac
    jq -n --arg reason "$REASON" '{decision: "block", reason: $reason}'
    exit 0
fi

_trace_check_1250

[ -z "$VIOLATION" ] && rm -f "$RETRY_FILE" 2>/dev/null || true

# #878 — record the #N refs of this passing question turn for the semantic
# same-question key. Written on every PASSING full-block/ASKED question so the
# sidecar is always current.
if [ -z "$VIOLATION" ] && [ -n "$MARKER_RAW" ]; then
    _REFS=$(printf '%s' "$MARKER_RAW" | { grep -oE '(([A-Za-z0-9_.-]+/)?[A-Za-z0-9_.-]+)?#[0-9]{1,5}\b' || true; } | sort -u | tr '\n' ' ' | sed 's/ $//')
    if [ -n "$_REFS" ]; then
        printf '%s' "$_REFS" > "/tmp/claude-lastq-refs-${SID}" 2>/dev/null || true
    fi
fi
exit 0
