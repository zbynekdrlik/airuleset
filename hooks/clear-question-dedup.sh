#!/usr/bin/env bash
set -euo pipefail

# Hook: UserPromptSubmit — clear the per-session ❓ dedup state, but ONLY for a
# GENUINE HUMAN prompt (#712).
#
# `/tmp/claude-discord-lastq-<sid>` holds the last question of the session. While it is there, an
# identical question is a REPEAT (stop-check-question-quality.sh refuses its full block,
# question_footer.py does not record it again). The moment the user actually TYPES a prompt, that
# conversation moved on and the next question is a FRESH ask, even with the same text.
#
# #712 — NOT every UserPromptSubmit is a human prompt. Empirically PROVEN on
# david1 (issue #712 VALIDATED comment): CC background *task-notification*
# re-invocations fire UserPromptSubmit too (this file used to claim the
# opposite), and watchdog-typed machine nudges (lane-check:/stuck-check:/…)
# arrive through the same channel — an hourly background re-check waiter wiped
# LASTQ every hour and the identical ❓ was asked again 9× overnight. An AUTOMATED submission must NOT clear the dedup and must NOT stamp
# the presence marker (which stop-check-question-quality.sh, goal_scan's
# recent-human gate and block-main-implementation.sh all read as "the user is
# AT the terminal right now"). Classification:
#   AUTOMATED — empty/missing .prompt (a human cannot submit an empty prompt in
#     CC — this also covers a payload-less firing shape), a `<task-notification>`
#     re-invocation, or a machine-nudge prefix from the catalog
#     watchdog/stash.py::_JANITOR_OWN_PREFIXES documents as "unambiguous OWN
#     payload no human ever types" (lane-check: / stuck-check: /
#     bounce-backstop: / gk-request backstop: ), plus oauth-resume: and the
#     exact bare api-error resume nudge "continue" (watchdog NUDGE_TEXT). The
#     bash list deliberately DUPLICATES the python catalog (a bash hook cannot
#     import python constants) — tests/test_question_dedup_automated_prompt_712.py
#     locks the two together against drift.
#   HUMAN — everything else.
# An AUTO skip is a LOGGED decision (notify-delivery.log, kind=promptclear) —
# never a silent drop. Machine texts with a natural-language head (the #505
# class) have no stable fingerprint and stay
# classified human — an accepted, documented residual.
#
# Silent + non-blocking: no stdout, always exit 0 — never interferes with
# prompt processing. (Stop-hook feedback re-invocations do not fire
# UserPromptSubmit; background task-notification re-invocations DO — #712.)

INPUT=$(cat)

SID=$(printf '%s' "$INPUT" | jq -r '.session_id // "unknown"' 2>/dev/null || echo "unknown")
# Defang the session id so it can never escape the /tmp prefix (same
# belt-and-suspenders as question_footer.py).
SID=$(printf '%s' "$SID" | tr -cd 'A-Za-z0-9._-')
[ -z "$SID" ] && SID="unknown"

PROMPT=$(printf '%s' "$INPUT" | jq -r '.prompt // ""' 2>/dev/null || echo "")
# Review hardening (#712): classify on the LEADING-whitespace-trimmed prompt —
# a payload variant delivering the task-notification tag after a leading
# newline must not dodge the classifier. (Matching the tag ANYWHERE would
# over-match a human prompt QUOTING one, so trim-then-prefix stays exact;
# trailing whitespace is deliberately kept, narrowing the bare-"continue"
# match to the watchdog's exact NUDGE_TEXT.)
TRIMMED="${PROMPT#"${PROMPT%%[![:space:]]*}"}"

# #712 — classify the submission; only a genuine human prompt falls through to
# the clears below.
AUTO=""
if [ -z "$TRIMMED" ]; then
    AUTO="empty-prompt"
else
    case "$TRIMMED" in
        "<task-notification>"*)   AUTO="task-notification" ;;
        # #1397: a peer project's message (peer plugin) is not the owner.
        '<channel source="plugin:peer:'*) AUTO="peer-channel" ;;
        "lane-check: "*)          AUTO="machine-nudge-lane-check" ;;
        "stuck-check: "*)         AUTO="machine-nudge-stuck-check" ;;
        "bounce-backstop: "*)     AUTO="machine-nudge-bounce-backstop" ;;
        "gk-request backstop: "*) AUTO="machine-nudge-gk-request-backstop" ;;
        "goal-guard: "*)          AUTO="machine-nudge-goal-guard" ;;
        "nudge:"*)               AUTO="machine-nudge-batch" ;;
        "oauth-resume:"*)         AUTO="machine-nudge-oauth-resume" ;;
        "continue")               AUTO="machine-nudge-continue" ;;
    esac
fi

if [ -n "$AUTO" ]; then
    # A suppression is an explicit, logged decision — never silent (#134/#466
    # doctrine). Same log path + rotation shape as notify.log_delivery.
    log="$HOME/.claude/notify-delivery.log"
    { mkdir -p "$(dirname "$log")"; } 2>/dev/null || true
    size=$(stat -c %s "$log" 2>/dev/null || echo 0)
    case "$size" in ''|*[!0-9]*) size=0 ;; esac
    [ "$size" -gt 512000 ] && mv -f "$log" "$log.1" 2>/dev/null || true
    stamp=$(date -Iseconds 2>/dev/null || echo '?')
    { printf '%s skipped kind=promptclear key=%s reason=auto:%s\n' \
        "$stamp" "$SID" "$AUTO" >>"$log"; } 2>/dev/null || true
    exit 0
fi

rm -f "/tmp/claude-discord-lastq-${SID}" 2>/dev/null || true
rm -f "/tmp/claude-lastq-refs-${SID}" 2>/dev/null || true

# Presence marker: a REAL user prompt means the user is AT the terminal right
# now. stop-check-question-quality.sh reads its mtime and skips the phone-shape
# template enforcement while it is fresh (<10 min) — gating a live dialog
# re-printed questions + hook errors into the user's chat (the camera-box
# "Hruza", 2026-07-05). Automated submissions (task-notifications, machine
# nudges — the #712 classifier above) never reach this line, so an away
# session never looks "present".
touch "/tmp/claude-user-active-${SID}" 2>/dev/null || true

exit 0
