#!/usr/bin/env bash
set -euo pipefail

# Hook: PostToolUse + PostToolUseFailure (Bash matcher) -- THIN ADAPTER (#1506).
# On a nearly full disk it tells the session that compiles which build folders its
# account holds. All logic is in gates/buildnote.py. Exit 0 always: it informs.
# Cheap path: a payload without the word cargo ends here, before python.
HOOK_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PAYLOAD=$(cat)
case "$PAYLOAD" in *cargo*) ;; *) exit 0 ;; esac
PYTHONPATH="$(dirname "$HOOK_DIR")${PYTHONPATH:+:$PYTHONPATH}" python3 -P -m gates.buildnote <<<"$PAYLOAD" ||
    echo "nudge-old-builds: no note (python exited $?)" >&2
exit 0
