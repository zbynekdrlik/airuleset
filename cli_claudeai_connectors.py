"""#1405 — no claude.ai account connector on the shared-stream box.

claude.ai connectors (`mcp__claude_ai_*`) load from the logged-in claude.ai
ACCOUNT. The subdev streams run on pooled accounts, so a session could land on
one with the CEO's Odoo connector and read slovnormal PROD as uid 5 (owner
28.11.2026: streams never touch PROD outside the defined mechanism).

Claude Code reads `disableClaudeAiConnectors` from its managed sources, so ONE
root-owned drop-in under `/etc/claude-code/managed-settings.d/` turns them off
for every account on the box, whichever pooled account a session uses. The
host-scoped resource-guard leg installs it (`cli_resource_guards.guard_files`).
"""
import json

POLICY_PATH = "/etc/claude-code/managed-settings.d/40-airuleset-no-claudeai-connectors.json"


def render_policy() -> str:
    return json.dumps({"disableClaudeAiConnectors": True}, indent=2) + "\n"


def render_readback() -> str:
    """Bash for the apply script: the installed drop-in must still say true,
    else exit 4 (the loud-verify convention of the resource-guard leg)."""
    return (
        "grep -q '\"disableClaudeAiConnectors\": true' %s || "
        "{ echo '  resource-guards: claude.ai connector policy NOT in place (#1405)' >&2; exit 4; }"
        % POLICY_PATH
    )
