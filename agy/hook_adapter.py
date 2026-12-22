#!/usr/bin/env python3
"""Runs airuleset's hook scripts for agy (#1521, see cli_agy).

agy sends camelCase JSON and wants its own answers; the scripts speak Claude Code's
hook contract. `python3 -I hook_adapter.py <agy event>`, payload on stdin. One program
answers each event, so two answers never compete; it also hands over the peer inbox.

- PreToolUse: exit 2 or a deny decision of any script refuses the tool call. So does a
  script that is missing (a renamed guard must not switch itself off) and any error in
  this program: agy lets the call go on when a hook gives no answer.
- A script that crashes or runs too long lets the action go on, as in Claude Code, and
  the model reads about it before its next step.
- agy takes a script's added context only before a model call, so it waits in a file
  until PreInvocation. That event also stands for Claude's UserPromptSubmit.
- Scripts that read the transcript get the end of agy's, written in Claude's shape.
- Stop: the scripts count their own refusals and let go after a few, as in Claude Code.
"""
import json
import os
import re
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "agy"))

import cli_agy  # noqa: E402

STATE = Path(os.environ.get("AIRULESET_AGY_STATE") or Path.home() / ".gemini/state/airuleset")
TAIL = 1024 * 1024
LOG_MAX = 512_000


def log(*parts):
    """Best effort: an unwritable folder must not cost an answer."""
    try:
        STATE.mkdir(parents=True, exist_ok=True, mode=0o700)
        path = STATE / "hook-adapter.log"
        if path.exists() and path.stat().st_size > LOG_MAX:
            path.replace(path.with_suffix(".log.1"))
        with path.open("a", encoding="utf-8") as f:
            f.write("\t".join([time.strftime("%Y-%m-%dT%H:%M:%S%z"), *map(str, parts)]) + "\n")
    except OSError as e:
        print("airuleset hook adapter: no log: %r" % e, file=sys.stderr)


def state_file(kind, sid):
    STATE.mkdir(parents=True, exist_ok=True, mode=0o700)
    return STATE / ("%s-%s.jsonl" % (kind, re.sub(r"[^\w-]", "_", sid or "none")))


def add_note(sid, text):
    with state_file("notes", sid).open("a", encoding="utf-8") as f:
        f.write(json.dumps(text, ensure_ascii=False) + "\n")


def take_notes(sid):
    path = state_file("notes", sid)
    taken = path.with_suffix(".taken")
    try:
        path.replace(taken)
    except FileNotFoundError:             # airuleset:script-ok nothing was noted
        return []
    out = [json.loads(ln) for ln in taken.read_text(encoding="utf-8").splitlines()]
    taken.unlink()
    return out


def calls(call):
    """[(Claude's tool, its input)] of one agy tool call; an edit with several parts gives one each."""
    name, args = call.get("name") or "", call.get("args") or {}
    if name == "call_mcp_tool":
        server = {"peer": "plugin_peer_peer"}.get(args.get("ServerName"), args.get("ServerName"))
        return [("mcp__%s__%s" % (server, args.get("ToolName")), dict(args.get("Arguments") or {}))]
    if name not in cli_agy.TOOLS:
        return [(name, dict(args))]
    tool, names = cli_agy.TOOLS[name]
    parts = args.get("Edits") or args.get("ReplacementChunks") or [{}]
    return [(tool, {k: next((src[n] for n in theirs for src in (part, args) if src.get(n) is not None), "")
                    for k, theirs in names.items()}) for part in parts]


def claude_rows(path):
    """The end of agy's transcript as Claude Code's rows."""
    try:
        with open(path, "rb") as f:
            f.seek(max(0, os.path.getsize(path) - TAIL))
            lines = f.read().decode("utf-8", "replace").splitlines()
    except OSError as e:
        log("no-transcript", repr(e))
        return []
    out = []
    for line in lines:
        try:
            row = json.loads(line)
        except ValueError:                # airuleset:script-ok the first line of a tail is cut
            continue
        if not isinstance(row, dict):
            continue
        text = row.get("content") if isinstance(row.get("content"), str) else ""
        if row.get("source") == "USER_EXPLICIT" and row.get("type") == "USER_INPUT":
            out.append({"type": "user", "timestamp": row.get("created_at"),
                        "message": {"role": "user", "content": text}})
        elif row.get("source") == "MODEL" and row.get("type") == "PLANNER_RESPONSE":
            blocks = [{"type": "text", "text": text}] if text else []
            blocks += [{"type": "tool_use", "name": tool, "input": given}
                       for call in row.get("tool_calls") or [] for tool, given in calls(call)]
            out.append({"type": "assistant", "timestamp": row.get("created_at"),
                        "message": {"role": "assistant", "content": blocks}})
    return out


def last_message(rows):
    """The text that ends the turn."""
    for row in reversed(rows):
        if row["type"] == "user":
            break
        texts = [b["text"] for b in row["message"]["content"] if b["type"] == "text"]
        if texts:
            return texts[-1]
    return ""


def payloads(event, agy):
    """Claude's payloads for one agy event; several only for an edit with several parts."""
    spaces = agy.get("workspacePaths") or []
    sid = agy.get("conversationId") or ""
    base = {"hook_event_name": event, "session_id": sid, "transcript_path": "",
            "cwd": agy.get("cwd") or (spaces[0] if spaces else os.getcwd())}
    if is_subagent(agy):
        base["agent_id"] = sid
    if event == "SessionStart":
        base["source"] = "startup"
    elif event == "UserPromptSubmit":
        base["prompt"] = agy.get("lastUserInput") or ""
    elif event == "Stop":
        rows = claude_rows(agy.get("transcriptPath") or "")
        copy = state_file("turn", sid)
        copy.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
        base.update(transcript_path=str(copy), last_assistant_message=last_message(rows),
                    stop_hook_active=bool(agy.get("continuationActive")),
                    background_tasks=[] if agy.get("fullyIdle", True) else [{"status": "running"}])
    if "Tool" not in event:
        return [base]
    after = {}
    if event != "PreToolUse":
        after = {"error": str(agy["error"])} if agy.get("error") else {"tool_response": {}}
    return [{**base, "tool_name": tool, "tool_input": given, **after} for tool, given in calls(agy.get("toolCall") or {})]


def is_subagent(agy):
    return agy.get("rootConversationId") not in (None, "", agy.get("conversationId"))


def run(name, seconds, payload, project):
    """(refusal, added context, trouble) of one script, each a text or None."""
    script = REPO / "hooks" / (name + ".sh")
    if not script.is_file():
        return "The airuleset check %s is missing in %s. Tell the owner; do not work around it." % (
            name, script.parent), None, None
    cwd = payload["cwd"] if os.path.isdir(payload["cwd"]) else str(Path.home())
    try:
        p = subprocess.run(["bash", str(script)], input=json.dumps(payload), capture_output=True, cwd=cwd,
                           text=True, encoding="utf-8", errors="replace", timeout=seconds,
                           env={**os.environ, "CLAUDE_PROJECT_DIR": project})
    except subprocess.TimeoutExpired:
        return None, None, "The airuleset check %s did not finish in %d s, so it did not decide." % (name, seconds)
    out, err = p.stdout.strip(), p.stderr.strip()
    if p.returncode == 2:
        return err or out or "Refused by " + name, None, None
    if p.returncode:
        return None, None, "The airuleset check %s failed (exit %d), so it did not decide: %s" % (
            name, p.returncode, err[-300:])
    try:
        doc = json.loads(out)
    except ValueError:                    # airuleset:script-ok plain text is context for some events
        return None, (out if payload["hook_event_name"] in ("SessionStart", "UserPromptSubmit") else "") or None, None
    if not isinstance(doc, dict):
        return None, None, None
    special = doc.get("hookSpecificOutput") or {}
    if doc.get("decision") == "block" or special.get("permissionDecision") == "deny":
        return doc.get("reason") or special.get("permissionDecisionReason") or "Refused by " + name, None, None
    return None, special.get("additionalContext") or doc.get("systemMessage"), None


def checks(event, agy):
    """The refusals of all scripts of Claude's `event`; their context and troubles become notes."""
    sid = agy.get("conversationId") or ""
    jobs = [(name, seconds, payload) for payload in payloads(event, agy)
            for name, seconds in cli_agy.checks_for(event, payload.get("tool_name", ""))]
    project = (agy.get("workspacePaths") or [agy.get("cwd") or os.getcwd()])[0]
    with ThreadPoolExecutor(8) as pool:   # Claude Code runs them side by side too
        results = list(pool.map(lambda j: run(*j, project), jobs))
    refusals = []
    for (name, _, _), (refusal, context, trouble) in zip(jobs, results):
        if refusal:
            refusals.append(refusal)
        for kind, text in (("refused", refusal), ("trouble", trouble)):
            if text:
                log(kind, event, name, text.splitlines()[0][:160])
    if refusals and event == "PreToolUse":
        return refusals                   # nothing ran; the notes come with the next try
    for _refusal, context, trouble in results:
        for text in (context, trouble):
            if text:
                add_note(sid, text)
    return refusals


def peer_messages(agy):
    """What other projects sent; only the main conversation gets it."""
    if is_subagent(agy):
        return []
    try:
        import peer_inbox
        records = peer_inbox.drain_messages()
        return [peer_inbox.format_messages(records)] if records else []
    except Exception as e:  # noqa: BLE001 -- a broken inbox must not cost the answer of the checks
        log("peer-error", repr(e))
        return []


def answer(event, agy):
    if event == "PreToolUse":
        refusals = checks(event, agy)
        return {"decision": "deny", "reason": refusals[0]} if refusals else {"decision": "allow"}
    if event == "PostToolUse":
        for text in checks("PostToolUseFailure" if agy.get("error") else event, agy):
            add_note(agy.get("conversationId"), text)     # the tool already ran: the model reads it next
        return {}
    if event == "Stop":
        if agy.get("terminationReason") != "NO_TOOL_CALL" or is_subagent(agy):
            return {"decision": "stop"}   # an error, or the owner stopped it
        go_on = checks(event, agy) or peer_messages(agy)
        return {"decision": "continue", "reason": "\n\n".join(go_on)} if go_on else {"decision": "stop"}
    texts = []
    if event == "SessionStart" or not (agy.get("invocationNum") or is_subagent(agy)):
        texts = checks("SessionStart" if event == "SessionStart" else "UserPromptSubmit", agy)
    texts += take_notes(agy.get("conversationId"))
    steps = [{"systemMessage": {"systemMessage": "\n\n".join(texts)}}] if texts else []
    steps += [{"userMessage": m} for m in peer_messages(agy)]
    return {"injectSteps": steps} if steps else {}


def main():
    event = sys.argv[1]
    try:
        agy = json.loads(sys.stdin.read())
        if not isinstance(agy, dict):
            raise ValueError("payload is no object")
        result = answer(event, agy)
    except Exception as e:  # noqa: BLE001 -- without an answer agy lets the call go on
        log("adapter-error", event, repr(e))
        why = "The airuleset hook adapter failed (%r), so no check ran. Tell the owner; do not work around it." % e
        result = {"PreToolUse": {"decision": "deny", "reason": why}, "Stop": {"decision": "stop"}}.get(event, {})
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
