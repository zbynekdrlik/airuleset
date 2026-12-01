"""gates.mcpaccess -- #1422: a failed MCP access to a machine reaches the owner.

THE INCIDENT (owner, 1.12.2026): project sessions hit failed remoteos MCP
access (per-machine servers 503 / ConnectError, machines unreachable through
the fleet gateway), mentioned it in passing and kept working, or reached the
machine through another PC. The owner learned of it by chance. The rule
(``modules/deploy/mcp-error-handling.md``) makes such a failure a blocker: the
session asks the owner a ``❓`` question, tells remoteos-mcp, and never hides it.

TWO MODES (stdin = the hook payload):

``record`` -- PostToolUse + PostToolUseFailure, matcher ``mcp__.*``
(``hooks/mcp-access-record.sh``). A call to a MACHINE server (every ``mcp__``
server except ``NON_MACHINE_PREFIXES``) FAILED when its error/response text
matches ``FAIL_RE`` AND either the call is flagged (PostToolUseFailure, or an
``isError`` response) or it names one machine (``tool_input.machine``). A
listing such as ``ListMachines`` names no machine and is not flagged, so its
per-machine status lines never count. A failure is stored under ``<server>``
or ``<server>:<machine>`` in ``<state dir>/<session_id>.json`` and the rule is
printed to stderr with exit 2 (Claude Code shows it to the model). A later
success on the same target removes the entry.

``stop`` -- Stop (``hooks/stop-check-mcp-access.sh``). ``stop_hook_active`` →
allow (never wedges). Entries younger than ``MAX_AGE_S`` and not yet reported:
a final message with ``❓ NEEDS YOU`` or ``❓ ASKED`` marks them reported and
passes; any other message is refused (exit 2) with the targets and errors.

State dir: ``$AIRULESET_MCP_ACCESS_DIR`` or ``~/.claude/mcp-access``.
FAIL-OPEN: bad payload, unreadable state, any exception → a stderr note + exit 0.
STDLIB ONLY.
"""
import json
import os
import re
import sys
import time

NON_MACHINE_PREFIXES = ("mcp__plugin_", "mcp__claude_ai_", "mcp__playwright__",
                        "mcp__easel__", "mcp__ide__")
FAIL_RE = re.compile(
    r"ConnectError|ConnectTimeout|ConnectionRefused|Connection refused|ECONNREFUSED"
    r"|unreachable through the gateway|upstream_unreachable|\b503\b"
    r"|No such tool available: mcp__|MCP server .{0,40}(?:failed|not connected)",
    re.IGNORECASE)
QUESTION_RE = re.compile(r"❓\s*(?:NEEDS YOU|ASKED)\b")
MAX_AGE_S = 86400
ERR_MAX = 200

RULE = (
    "MCP access to {targets} FAILED ({errors}). Rule mcp-error-handling.md (#1422): "
    "this is a BLOCKER for work that needs that machine. In this turn: stop that work; "
    "ask the owner a ❓ question (machine, exact error, what is blocked; `❓ ASKED` + "
    "other work only when independent work exists); tell remoteos-mcp (owns the gateway) "
    "with peer_send. Do NOT reach the machine another way (another PC, a relay, an ssh "
    "hop, another address) and do not carry on without it until the owner answers.")


def state_dir():
    return os.environ.get("AIRULESET_MCP_ACCESS_DIR") or os.path.expanduser("~/.claude/mcp-access")


def _path(sid):
    safe = re.sub(r"[^A-Za-z0-9_.-]", "_", sid)[:120] or "unknown"
    return os.path.join(state_dir(), safe + ".json")


def load(sid):
    p = _path(sid)
    if not os.path.exists(p):
        return {}
    with open(p) as f:
        d = json.load(f)
    return d if isinstance(d, dict) else {}


def save(sid, state):
    os.makedirs(state_dir(), exist_ok=True)
    p = _path(sid)
    if not state:
        if os.path.exists(p):
            os.remove(p)
        return
    tmp = p + ".tmp"
    with open(tmp, "w") as f:
        json.dump(state, f)
    os.replace(tmp, p)


def _text(v):
    if isinstance(v, str):
        return v
    return json.dumps(v, ensure_ascii=False, default=str)


def target_of(payload):
    tool = payload.get("tool_name") or ""
    if not tool.startswith("mcp__") or tool.startswith(NON_MACHINE_PREFIXES):
        return None, None
    server = tool.split("__")[1] if tool.count("__") >= 2 else tool[5:]
    ti = payload.get("tool_input") if isinstance(payload.get("tool_input"), dict) else {}
    machine = ti.get("machine")
    if isinstance(machine, str) and machine:
        return server + ":" + machine, True
    return server, False


def failure_text(payload, names_machine):
    resp = payload.get("tool_response")
    flagged = (payload.get("hook_event_name") == "PostToolUseFailure"
               or (isinstance(resp, dict) and resp.get("isError") is True))
    text = _text(payload.get("error") or "") + " " + _text(resp if resp is not None else "")
    if (flagged or names_machine) and FAIL_RE.search(text):
        return " ".join(text.split())[:ERR_MAX]
    return None


def record(payload):
    target, names_machine = target_of(payload)
    if not target:
        return 0
    sid = str(payload.get("session_id") or "unknown")
    state = load(sid)
    err = failure_text(payload, names_machine)
    if err is None:
        if target in state:
            del state[target]
            save(sid, state)
        return 0
    state[target] = {"error": err, "ts": time.time(), "reported": False}
    save(sid, state)
    sys.stderr.write(RULE.format(targets=target, errors=err) + "\n")
    return 2


def stop(payload):
    if payload.get("stop_hook_active"):
        return 0
    sid = str(payload.get("session_id") or "unknown")
    state = load(sid)
    now = time.time()
    fresh = {k: v for k, v in state.items()
             if isinstance(v, dict) and now - float(v.get("ts", 0)) < MAX_AGE_S}
    open_ = {k: v for k, v in fresh.items() if not v.get("reported")}
    if fresh != state:
        save(sid, fresh)
    if not open_:
        return 0
    if QUESTION_RE.search(payload.get("last_assistant_message") or ""):
        for v in open_.values():
            v["reported"] = True
        save(sid, fresh)
        return 0
    sys.stderr.write("BLOCKED (#1422): " + RULE.format(
        targets=", ".join(sorted(open_)),
        errors="; ".join(v.get("error", "")[:80] for v in open_.values())) + "\n")
    return 2


def main(argv):
    mode = argv[1] if len(argv) > 1 else ""
    try:
        payload = json.loads(sys.stdin.read() or "{}")
        if not isinstance(payload, dict):
            return 0
        if mode == "record":
            return record(payload)
        if mode == "stop":
            return stop(payload)
    except Exception as exc:  # fail open: a broken gate must never block a session
        sys.stdout.write("mcpaccess: fail-open (%s: %s)\n" % (type(exc).__name__, exc))
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
