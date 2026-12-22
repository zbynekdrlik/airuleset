#!/usr/bin/env python3
"""Runs airuleset's hook scripts for agy (#1521, see cli_agy).

agy sends camelCase JSON and wants its own answers; the scripts speak Claude Code's
hook contract. `python3 -I hook_adapter.py <agy event>`, payload on stdin.

- PreToolUse: exit 2 or a deny decision of any script refuses the tool call. A script
  that is missing refuses it too: a renamed guard must not switch itself off.
- A script that crashes or runs too long lets the action go on, as in Claude Code, and
  the model reads about it before its next step.
- agy takes a script's added context only before a model call, so it waits in a file
  until PreInvocation. That event also stands for Claude's UserPromptSubmit.
- Stop: the last message comes from agy's transcript. A refused message is asked for
  once; agy says when it is already working on such a request.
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

import cli_agy  # noqa: E402

STATE = Path(os.environ.get("AIRULESET_AGY_STATE") or Path.home() / ".gemini/state/airuleset")
TAIL = 1024 * 1024
LOG_MAX = 512_000


def log(*parts):
    STATE.mkdir(parents=True, exist_ok=True, mode=0o700)
    path = STATE / "hook-adapter.log"
    if path.exists() and path.stat().st_size > LOG_MAX:
        path.replace(path.with_suffix(".log.1"))
    with path.open("a", encoding="utf-8") as f:
        f.write("\t".join([time.strftime("%Y-%m-%dT%H:%M:%S%z"), *map(str, parts)]) + "\n")


def notes_path(sid):
    return STATE / ("notes-%s.jsonl" % re.sub(r"[^\w-]", "_", sid or "none"))


def add_note(sid, text):
    STATE.mkdir(parents=True, exist_ok=True, mode=0o700)
    with notes_path(sid).open("a", encoding="utf-8") as f:
        f.write(json.dumps(text, ensure_ascii=False) + "\n")


def take_notes(sid):
    path = notes_path(sid)
    taken = path.with_suffix(".taken")
    try:
        path.replace(taken)
    except FileNotFoundError:             # airuleset:script-ok nothing was noted
        return []
    out = [json.loads(ln) for ln in taken.read_text(encoding="utf-8").splitlines()]
    taken.unlink()
    return out


def last_message(path):
    """The reply that ends the turn, from the tail of agy's transcript."""
    try:
        with open(path, "rb") as f:
            f.seek(max(0, os.path.getsize(path) - TAIL))
            lines = f.read().decode("utf-8", "replace").splitlines()
    except OSError as e:
        log("no-transcript", repr(e))
        return ""
    text = ""
    for line in lines:
        try:
            row = json.loads(line)
        except ValueError:                # airuleset:script-ok the first line of a tail is cut
            continue
        if not isinstance(row, dict):
            continue
        if row.get("type") == "USER_INPUT":
            text = ""
        elif row.get("source") == "MODEL" and row.get("type") == "PLANNER_RESPONSE":
            text = row.get("content") or text
    return text if isinstance(text, str) else ""


def claude_payload(event, agy):
    spaces = agy.get("workspacePaths") or []
    cwd = agy.get("cwd") or (spaces[0] if spaces else os.getcwd())
    out = {"hook_event_name": event, "cwd": cwd, "session_id": agy.get("conversationId") or "",
           "transcript_path": ""}         # agy's transcript has another shape
    if event in ("PreToolUse", "PostToolUse"):
        call = agy.get("toolCall") or {}
        args = call.get("args") or {}
        out["tool_name"], names = cli_agy.TOOLS.get(call.get("name"), (call.get("name") or "", None))
        out["tool_input"] = dict(args) if names is None else {
            k: next((args[n] for n in theirs if args.get(n) is not None), "") for k, theirs in names.items()}
        if event == "PostToolUse":
            out["tool_response"] = {"error": agy["error"]} if agy.get("error") else {}
    elif event == "SessionStart":
        out["source"] = "startup"
    elif event == "UserPromptSubmit":
        out["prompt"] = agy.get("lastUserInput") or ""
    elif event == "Stop":
        out["last_assistant_message"] = last_message(agy.get("transcriptPath") or "")
        out["stop_hook_active"] = bool(agy.get("continuationActive"))
    return out


def run(name, seconds, payload, project):
    """(refusal, added context, trouble) of one script, each a text or None."""
    script = REPO / "hooks" / (name + ".sh")
    if not script.is_file():
        return "The airuleset check %s is missing in %s. Tell the owner; do not work around it." % (
            name, script.parent), None, None
    cwd = payload["cwd"] if os.path.isdir(payload["cwd"]) else str(Path.home())
    try:
        p = subprocess.run(["bash", str(script)], input=json.dumps(payload), text=True, capture_output=True,
                           cwd=cwd, env={**os.environ, "CLAUDE_PROJECT_DIR": project}, timeout=seconds)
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
    payload = claude_payload(event, agy)
    project = (agy.get("workspacePaths") or [payload["cwd"]])[0]
    names = cli_agy.checks_for(event, payload.get("tool_name", ""))
    refusals = []
    with ThreadPoolExecutor(8) as pool:   # Claude Code runs them side by side too
        results = list(pool.map(lambda c: run(c[0], c[1], payload, project), names))
    for (name, _), (refusal, context, trouble) in zip(names, results):
        for kind, text in (("refused", refusal), ("trouble", trouble)):
            if text:
                log(kind, event, name, text.splitlines()[0][:160])
        for text in (context, trouble):
            if text:
                add_note(payload["session_id"], text)
        if refusal:
            refusals.append(refusal)
    return refusals


def answer(event, agy):
    if event == "PreToolUse":
        refusals = checks(event, agy)
        return {"decision": "deny", "reason": refusals[0]} if refusals else {"decision": "allow"}
    if event == "Stop":
        if agy.get("terminationReason") != "NO_TOOL_CALL" or agy.get("continuationActive"):
            return {"decision": "stop"}
        refusals = checks(event, agy)
        return {"decision": "continue", "reason": "\n\n".join(refusals)} if refusals else {"decision": "stop"}
    sid = agy.get("conversationId") or ""
    if event == "PreInvocation" and agy.get("invocationNum"):
        refusals = []                     # a later model call of the same turn
    else:
        refusals = checks("UserPromptSubmit" if event == "PreInvocation" else event, agy)
    if event == "PostToolUse":
        for text in refusals:             # the tool already ran: the model reads it next
            add_note(sid, text)
        return {}
    notes = refusals + take_notes(sid)
    return {"injectSteps": [{"systemMessage": {"systemMessage": "\n\n".join(notes)}}]} if notes else {}


def main():
    event = sys.argv[1]
    agy = json.loads(sys.stdin.read() or "{}")
    print(json.dumps(answer(event, agy), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
