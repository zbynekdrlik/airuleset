#!/usr/bin/env bash
set -euo pipefail

# Hook: Stop -- a failed MCP machine access must reach the owner (#1422).
#
# THIN ADAPTER: gates.mcpaccess stop reads the per-session failures that
# mcp-access-record.sh stored. While one is unreported, a final message without
# `❓ NEEDS YOU` / `❓ ASKED` is refused (exit 2); a question marks them reported.
# stop_hook_active allows, so it never wedges. Fail-open on every error.
# Dry-run: echo '{"session_id":"x","last_assistant_message":"✅ DONE: x"}' | bash <this hook>

_SMA_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" 2>/dev/null && pwd)"
_SMA_ROOT="$(dirname "$_SMA_DIR")"
command -v python3 &>/dev/null || exit 0
_SMA_RC=0
env PYTHONPATH="${_SMA_ROOT}${PYTHONPATH:+:$PYTHONPATH}" \
    python3 -P -m gates.mcpaccess stop 1>&2 || _SMA_RC=$?
if [ "$_SMA_RC" -eq 2 ]; then
    _SMA_LOG_LIB="${_SMA_DIR}/lib_hook_block_log.sh"
    # shellcheck source=/dev/null
    [ -r "$_SMA_LOG_LIB" ] && . "$_SMA_LOG_LIB"
    type log_hook_block >/dev/null 2>&1 \
        && log_hook_block "stop-check-mcp-access" "unreported MCP machine access failure"
    exit 2
fi
exit 0
