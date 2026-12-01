#!/usr/bin/env bash
set -euo pipefail

# Hook: PostToolUse + PostToolUseFailure (matcher mcp__.*) -- THIN ADAPTER (#1422).
#
# Owner 1.12.2026: sessions mentioned a failed remoteos MCP access in passing and
# kept working. gates.mcpaccess records a connection failure to a MACHINE server
# per session (a later success clears it) and prints the rule (exit 2: Claude Code
# shows stderr to the model). stop-check-mcp-access.sh then refuses a final message
# without a question while the failure is unreported. Fail-open on every error.
# Dry-run: echo '{"hook_event_name":"PostToolUseFailure","session_id":"x","tool_name":"mcp__win-a__Shell","error":"ConnectError"}' | bash <this hook>

_MA_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" 2>/dev/null && pwd)"
_MA_ROOT="$(dirname "$_MA_DIR")"
command -v python3 &>/dev/null || exit 0
_MA_RC=0
env PYTHONPATH="${_MA_ROOT}${PYTHONPATH:+:$PYTHONPATH}" \
    python3 -P -m gates.mcpaccess record 1>&2 || _MA_RC=$?
[ "$_MA_RC" -eq 2 ] && exit 2
exit 0
