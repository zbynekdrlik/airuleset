#!/usr/bin/env bash
set -euo pipefail

# Hook: SessionStart startup / resume / clear / compact -- THIN ADAPTER (#1423).
#
# A `fleet` MCP server that failed to connect at session start offers no tools,
# so no PostToolUse hook ever fires (#1422's gap). gates.mcpaccess start GETs the
# gateway's /healthz (4 s total, no proxy) and, when it is down, prints the
# conditional rule as SessionStart context. Silent when the gateway is up or the project has no fleet server.
# Fail-open on every error.
# Dry-run: echo '{"hook_event_name":"SessionStart","cwd":"'"$PWD"'"}' | bash <this hook>

_MF_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" 2>/dev/null && pwd)"
_MF_ROOT="$(dirname "$_MF_DIR")"
command -v python3 &>/dev/null || exit 0
env PYTHONPATH="${_MF_ROOT}${PYTHONPATH:+:$PYTHONPATH}" \
    python3 -P -m gates.mcpaccess start 2>/dev/null || true
exit 0
