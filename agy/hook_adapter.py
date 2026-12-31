#!/usr/bin/env python3
"""Runs airuleset's hook scripts for agy (#1521, see cli_agy).

agy sends camelCase JSON and wants its own answers; the scripts speak Claude Code's
hook contract. `python3 -I hook_adapter.py <agy event>`, payload on stdin. One program
answers each event, so two answers never compete; it also hands over the peer inbox.

- PreToolUse: exit 2 or a deny decision of any script refuses the tool call. So does a
  script that is missing (a renamed guard must not switch itself off) and any error in
  this program: agy lets the call go on when a hook gives no answer. At Stop a missing
  script is only told, because nothing would end the refusals.
- A script that crashes or runs too long lets the action go on, as in Claude Code, and
  the model reads about it before its next step.
- agy takes a script's added context only before a model call, so it waits in a file
  until PreInvocation. That event also stands for Claude's UserPromptSubmit.
- The hooks named in the project's own `.claude/settings*.json` run beside ours (#1639).
- Scripts that read the transcript get the end of agy's, written in Claude's shape.
- Stop: the scripts count their own refusals and let go after a few, as in Claude Code.
- The loop of `/autopilot` (loop.py) goes on at Stop; the rules for one area of the project
  (area_rules.py) come with the first file they are for (#1631).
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

try:
    import area_rules
    import cli_agy
    import cli_switch
    from cli_session_live import proc_fields
    import loop
except Exception as e:  # noqa: BLE001 -- main() still has to answer
    cli_agy = None
    BROKEN = e

STATE = Path(os.environ.get("AIRULESET_AGY_STATE") or Path.home() / ".gemini/state/airuleset")
TAIL = 8 * 1024 * 1024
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


def state_name(kind, sid):
    return "%s-%s.jsonl" % (kind, re.sub(r"[^\w-]", "_", sid or "none"))


def state_file(kind, sid):
    STATE.mkdir(parents=True, exist_ok=True, mode=0o700)
    return STATE / state_name(kind, sid)


def add_note(sid, text):
    """Best effort, like the log: a full disk must not refuse every call."""
    try:
        with state_file("notes", sid).open("a", encoding="utf-8") as f:
            f.write(json.dumps(text, ensure_ascii=False) + "\n")
    except OSError as e:
        log("note-lost", repr(e))


def take_notes(sid):
    path = state_file("notes", sid)
    taken = path.with_suffix(".taken")
    try:
        path.replace(taken)
    except FileNotFoundError:             # airuleset:script-ok nothing was noted
        return []
    out = []
    for line in taken.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            out.append(json.loads(line))
        except ValueError:
            log("note-cut", line[:80])
    taken.unlink()
    return out


def decoded(value, empty):
    """A part of a tool call that agy may send as JSON text; `empty` for nothing."""
    value = (json.loads(value) if isinstance(value, str) and value.strip() else value) or empty
    if not isinstance(value, type(empty)):
        raise ValueError("a tool call has %s where %s belongs" % (type(value).__name__, type(empty).__name__))
    return value


def calls(call):
    """[(Claude's tool, its input)] of one agy tool call; an edit with several parts gives one each."""
    name, args = call.get("name") or "", decoded(call.get("args"), {})
    if name == "call_mcp_tool":
        server = {"peer": "plugin_peer_peer"}.get(args.get("ServerName"), args.get("ServerName"))
        return [("mcp__%s__%s" % (server, args.get("ToolName")), decoded(args.get("Arguments"), {}))]
    if name not in cli_agy.TOOLS:
        return [(name, dict(args))]
    tool, names = cli_agy.TOOLS[name]
    parts = decoded(args.get("Edits"), []) or decoded(args.get("ReplacementChunks"), []) or [{}]
    return [(tool, {k: next((src[n] for n in theirs for src in (part, args) if src.get(n) is not None), "")
                    for k, theirs in names.items()}) for part in parts]


def past_calls(row):
    """The tool calls of a transcript row; an odd one is left out, so the row still counts."""
    out, given = [], row.get("tool_calls")
    for call in given if isinstance(given, list) else []:
        try:
            out += calls(call)
        except Exception as e:  # noqa: BLE001 -- the call is long over, only the checks of the turn read it
            log("odd-call", repr(e))
    return out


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
                       for tool, given in past_calls(row)]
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
        copy.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8", errors="replace")
        base.update(transcript_path=str(copy), last_assistant_message=last_message(rows),
                    stop_hook_active=bool(agy.get("continuationActive")),
                    background_tasks=[] if agy.get("fullyIdle", True) else [{"status": "running"}])
    if "Tool" not in event:
        return [base]
    after = {}
    if event != "PreToolUse":
        after = {"error": str(agy["error"])} if agy.get("error") else {"tool_response": {"stdout": agy.get("result") or ""}}
    return [{**base, "tool_name": tool, "tool_input": given, **after} for tool, given in calls(agy.get("toolCall") or {})]


def is_subagent(agy):
    return agy.get("rootConversationId") not in (None, "", agy.get("conversationId"))


def run(name, seconds, payload, project, command=None, late_refuses=False, broken_refuses=False):
    """(refusal, added context, trouble, changed output of the tool) of one script, each a text or None.
    `command` is a hook of the project (`cli_agy.project_checks`)."""
    if name == "pre-bash":             # all guards of a command stand behind it
        late_refuses = broken_refuses = True
    script = REPO / "hooks" / (name + ".sh")
    if not command and not script.is_file():
        gone = "The airuleset check %s is missing in %s. Tell the owner; do not work around it." % (name, script.parent)
        return (None, None, gone, None) if payload["hook_event_name"] == "Stop" else (gone, None, None, None)
    cwd = payload["cwd"] if os.path.isdir(payload["cwd"]) else str(Path.home())
    try:
        p = subprocess.run(["bash", *(["-c", command] if command else [str(script)])], input=json.dumps(payload), capture_output=True, cwd=cwd,
                           text=True, encoding="utf-8", errors="replace", timeout=seconds,
                           env={**os.environ, "CLAUDE_PROJECT_DIR": project,
                                "AIRULESET_SKIP_GUARDS": " ".join(cli_agy.NOT_FOR_AGY)})   # hooks/pre-bash.sh leaves them out
    except subprocess.TimeoutExpired:
        late = "The check %s did not finish in %d s, so it did not decide." % (name, seconds)
        return (late, None, None, None) if late_refuses else (None, None, late, None)
    out, err = p.stdout.strip(), p.stderr.strip()
    if p.returncode == 2:
        return err or out or "Refused by " + name, None, None, None
    if p.returncode:
        broken = "The check %s failed (exit %d), so it did not decide: %s" % (name, p.returncode, err[-300:])
        return (broken, None, None, None) if broken_refuses else (None, None, broken, None)
    try:
        doc = json.loads(out)
    except ValueError:                    # airuleset:script-ok plain text is context for some events
        return None, (out if payload["hook_event_name"] in ("SessionStart", "UserPromptSubmit") else "") or None, None, None
    if not isinstance(doc, dict):
        return None, None, None, None
    special = doc.get("hookSpecificOutput") or {}
    if doc.get("decision") == "block" or special.get("permissionDecision") == "deny":
        return doc.get("reason") or special.get("permissionDecisionReason") or "Refused by " + name, None, None, None
    return (None, special.get("additionalContext") or doc.get("systemMessage"), None,
            (special.get("updatedToolOutput") or {}).get("stdout"))


def checks(event, agy, only=()):
    """(the refusals of all scripts of Claude's `event`, the tool's output when one changed it); their context
    and troubles become notes."""
    sid = agy.get("conversationId") or ""
    project = (agy.get("workspacePaths") or [agy.get("cwd") or os.getcwd()])[0]
    jobs, unread = [], []
    for payload in payloads(event, agy):
        tool = payload.get("tool_name", "")
        jobs += [(name, seconds, payload, project) for name, seconds in cli_agy.checks_for(event, tool) if not only or name in only]
        if not only:
            theirs, unread = cli_agy.project_checks(project, event, tool or payload.get("source", ""))
            jobs += [(command.split("/")[-1][:80], seconds, payload, project, command, *strict) for command, seconds, *strict in theirs]
    with ThreadPoolExecutor(8) as pool:   # Claude Code runs them side by side too
        results = list(pool.map(lambda j: run(*j), jobs))
    for text in unread:
        add_note(sid, text)
    refusals = []
    for (name, *_), (refusal, _context, trouble, _output) in zip(jobs, results):
        if refusal:
            refusals.append(refusal)
        for kind, text in (("refused", refusal), ("trouble", trouble)):
            if text:
                log(kind, event, name, text.splitlines()[0][:160])
    for _refusal, context, trouble, _output in results:    # also of a refused call: a rule is handed over once
        for text in (context, trouble):
            if text:
                add_note(sid, text)
    return refusals, next((output for *_rest, output in results if output is not None), None)


def rules(agy, files=None):
    """The rules of the project for these files, without files those for all of it, as notes."""
    sid, project = agy.get("conversationId"), (agy.get("workspacePaths") or [agy.get("cwd") or ""])[0]
    if not project:
        return
    try:
        path = state_file("rules", sid)
        seen = area_rules.load(path)
        texts = area_rules.always(project, Path.home(), seen) if files is None else [
            t for f in files if f for t in area_rules.for_file(project, Path.home(), f, seen)]
        for text in texts:
            add_note(sid, text)
        if texts:
            area_rules.save(path, seen)
    except Exception as e:  # noqa: BLE001 -- a rule that cannot be read must not cost the answer of the checks
        log("rules-error", repr(e))


def new_prompt(agy, rows):
    """The words the owner typed when they are new: agy starts an invocation 0 for a finished background
    command too, and names the old words again. A long turn pushes the row of the words out of `rows`."""
    path, words = state_file("prompt", agy.get("conversationId")), agy.get("lastUserInput") or ""
    at = ([""] + [r["timestamp"] or "" for r in rows if r["type"] == "user"])[-1]
    old = loop.kept(path) if path.exists() else {}
    if old.get("words") == words and at in ("", old.get("at")):
        return None
    loop.keep(path, {"words": words, "at": at})
    return None if words in (loop.GO_ON, loop.REOPENED) else words


def typed(agy):
    """What new words of the owner bring: the notes of the checks and of the loop."""
    try:
        words = new_prompt(agy, claude_rows(agy.get("transcriptPath") or ""))
        told = None if words is None else loop.typed(state_file("loop", agy.get("conversationId")), words)
    except Exception as e:  # noqa: BLE001 -- trouble with the loop must not cost the checks
        log("loop-error", repr(e))
        words, told = "", "The backlog loop of airuleset is broken (%r). Tell the owner." % e
    if words is None:                  # a finished background command woke it
        path = state_file("loop", agy.get("conversationId"))
        return [loop.RESTS] if path.exists() and loop.kept(path).get("rests") else []
    return checks("UserPromptSubmit", agy)[0] + ([told] if told else [])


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


def forget_old(days=30):
    """What was kept for conversations nobody went on with."""
    for f in STATE.glob("*-*.jsonl"):
        try:
            if time.time() - f.stat().st_mtime > days * 86400:
                f.unlink()
        except OSError as e:
            log("old-state", repr(e))


def agy_process():
    """(pid, start time) of the agy that started this hook."""
    pid = os.getppid()
    while pid > 1:
        fields = proc_fields(pid)
        if fields is None:
            break
        if Path("/proc/%d/comm" % pid).read_text().strip() == "agy":
            return pid, fields[19]
        pid = int(fields[1])
    return 0, ""


def here(agy, busy, event):
    """Which conversation runs in this window and whether it is at work, for `airuleset.py switch` and
    `watchdog/agy_window.py`. One without a window is not theirs, but `agy` typed in its folder goes on with it."""
    pane = os.environ.get("TMUX_PANE") or ""
    if is_subagent(agy):
        return
    try:
        pid, start = agy_process()
        fields = proc_fields(pid) if pid else None
        if not fields:                  # agy ended while the checks ran: what was written before stays true
            return
        doc = {
            "cwd": (agy.get("workspacePaths") or [agy.get("cwd") or ""])[0], "transcript": agy.get("transcriptPath") or "",
            "loop": state_name("loop", agy.get("conversationId")), "event": event, "busy": busy, "idle": agy.get("fullyIdle", True),
            "end": agy.get("terminationReason") or "", "model": agy.get("modelName") or "", "at": time.time(),
            "conversation": agy.get("conversationId") or "", "pane": pane, "pid": pid, "start": start,
            "call": loop.last_call(claude_rows(agy.get("transcriptPath") or "")) if event == "Stop" else "",
            "boot": Path("/proc/sys/kernel/random/boot_id").read_text().strip()}
        if pane:
            loop.keep(state_file("here", agy.get("conversationId")), doc)
        # opened only is no work, nor is one without a terminal, which a program asked; this one stays when the window is closed
        if event != "SessionStart" and fields[4] != "0":
            loop.keep(STATE / cli_switch.last_file(Path.home(), doc["cwd"]).name, doc)
    except Exception as e:  # noqa: BLE001 -- the checks have answered already
        log("here-lost", repr(e))


def looped(agy):
    """The loop's reason to go on; a broken one lets the turn end."""
    try:
        path = state_file("loop", agy.get("conversationId"))
        why = loop.at_stop(path, agy, claude_rows(agy.get("transcriptPath") or "")) if path.exists() else None
    except Exception as e:  # noqa: BLE001 -- the checks have answered already
        log("loop-error", repr(e))
        return []
    return [why] if why else []


def at_stop(agy):
    if agy.get("terminationReason") == "ERROR" and not is_subagent(agy) and not cli_agy.quota_reset(agy.get("modelName") or ""):
        time.sleep(cli_agy.ERROR_SECONDS)       # agy had tried for two minutes itself
        return {"decision": "continue", "reason": "The model could not be reached (%s). Go on where you were." % str(agy.get("error"))[:200]}
    if agy.get("terminationReason") != "NO_TOOL_CALL" or is_subagent(agy):
        return {"decision": "stop"}   # the owner stopped it, or nothing helps
    go_on = checks("Stop", agy)[0]
    if not go_on and not cli_switch.ordered(Path.home(), os.environ.get("TMUX_PANE") or ""):     # agy ends after this answer
        go_on = peer_messages(agy) or looped(agy)
    state_file("turn", agy.get("conversationId")).unlink(missing_ok=True)
    return {"decision": "continue", "reason": "\n\n".join(go_on)} if go_on else {"decision": "stop"}


def answer(event, agy):
    if event == "PreToolUse":
        refusals, _ = checks(event, agy)
        return {"decision": "deny", "reason": refusals[0]} if refusals else {"decision": "allow"}
    if event == "PostToolUse":
        refusals, output = checks("PostToolUseFailure" if agy.get("error") else event, agy)
        for text in refusals:
            add_note(agy.get("conversationId"), text)     # the tool already ran: the model reads it next
        if agy.get("error") and agy.get("result"):       # Claude's event for a failed tool has no output to change
            output = checks("PostToolUse", {**agy, "error": None}, only=("redact-vault-output",))[1]
        rules(agy, [given.get("file_path") for tool, given in calls(agy.get("toolCall") or {}) if tool in ("Read", "Edit", "Write")])
        return {} if output is None else {"overwriteResult": output}
    if event == "Stop":
        stop = at_stop(agy)
        here(agy, stop["decision"] == "continue", event)
        return stop
    here(agy, event != "SessionStart", event)        # opened, but nobody has written yet
    texts = []
    if event == "SessionStart":
        forget_old()
        rules(agy)
        texts = checks(event, agy)[0]
    elif not (agy.get("invocationNum") or is_subagent(agy)):
        texts = typed(agy)
    texts += take_notes(agy.get("conversationId"))
    steps = [{"systemMessage": {"systemMessage": "\n\n".join(texts)}}] if texts else []
    steps += [{"userMessage": m} for m in peer_messages(agy)]
    return {"injectSteps": steps} if steps else {}


def main():
    event = sys.argv[1]
    try:
        if cli_agy is None:
            raise BROKEN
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
