# shellcheck shell=bash
# SOURCED, never executed — airuleset #740. (No shebang: this is a library for
# the two hooks that fingerprint a delivered question into
# ~/.claude/notify-delivery.log; they already run under `set -euo pipefail`, so
# re-declaring shell options here would reach into every caller.)
#
# The fingerprint of a question in the delivery log, for stop-check-question-quality.sh
# (#740: the refused repeat of an asked question) (lib-presence.sh
# single-source pattern).
#
# _qhash <text>  ->  a short, stable hex fingerprint (sha1 where present, cksum
#                    portable fallback), first 8 hex chars. Used ONLY for log
#                    identity, never a decision.
_qhash() {
    printf '%s' "${1:-}" | { sha1sum 2>/dev/null || cksum; } \
        | tr -cd '0-9a-fA-F' | cut -c1-8
}
