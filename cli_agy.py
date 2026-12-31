"""#1521 -- the airuleset rules and checks for `agy` (Antigravity CLI), beside Claude Code.

Owner, 22.12.2026: a project is switched from Claude Code to another AI program and
back without setting it up by hand (the step: docs/switch-to-agy.md). The sources stay the same: the modules of the
profile, `settings/hooks.json` with the scripts in `hooks/`, and the peer channel.
`install` writes for an account in AGY_ACCOUNTS one agy plugin,
`~/.gemini/config/plugins/airuleset/`:

- `rules/airuleset-<n>.md`: the modules without CLAUDE_ONLY_MODULES. agy cuts a rule
  file at 24,000 bytes and drops one without the `trigger` header (measured on dfb);
- `rules/airuleset-project.md`: the `CLAUDE.md` of a project that has no file agy reads itself (#1639);
- `hooks.json`: every event goes to `agy/hook_adapter.py`, which runs the scripts that
  `checks_for` names;
- `mcp_config.json`: the peer channel with an inbox, `agy/peer_inbox.py`, where the project
  has links, and the browser (`playwright`) of `~/.claude.json`.

The project's own hooks run too (`project_checks`), read when they are needed. Install also names
`~/.claude/skills` and the project's skills in agy's `skills.json` and the footer `agy/statusline.py`
in its `settings.json`. The programs run from the checkout, so a push refreshes them
without an install. `cli_switch.py` ends one program in a window and starts the other.
"""
import json
import os
import re
import shlex
import subprocess
from datetime import datetime
from pathlib import Path

REPO_DIR = Path(__file__).resolve().parent
# unix account: (its project in the peer channel, None without links; the project's folder in the home)
AGY_ACCOUNTS = {"dfb": ("dfb", "devel/dfb"), "songplayer": ("songplayer", "devel/songplayer"),
                "david5": (None, "devel/odoo/odoo-erp")}
PLUGIN = Path(".gemini/config/plugins/airuleset")
_SOURCE = ". " + shlex.quote(str(REPO_DIR / "agy/start.sh"))     # the function `agy`, for a shell
LINE = _SOURCE + " && \\agy"            # starts it in a window; the backslash passes an alias of that name
BASHRC = _SOURCE + "  # airuleset #1631\n"
ERROR_SECONDS = 60                     # before the next try after a failed model call
LOOP_SECONDS = 200                     # what `agy/loop.py` may take to ask what is left
PROJECT_HOOK_MAX = 120                 # seconds for a hook of the project; Claude Code's default is 600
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
# For whom a check is meant (a stream, an Odoo project) is no reason: it finds that out itself.
_CLAUDE = "reads or steers Claude Code itself"
_WORKER = "acts only in a worker subagent of Claude Code"
_OTHER = "agy's own tool for it has another shape"
NOT_FOR_AGY = {
    "block-model-fallback": _CLAUDE, "block-own-transcript-read": _CLAUDE,
    "block-subagent-bg-ci-poll": _CLAUDE, "block-ci-poll-repeat": _CLAUDE,
    "block-local-poll-repeat": _CLAUDE, "block-design-by-spoof": _CLAUDE,
    "block-worker-close-trigger": _CLAUDE,
    "nudge-module-context-cost": _CLAUDE, "nudge-old-builds": _CLAUDE, "post-record-subagent-bg-launch": _CLAUDE,
    "block-commit-without-design": _WORKER, "post-record-design-comment": _WORKER,
    "block-banned-model": _OTHER, "block-meeting-analysis-delegation": _OTHER,
    "session-start-mcp-fleet": "reads the MCP servers from Claude Code's settings",
    "stop-check-ci": _CLAUDE,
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


def meant(matcher, target):
    """Claude Code's rule for a matcher: names in a list, or a regular expression found anywhere in the name."""
    if matcher in ("", "*"):
        return True
    if re.fullmatch(r"[\w ,|-]*", matcher):
        return target in re.split(r"\s*[,|]\s*", matcher.strip())
    return re.search(matcher, target) is not None


def project_checks(project, event, target):
    """([(command, seconds, a late one refuses, a broken one refuses)], [what could not be read]): the hooks that
    the project's own settings name for Claude's `event`; `target` is the tool, at SessionStart the source, "" for
    an event that knows no matcher. Not known here: `if`, `async` and the decision `ask`."""
    out, trouble = [], []
    for name in ("settings.json", "settings.local.json"):
        path, odd = Path(project) / ".claude" / name, []
        if not path.is_file():
            continue
        try:
            groups = list((json.loads(path.read_text(encoding="utf-8")).get("hooks") or {}).get(event) or [])
        except (OSError, ValueError, AttributeError, TypeError) as e:
            groups, odd = [], [type(e).__name__]
        for group in groups:
            try:
                for h in group["hooks"] if not target or meant(group.get("matcher") or "", target) else []:
                    if h.get("type") != "command":
                        continue
                    wants, strict = int(h.get("timeout") or 600), h.get("onFailure") == "block" and event != "Stop"
                    if not h["command"].strip():
                        raise ValueError("no command")
                    out.append((h["command"], min(wants, PROJECT_HOOK_MAX),
                                strict or event == "PreToolUse" and wants > PROJECT_HOOK_MAX, strict))
            except (ValueError, AttributeError, KeyError, TypeError, OverflowError, re.error) as e:
                odd.append("%s: %s" % (type(e).__name__, e))
        if odd:
            trouble.append("Not every guard named in %s runs, it cannot be read (%s). Repair it." % (path, "; ".join(odd)[:200]))
    return out, trouble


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


def project_text(project):
    """The project's `CLAUDE.md` as a rule file, "" when agy finds the project's instructions itself or there are none.
    A rule stays when agy compacts the conversation; a copy handed over at the start would be lost with it."""
    main = project / "CLAUDE.md"
    if not main.is_file() or any((project / name).exists() for name in ("AGENTS.md", "GEMINI.md")):
        return ""
    text = main.read_bytes()
    more = "" if len(text) <= RULE_FILE_MAX else "\n[… the rest is in the file itself, read it]\n"
    return "%s\nThe instructions of this project, a copy of %s from the last install of airuleset:\n\n%s%s" % (
        RULE_HEADER, main, text[:RULE_FILE_MAX].decode("utf-8", "ignore"), more)


def _seconds(event, tools=("",)):
    """The longest an event can take: the scripts run side by side, eight at a time."""
    return 10 + max(PROJECT_HOOK_MAX, *(sum(s for _, s in checks_for(event, t)) for t in tools))


def plugin_files(project, modules, browser=None):
    """{path in the plugin: text} of the whole plugin; `browser` is Claude Code's entry for playwright."""
    run = "python3 -I %s/agy/%s" % (REPO_DIR, "%s")

    def step(program, seconds):
        return {"type": "command", "command": run % program, "timeout": seconds}

    claude_tools = sorted({t for t, _ in TOOLS.values()})
    tools = "|".join(sorted(TOOLS) + [MCP_TOOL])
    hooks = {"airuleset": {
        "SessionStart": [step("hook_adapter.py SessionStart", _seconds("SessionStart"))],
        "PreToolUse": [{"matcher": tools, "hooks": [
            step("hook_adapter.py PreToolUse", _seconds("PreToolUse", claude_tools))]}],
        "PostToolUse": [{"matcher": "*", "hooks": [      # a key may stand in the output of any tool
            step("hook_adapter.py PostToolUse", _seconds("PostToolUse", claude_tools))]}],
        "PreInvocation": [step("hook_adapter.py PreInvocation", _seconds("UserPromptSubmit"))],
        "Stop": [step("hook_adapter.py Stop", _seconds("Stop") + LOOP_SECONDS)]}}
    servers = {"playwright": browser} if browser else {}
    if project:
        servers["peer"] = {"command": "python3",
                           "args": ["-I", "%s/agy/peer_inbox.py" % REPO_DIR, "serve", "--project", project]}
    out = {"plugin.json": {"name": "airuleset"}, "hooks.json": hooks, "mcp_config.json": {"mcpServers": servers}}
    out = {k: json.dumps(v, indent=2) + "\n" for k, v in out.items()}
    out.update({"rules/" + k: v for k, v in rule_files(modules).items()})
    return out


def browser_of(home):
    """Claude Code's entry for playwright, None when the account has none."""
    path = home / ".claude.json"
    doc = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    servers = doc.get("mcpServers") if isinstance(doc, dict) else None
    entry = servers.get("playwright") if isinstance(servers, dict) else None
    return entry if isinstance(entry, dict) else None


def name_skills(config, folders, home):
    """Add the folders to agy's `skills.json`, each once however it is written; every other entry stays."""
    path = config / "skills.json"
    doc = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    entries = doc.setdefault("entries", [])

    def real(name):
        return os.path.realpath(re.sub(r"\A~(?=/)", lambda _m: str(home), str(name)))
    there = [real(e.get("path", "")) for e in entries]
    new = [{"path": f} for f in folders if real(f) not in there]
    if not new:
        return 0
    entries += new
    return _replace(path, json.dumps(doc, indent=2) + "\n")


def _replace(path, text):
    """Write a file of the owner whole or not at all; its rights stay, a link stays one."""
    path = Path(os.path.realpath(path))
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".airuleset.tmp")
    tmp.touch(mode=0o600)
    tmp.write_bytes(text.encode())     # line ends stay as they are
    tmp.chmod(path.stat().st_mode & 0o777 if path.exists() else 0o600)
    tmp.replace(path)
    return 1


def set_footer(settings):
    """Our footer in agy's `settings.json`, unless the owner has another one there; dfb's first one was a copy of ours."""
    doc = json.loads(settings.read_text(encoding="utf-8")) if settings.exists() else {}
    ours = {"type": "command", "command": "python3 -I %s/agy/statusline.py" % REPO_DIR, "enabled": True}
    has = doc.get("statusLine")
    if has == ours or has and "airuleset" not in str(has) and "/.gemini/config/statusline/" not in str(has):
        return 0
    return _replace(settings, json.dumps({**doc, "statusLine": ours}, indent=2) + "\n")


def quota_reset(model, ask=subprocess.run):
    """When the used-up quota for `model` comes back (epoch), 0 when some is left or nobody knows."""
    try:
        # without the function: at the timeout only the process that was started is ended
        p = ask(["env", "-u", "SSH_CONNECTION", "-u", "SSH_CLIENT", "-u", "SSH_TTY", str(Path.home() / ".local/bin/agy"), "usage", "--json"],
                capture_output=True, text=True, timeout=60)
        groups = json.loads(p.stdout)["command"]["data"]["groups"]
        buckets = [b for g in groups for b in g["buckets"]]
        mine = [b for b in buckets if b["id"].split("-")[0].lower() in model.lower()] or buckets
        return max((datetime.fromisoformat(b["reset_time"].replace("Z", "+00:00")).timestamp()
                    for b in mine if b["remaining_fraction"] <= 0.001), default=0)
    except (OSError, subprocess.TimeoutExpired, ValueError, KeyError, TypeError):
        return 0


def set_command(bashrc):
    """The person's `agy` finds the sign-in too."""
    text = bashrc.read_bytes().decode() if bashrc.exists() else ""
    if BASHRC in text:
        return 0
    kept = "".join(ln for ln in re.findall(r"[^\n]*\n|[^\n]+", text) if not ln.endswith("# airuleset #1631\n"))
    return _replace(bashrc, kept + "\n" * (kept != "" and not kept.endswith("\n")) + BASHRC)


def install_step(modules, user, home=None):
    """Write the plugin for an account that uses agy; returns the lines to print."""
    if user not in AGY_ACCOUNTS:
        return []
    home, trouble, browser = Path(home or Path.home()), [], None
    root, (project, folder) = home / PLUGIN, AGY_ACCOUNTS[user]
    try:
        browser = browser_of(home)
    except (OSError, ValueError) as e:
        trouble.append("  ⚠ agy: no browser, %s cannot be read: %r" % (home / ".claude.json", e))
    files = plugin_files(project, modules, browser)
    try:
        text = project_text(home / folder)
        files.update({"rules/airuleset-project.md": text} if text else {})
    except OSError as e:
        trouble.append("  ⚠ agy: the project's instructions are missing: %r" % e)
    skills = ["~/.claude/skills"] + ["~/%s/.claude/skills" % folder] * (home / folder / ".claude/skills").is_dir()
    changed = 0
    for rel, text in files.items():
        p = root / rel
        if p.exists() and p.read_text(encoding="utf-8") == text:
            continue
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_name("." + p.name + ".tmp")
        tmp.unlink(missing_ok=True)         # one left over could have other rights
        tmp.touch(mode=0o600)
        tmp.write_text(text, encoding="utf-8")
        tmp.replace(p)
        changed += 1
    for old in (root / "rules").glob("airuleset-*.md"):      # fewer parts than last time
        if "rules/" + old.name not in files:
            old.unlink()
            changed += 1
    for step, path in ((lambda config: name_skills(config, skills, home), root.parent.parent), (set_footer, home / ".gemini/antigravity-cli/settings.json"), (set_command, home / ".bashrc")):
        try:
            changed += step(path)
        except Exception as e:  # noqa: BLE001 -- a file the owner wrote in his own way must not stop the install
            trouble.append("  ⚠ agy: %s left as it is: %r" % (path, e))
    return ["  agy plugin: %s (%d files, %d changed)" % (root, len(files), changed), *trouble]
