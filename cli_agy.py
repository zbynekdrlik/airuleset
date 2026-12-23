"""#1521 -- the airuleset rules and checks for `agy` (Antigravity CLI), beside Claude Code.

Owner, 22.12.2026: a project is switched from Claude Code to another AI program and
back without setting it up by hand. The sources stay the same: the modules of the
profile, `settings/hooks.json` with the scripts in `hooks/`, and the peer channel.
`install` writes for an account in AGY_ACCOUNTS one agy plugin,
`~/.gemini/config/plugins/airuleset/`:

- `rules/airuleset-<n>.md`: the modules without CLAUDE_ONLY_MODULES. agy cuts a rule
  file at 24,000 bytes and drops one without the `trigger` header (measured on dfb);
- `hooks.json`: every event goes to `agy/hook_adapter.py`, which runs the scripts that
  `checks_for` names;
- `mcp_config.json`: the peer channel with an inbox, `agy/peer_inbox.py`.

It also names `~/.claude/skills` in agy's `skills.json`. The two programs run from the
checkout, so a push refreshes them without an install.
"""
import json
import re
from pathlib import Path

REPO_DIR = Path(__file__).resolve().parent
AGY_ACCOUNTS = {"dfb": "dfb"}          # unix account: its project in the peer channel
PLUGIN = Path(".gemini/config/plugins/airuleset")
RULE_FILE_MAX = 20_000                 # bytes; agy cuts a file at 24,000
RULE_HEADER = "---\ntrigger: always_on\n---\n"

# These speak only about Claude Code: its models, commands, footer and subagents.
CLAUDE_ONLY_MODULES = {
    "modules/core/model-awareness.md", "modules/core/claude-code-tooling.md",
    "modules/core/statusline-vocabulary.md", "modules/core/subagent-continuation.md",
    "modules/core/salvage-before-discarding-work.md",
}

# agy's tool: (Claude's tool, {Claude's argument: agy's names for it})
TOOLS = {
    "run_command": ("Bash", {"command": ("CommandLine",)}),
    "read_file": ("Read", {"file_path": ("Path", "AbsolutePath")}),
    "view_file": ("Read", {"file_path": ("AbsolutePath", "Path")}),
    "glob": ("Glob", {"pattern": ("Pattern",), "path": ("Path", "SearchDirectory")}),
    "grep_search": ("Grep", {"pattern": ("Query",), "path": ("SearchPath", "Path")}),
}
_WRITE = ("Write", {"file_path": ("Path", "TargetFile"), "content": ("Content", "CodeContent")})
_EDIT = ("Edit", {"file_path": ("Path", "TargetFile"), "old_string": ("Target", "TargetContent"),
                  "new_string": ("Replacement", "ReplacementContent")})
TOOLS.update({"write_file": _WRITE, "write_to_file": _WRITE, "edit_file": _EDIT,
              "replace_file_content": _EDIT, "multi_replace_file_content": _EDIT})
MCP_TOOL = "call_mcp_tool"             # agy's one tool for every MCP server

# The checks of `settings/hooks.json` that agy does not run, by reason. A new hook is
# added here or to the list in tests/test_agy_1521.py; the test asks for the decision.
_CLAUDE = "reads or steers Claude Code itself"
_STREAM = "only for stream and gatekeeper boxes"
_ODOO = "only for the Odoo projects"
_REPORT = "the report check blocks wrongly most often (#1461); not in the first trial"
_OTHER = "agy's own tool for it has another shape"
NOT_FOR_AGY = {
    "block-model-fallback": _CLAUDE, "block-own-transcript-read": _CLAUDE,
    "block-subagent-bg-ci-poll": _CLAUDE, "block-ci-poll-repeat": _CLAUDE,
    "block-local-poll-repeat": _CLAUDE, "block-design-by-spoof": _CLAUDE,
    "block-worker-close-trigger": _CLAUDE,
    "nudge-module-context-cost": _CLAUDE, "nudge-old-builds": _CLAUDE, "post-record-subagent-bg-launch": _CLAUDE,
    "block-commit-without-design": _CLAUDE, "post-record-design-comment": _CLAUDE,
    "block-banned-model": _OTHER, "block-meeting-analysis-delegation": _OTHER, "pre-ask-auto-answer": _OTHER,
    "redact-vault-output": "agy does not hand a tool's result to the hook",
    "session-start-mcp-fleet": "reads the MCP servers from Claude Code's settings",
    "block-stream-direct-pr-merge": _STREAM, "block-gk-request-without-selfservice": _STREAM,
    "block-handoff-without-composer": _STREAM, "block-fork-no-merge-issue-close": _STREAM,
    "block-subdev-ssh-misuse": _STREAM, "stop-check-bounce-unhandled": _STREAM,
    "block-prod-write-without-notification-budget": _ODOO, "block-discuss-archive": _ODOO,
    "block-discuss-thread-name": _ODOO, "block-odoo-message-post-without-html": _ODOO,
    "block-client-board-doctrine": _ODOO, "stop-check-meeting-analysis": _ODOO,
    "stop-check-ci": _CLAUDE, "stop-check-prose-violations": _REPORT,
    "notify-discord-pending": "the owner reads agy in its own terminal", "notify-api-error": _CLAUDE,
}
_HOOK_RE = re.compile(r"/hooks/([\w-]+)\.sh")


def checks_for(event, tool="", source="startup"):
    """[(script name, seconds)] that agy runs for Claude's `event` and `tool`, in the
    order of `settings/hooks.json`."""
    doc = json.loads((REPO_DIR / "settings" / "hooks.json").read_text(encoding="utf-8"))
    target = source if event == "SessionStart" else tool
    out = []
    for group in doc.get("hooks", doc).get(event, []):
        matcher = group.get("matcher") or "*"
        if matcher != "*" and not re.fullmatch(matcher, target):
            continue
        for hook in group["hooks"]:
            name = _HOOK_RE.search(hook["command"]).group(1)
            if name not in NOT_FOR_AGY and name not in [n for n, _ in out]:
                out.append((name, int(hook.get("timeout") or 10)))
    return out


def rule_files(modules, read=lambda m: (REPO_DIR / m).read_text(encoding="utf-8")):
    """{file name: text}: the modules in their order, whole, as few files as fit."""
    parts, size = [[]], 0
    for m in modules:
        if m in CLAUDE_ONLY_MODULES:
            continue
        text = read(m).strip() + "\n"
        n = len(text.encode()) + 1
        if size + n > RULE_FILE_MAX and parts[-1]:
            parts.append([])
            size = 0
        parts[-1].append(text)
        size += n
    return {"airuleset-%d.md" % i: RULE_HEADER + "\n" + "\n".join(p) for i, p in enumerate(parts, 1) if p}


def _seconds(event, tools=("",)):
    """The longest an event can take: the scripts run side by side, eight at a time."""
    return 10 + max(sum(s for _, s in checks_for(event, t)) for t in tools)


def plugin_files(project, modules):
    """{path in the plugin: text} of the whole plugin."""
    run = "python3 -I %s/agy/%s" % (REPO_DIR, "%s")

    def step(program, seconds):
        return {"type": "command", "command": run % program, "timeout": seconds}

    claude_tools = sorted({t for t, _ in TOOLS.values()})
    tools = "|".join(sorted(TOOLS) + [MCP_TOOL])
    hooks = {"airuleset": {
        "SessionStart": [step("hook_adapter.py SessionStart", _seconds("SessionStart"))],
        "PreToolUse": [{"matcher": tools, "hooks": [
            step("hook_adapter.py PreToolUse", _seconds("PreToolUse", claude_tools))]}],
        "PostToolUse": [{"matcher": tools, "hooks": [
            step("hook_adapter.py PostToolUse", _seconds("PostToolUse", claude_tools))]}],
        "PreInvocation": [step("hook_adapter.py PreInvocation", _seconds("UserPromptSubmit"))],
        "Stop": [step("hook_adapter.py Stop", _seconds("Stop"))]}}
    peer = {"command": "python3",
            "args": ["-I", "%s/agy/peer_inbox.py" % REPO_DIR, "serve", "--project", project]}
    out = {"plugin.json": {"name": "airuleset"}, "hooks.json": hooks,
           "mcp_config.json": {"mcpServers": {"peer": peer}}}
    out = {k: json.dumps(v, indent=2) + "\n" for k, v in out.items()}
    out.update({"rules/" + k: v for k, v in rule_files(modules).items()})
    return out


def name_skills(config):
    """Add `~/.claude/skills` to agy's `skills.json`, once; every other entry stays."""
    path = config / "skills.json"
    doc = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    entries = doc.setdefault("entries", [])
    if any(str(e.get("path", "")).rstrip("/").endswith("/.claude/skills") for e in entries):
        return 0
    entries.append({"path": "~/.claude/skills"})
    path.write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")
    return 1


def install_step(modules, user, home=None):
    """Write the plugin for an account that uses agy; returns the lines to print."""
    if user not in AGY_ACCOUNTS:
        return []
    root = Path(home or Path.home()) / PLUGIN
    files = plugin_files(AGY_ACCOUNTS[user], modules)
    changed = 0
    for rel, text in files.items():
        p = root / rel
        if p.exists() and p.read_text(encoding="utf-8") == text:
            continue
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_name("." + p.name + ".tmp")
        tmp.write_text(text, encoding="utf-8")
        tmp.replace(p)
        changed += 1
    for old in (root / "rules").glob("airuleset-*.md"):      # fewer parts than last time
        if "rules/" + old.name not in files:
            old.unlink()
            changed += 1
    changed += name_skills(root.parent.parent)
    return ["  agy plugin: %s (%d files, %d changed)" % (root, len(files), changed)]
