"""gates.mcpaccess -- #1422: a failed MCP access to a machine reaches the owner.

THE INCIDENT (owner, 1.12.2026): project sessions hit failed remoteos MCP
access (per-machine servers 503 / ConnectError, machines unreachable through
the fleet gateway), mentioned it in passing and kept working, or reached the
machine through another PC. The owner learned of it by chance. The rule
(``modules/deploy/mcp-error-handling.md``) makes such a failure a blocker: the
session asks the owner a ``❓`` question, tells remoteos-mcp, and never hides it.

TWO MODES (stdin = the hook payload):

``record`` -- PostToolUse + PostToolUseFailure, matcher ``mcp__.*``
(``hooks/mcp-access-record.sh``). Only MACHINE servers count (``MACHINE_RE``:
``fleet``, ``remoteos*``, ``win-*``, ``linux-*``). A call FAILED when it is a
PostToolUseFailure whose error matches ``FAIL_RE`` (connection, timeout, DNS),
or when a successful call names one machine (``tool_input.machine``) and its
response carries the GATEWAY's own error shape (``GATEWAY_RE``): command output
from a reachable machine ("Connection refused" from curl) never counts, and a
listing such as ``ListMachines`` names no machine. A failure is stored under
``<server>`` or ``<server>:<machine>`` in ``<state dir>/<session_id>.json``
(flock + unique temp file; a corrupt file reads as empty) and the rule is
printed to stderr with exit 2 (Claude Code shows it to the model). Only a later
SUCCESS (PostToolUse) on the same target removes the entry. No session_id →
nothing is recorded.
#1443: a failure that is ONLY the target switched off (``only_offline``: an
``[offline]`` sentence of remoteos-mcp#158 names it, and the text outside the
offline sentences shows no fault) is a stderr note + exit 0, never stored.

``stop`` -- Stop (``hooks/stop-check-mcp-access.sh``). ``stop_hook_active`` →
allow (never wedges). Entries younger than ``MAX_AGE_S`` and not yet reported:
a final message with ``❓ NEEDS YOU`` or ``❓ ASKED`` marks them reported and
passes; any other message is refused (exit 2) ONCE per entry (``blocked``), so
an owner who says "carry on" is not nagged for a day.

``start`` -- SessionStart startup/resume (``hooks/session-start-mcp-fleet.sh``,
#1423). A server that failed to connect at start offers no tools, so no call
fires ``record``. Every project is fleet_only since 6.12.2026, so ``start``
finds the session's ``fleet`` server (local, project, user scope, as Claude
Code resolves it), GETs ``<scheme>://<host>/healthz`` (no proxy, 4 s total) and,
unless it reads HTTP 200 + ``"status": "ok"``, prints the rule as conditional
SessionStart context ("if your work needs a machine"). It stores NO state: nobody knows yet that the work needs a
machine; a real failing call then goes through ``record``/``stop``.
Subagents share the parent's session_id; only the parent's Stop is checked.

State dir: ``$AIRULESET_MCP_ACCESS_DIR`` or ``~/.claude/mcp-access``.
FAIL-OPEN: bad payload, unreadable state, any exception → a stderr note + exit 0.
STDLIB ONLY.
"""
import fcntl
import json
import os
import re
import sys
import tempfile
import time

MACHINE_RE = re.compile(r"^(?:fleet|remoteos[\w-]*|win-[\w.-]+|linux-[\w.-]+)$", re.IGNORECASE)
FAIL_RE = re.compile(
    r"ConnectError|ConnectTimeout|ConnectionRefused|Connection refused|ECONNREFUSED"
    r"|ETIMEDOUT|ENOTFOUND|EHOSTUNREACH|ENETUNREACH|fetch failed|timed out"
    r"|unreachable through the gateway|upstream_unreachable|\b50[234]\b"
    r"|No such tool available: mcp__|MCP server .{0,40}(?:failed|not connected)",
    re.IGNORECASE)
# #1461: the machine answered and ran the command; only the command took too long.
COMMAND_TIMEOUT_RE = re.compile(r"\bcommand timed out after \d+", re.IGNORECASE)
GATEWAY_RE = re.compile(r"unreachable through the gateway|upstream_unreachable", re.IGNORECASE)
# #1443: remoteos-mcp#158 tags a machine that gives no answer (switched off) [offline].
# Only the sentence HEAD is cut out; its wording after the tag holds no fault word,
# so any fault anywhere else in the text (same line, tool response, a 50x) remains.
OFFLINE_RE = re.compile(
    r"Machine '(?P<m>[^'\n]+)' is unreachable through the gateway[^\[\n]{0,60}\[offline\]",
    re.IGNORECASE)
OFFLINE_NOTE = ("MCP: {target} is switched off (gateway: [offline]). Not a blocker and not "
                "an owner question (#1443): say it in your reply; never reach it another way.")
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
        raw = f.read()
    try:
        d = json.loads(raw)
    except ValueError:
        sys.stdout.write("mcpaccess: corrupt state %s read as empty\n" % p)
        return {}
    return d if isinstance(d, dict) else {}


def save(sid, state):
    p = _path(sid)
    if not state:
        if os.path.exists(p):
            os.remove(p)
        return
    fd, tmp = tempfile.mkstemp(dir=state_dir(), prefix=".mcpaccess-", suffix=".tmp")
    with os.fdopen(fd, "w") as f:
        json.dump(state, f)
    os.replace(tmp, p)


class _Lock:
    """One flock per session file, so parallel MCP calls never lose an entry."""

    def __init__(self, sid):
        os.makedirs(state_dir(), exist_ok=True)
        self.path = _path(sid) + ".lock"

    def __enter__(self):
        self.fh = open(self.path, "a")
        fcntl.flock(self.fh, fcntl.LOCK_EX)
        return self

    def __exit__(self, *exc):
        fcntl.flock(self.fh, fcntl.LOCK_UN)
        self.fh.close()


def _text(v):
    if isinstance(v, str):
        return v
    return json.dumps(v, ensure_ascii=False, default=str)


def target_of(payload):
    tool = payload.get("tool_name") or ""
    if not tool.startswith("mcp__") or tool.count("__") < 2:
        return None, None
    server = tool.split("__")[1]
    if not MACHINE_RE.match(server):
        return None, None
    ti = payload.get("tool_input") if isinstance(payload.get("tool_input"), dict) else {}
    machine = ti.get("machine")
    if isinstance(machine, str) and machine:
        return server + ":" + machine, True
    return server, False


def is_failure_event(payload):
    return payload.get("hook_event_name") == "PostToolUseFailure"


def failure_text(payload, names_machine):
    if is_failure_event(payload):
        text = _text(payload.get("error") or "") + "\n" + _text(payload.get("tool_response") or "")
        rx = FAIL_RE
    elif names_machine:
        text = _text(payload.get("tool_response") or "")
        rx = GATEWAY_RE
    else:
        return None
    if rx.search(COMMAND_TIMEOUT_RE.sub(" ", text)):
        return " ".join(text.split())
    return None


def only_offline(text, target):
    """True when the failure is ONLY the target machine switched off: an [offline]
    sentence names it, and nothing outside the offline sentences reads as a fault."""
    machine = target.split(":", 1)[-1].lower()
    hits = list(OFFLINE_RE.finditer(text))
    if not any(h.group("m").lower() == machine for h in hits):
        return False
    return not FAIL_RE.search(OFFLINE_RE.sub(" ", text))


def record(payload):
    target, names_machine = target_of(payload)
    if not target:
        return 0
    sid = str(payload.get("session_id") or "")
    if not sid:
        return 0
    err = failure_text(payload, names_machine)
    if err is not None and only_offline(err, target):
        sys.stderr.write(OFFLINE_NOTE.format(target=target) + "\n")
        return 0
    err = err[:ERR_MAX] if err is not None else None
    with _Lock(sid):
        state = load(sid)
        if err is None:
            if target in state and not is_failure_event(payload):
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
    sid = str(payload.get("session_id") or "")
    if not sid:
        return 0
    asked = bool(QUESTION_RE.search(payload.get("last_assistant_message") or ""))
    with _Lock(sid):
        state = load(sid)
        now = time.time()
        fresh = {k: v for k, v in state.items()
                 if isinstance(v, dict) and now - float(v.get("ts", 0)) < MAX_AGE_S}
        open_ = {k: v for k, v in fresh.items()
                 if not v.get("reported") and not v.get("blocked")}
        for v in open_.values():
            v["reported" if asked else "blocked"] = True
        if fresh != state or open_:
            save(sid, fresh)
    if not open_ or asked:
        return 0
    sys.stderr.write("BLOCKED (#1422): " + RULE.format(
        targets=", ".join(sorted(open_)),
        errors="; ".join(v.get("error", "")[:80] for v in open_.values())) + "\n")
    return 2


START_RULE = (
    "MCP fleet gateway {url} is DOWN at session start ({error}). If your work needs a "
    "machine (rule mcp-error-handling.md, #1423): that work is blocked; ask the owner a "
    "❓ question (exact error, what is blocked) and tell remoteos-mcp (owns the gateway) "
    "with peer_send. Never reach a machine another way (another PC, a relay, an ssh hop).")


def _fleet_server(cwd, home):
    """The session's ``fleet`` server entry: local scope (``~/.claude.json``
    ``projects[cwd]``) over project (``<cwd>/.mcp.json``) over user scope, as Claude
    Code resolves it; None when no scope declares one."""
    def load(path):
        try:
            data = json.load(open(path))
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def fleet_in(data):
        servers = data.get("mcpServers") if isinstance(data, dict) else None
        return servers.get("fleet") if isinstance(servers, dict) else None
    user = load(os.path.join(home, ".claude.json"))
    projects = user.get("projects") if isinstance(user.get("projects"), dict) else {}
    for data in (projects.get(cwd) if cwd else None,
                 load(os.path.join(cwd, ".mcp.json")) if cwd else None, user):
        srv = fleet_in(data)
        if srv is not None:
            return srv
    return None


def _http_get(url, timeout):
    """GET with no proxy (a tailnet gateway never sits behind one) and the HTTP status
    of an error response instead of an exception."""
    import urllib.error
    import urllib.request
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(url, timeout=timeout) as r:  # noqa: S310 (own gateway, http(s) only)
            return r.status, r.read(4096).decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, ""


def _with_deadline(fn, seconds):
    """Run ``fn`` in a daemon thread; a total deadline (DNS included)."""
    import threading
    box = {}

    def run():
        try:
            box["v"] = fn()
        except BaseException as e:  # noqa: BLE001 — reported to the caller as "down"
            box["e"] = e
    t = threading.Thread(target=run, daemon=True)
    t.start()
    t.join(seconds)
    if t.is_alive():
        raise TimeoutError("no answer in %d s" % seconds)
    if "e" in box:
        e = box["e"]
        raise e if isinstance(e, Exception) else RuntimeError(type(e).__name__)
    return box["v"]


def start(payload, fetch=None, home=None):
    """#1423: the SessionStart context line when the fleet gateway is down, else ""."""
    from urllib.parse import urlsplit
    home = home or os.path.expanduser("~")
    srv = _fleet_server(str(payload.get("cwd") or ""), home)
    url = srv.get("url") if isinstance(srv, dict) else None
    u = urlsplit(url) if isinstance(url, str) else None
    if not u or u.scheme not in ("http", "https") or not u.netloc:
        return ""                                  # stdio / malformed: nothing to probe
    health = "%s://%s/healthz" % (u.scheme, u.netloc)
    try:
        status, body = _with_deadline(lambda: (fetch or _http_get)(health, 3), 4)
        try:
            ok = status == 200 and json.loads(body).get("status") == "ok"
        except (ValueError, AttributeError):
            ok = False
        error = "HTTP %s" % status
    except Exception as e:  # down: refused / timeout / no route
        ok = False
        error = "%s: %s" % (type(e).__name__, getattr(e, "reason", None) or e)
    if ok:
        return ""
    return json.dumps({"hookSpecificOutput": {
        "hookEventName": "SessionStart",
        "additionalContext": START_RULE.format(url=health, error=error)}}, ensure_ascii=False)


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
        if mode == "start":
            sys.stdout.write(start(payload))
            return 0
    except Exception as exc:  # fail open: a broken gate must never block a session
        # start mode: stdout is SessionStart context, so the note goes to stderr
        out = sys.stderr if mode == "start" else sys.stdout
        out.write("mcpaccess: fail-open (%s: %s)\n" % (type(exc).__name__, exc))
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
