#!/usr/bin/env bash
set -euo pipefail

# Hook: PreToolUse(Bash) — BLOCK a netaudio CHANGE (channel/device rename,
# subscription add/remove, preset load) outside the dcontroller account (#1402).
# Dante names, grouping and patching belong to dcontroller (owner 27.11.2026,
# rules/dante-naming.md); the injected rule alone did not stop the 28.11.
# rename that cut PP's handheld audio. hooks/dante_change_guard.py is the
# classifier and documents each shape. Reads always pass; a command carrying
# `# airuleset:dante-ok dcontroller#<N>` applies a layout dcontroller gave.
# Reads `.tool_input.command` on STDIN; exit 2 = block (reason on STDERR),
# exit 0 = allow. A classifier malfunction FAILS OPEN.

INPUT=$(cat)
case "$INPUT" in
    *netaudio*) ;;
    *) exit 0 ;;
esac

ME=$(id -un 2>/dev/null || true)
HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)

RC=0
REASON=$(printf '%s' "$INPUT" | python3 "$HERE/dante_change_guard.py" "$ME") || RC=$?
[ "$RC" -eq 2 ] || exit 0
printf '%s\n' "$REASON" >&2
exit 2
