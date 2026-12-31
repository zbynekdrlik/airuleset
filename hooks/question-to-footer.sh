#!/usr/bin/env bash
set -euo pipefail

# Hook: Stop. Writes the session's heartbeat and puts a question to the owner into the
# footer's `U` (question_footer.py, #1648). Prints nothing and always ends with 0: it runs
# beside the stop-check gates and decides nothing.

INPUT=$(cat)
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

PYTHONPATH="$REPO" python3 -P -m watchdog.session_status --event stop <<<"$INPUT" >/dev/null 2>&1 || true

# The sign as it is or as JSON may write it; most turns have none.
case "$INPUT" in
    *❓*|*\\u2753*) PYTHONPATH="$REPO" python3 -P -m question_footer <<<"$INPUT" >/dev/null || true ;;
esac
exit 0
