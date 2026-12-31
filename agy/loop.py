"""The loop of `/autopilot` in agy (#1631). In Claude Code it is `/goal`, and a model judges the end.

The owner types `/autopilot` and the loop runs in that conversation until nothing is left. At each Stop
of agy, `at_stop` says what is left, or None when the turn may end: nothing is left and the default branch
is green, or a command still runs in the background (agy goes on by itself when it has ended). The loop of a
stream (an authority below `full`) ends only by its owner's word, because hand-offs keep coming back. It rests
after IDLE turns in a row without a tool, SAME turns with the same answer, or QUICK waits that end at once, so
that a model which only talks or runs in a circle does not spend the week's quota. The next words of the owner
wake a loop at rest;
`/autopilot stop` or `/goal clear` ends it. Nothing but typed words starts it. agy lets a Stop hook go on
ten times in a row; `watchdog/agy_window.py` starts the next ten.
"""
import json
import re
import subprocess
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
IDLE, SAME, QUICK = 5, 20, 5
QUICK_S = 120                 # `stream-wait` refuses within seconds; one that really waits takes minutes
SECONDS = 50                  # one of the four questions at a Stop; cli_agy.LOOP_SECONDS holds them all
_TYPED = re.compile(r"\s*/(autopilot|goal)(?![\w-])[\s\"'(]*([\w-]*)")
_STOP = {"stop", "stopni", "off", "end", "clear", "cancel", "koniec", "vypni", "zastav", "skonci", "skonči", "prestan", "prestaň", "pauza"}
_CHANGES = re.compile(r"\bgit\b.*\b(commit|push|merge)\b|\bgh\s+(issue|pr)\s+(create|comment|edit|close|merge|review)\b|\bgk-request\b")
_FAILED = {"failure", "timed_out", "startup_failure", "action_required"}
START = """The owner started the backlog loop. In agy it already runs: airuleset checks after every turn what \
is left and lets you go on. So of the skill `autopilot` do Step 1, leave out Step 2 (no `/goal` line, no \
`goal-arm`) and go on with Step 3. Start what takes long (CI, `stream-wait`) as a background command that you \
do not wait for, and end the turn: you are woken when it has ended."""
GO_ON = "airuleset: go on with the backlog loop."       # typed by watchdog/agy_window.py
REOPENED = GO_ON + " The session was closed and opened again, so what ran in the background is gone: check it first."        # cli_switch.py by-hand
END = "The owner ended the backlog loop. Finish the step you are in and start no new ticket."
WORK = "Take the next one from `core-quals --list` (skill `autopilot`, Step 3)."
STREAM_WORK = """Take the next one from `slice-quals --list` (skill `autopilot`, Step 3). When none of them can be \
started now, start one `python3 ~/devel/airuleset/airuleset.py stream-wait` in the background and end the turn. When \
it refuses, it names the ticket that can move: work that one, or write on it whom it waits for, before you start it again."""
RESTS = "The backlog loop rests until the owner writes. Finish the step you are in, start no ticket and no `stream-wait`."
WAIT = """No ticket is left to work on. Start exactly one `python3 ~/devel/airuleset/airuleset.py stream-wait` as a \
background command that you do not wait for, and end the turn; you are woken when it has ended. When it refuses, do \
what it prints first."""
RED = "The loop ends when it is green. Look at the run: repair what failed, or wait for it in the background."
AGAIN = "Go on with the work you know and read the count again."


def keep(path, doc):
    """Write whole or not at all: an empty file would end the loop without a word."""
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(doc), encoding="utf-8")
    tmp.replace(path)


def kept(path):
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except ValueError:                 # airuleset:script-ok the loop runs, only its counts are lost
        return {}
    return doc if isinstance(doc, dict) else {}


def typed(path, prompt):
    """What the owner's typed `prompt` does to the loop kept in `path`: a text for the model, or None."""
    m = _TYPED.match(prompt or "")
    word = m[2].lower() if m else ""
    if m and word in _STOP:
        had = path.exists()
        path.unlink(missing_ok=True)
        return END if had else None
    if m and m[1] == "autopilot" and word != "status":
        keep(path, {})
        return START
    if path.exists():
        keep(path, {**kept(path), "idle": 0, "same": 0, "quick": 0, "rests": False})
    return None


def _ask(argv, cwd):
    try:
        p = subprocess.run(argv, cwd=cwd, capture_output=True, text=True, timeout=SECONDS)
    except (OSError, subprocess.TimeoutExpired) as e:
        return 1, type(e).__name__
    return p.returncode, p.stdout.strip() or p.stderr.strip()


def _green(cwd, ask):
    """(what CI says about the newest commit of the default branch, why the turn goes on or None): the newest run of
    each workflow counts, a skipped one is no failure."""
    rc, branch = ask(["gh", "repo", "view", "--json", "defaultBranchRef", "--jq", ".defaultBranchRef.name"], cwd)
    if rc or not branch:
        return "unreadable", AGAIN
    rc, out = ask(["gh", "run", "list", "-b", branch, "-L", "30", "--json", "headSha,workflowName,status,conclusion"], cwd)
    try:
        rows = json.loads(out)
        last = {r["workflowName"]: r["conclusion"] if r["status"] == "completed" else "runs"
                for r in reversed(rows) if r["headSha"] == rows[0]["headSha"]}
    except (ValueError, KeyError, TypeError):
        return "unreadable", AGAIN
    if rc:
        return "unreadable", AGAIN
    bad = ["%s %s" % (name, said) for name, said in last.items() if said in _FAILED | {"runs"}]
    if bad or last and "success" not in last.values():
        return ", ".join(bad or ["%s %s" % r for r in last.items()])[:300], RED
    return "green", None


def left(cwd, ask=_ask):
    """(what is left, why the turn goes on or None)."""
    rc, out = ask(["python3", str(REPO / "airuleset.py"), "stream-wait", "--left"], cwd)
    at = out.find("I=")
    if rc or at < 0:
        return "no count (%s)" % (out.splitlines() or ["no answer"])[-1][:200], AGAIN
    out = out[at:][:1200]              # below the counts stands which question belongs to no ticket
    rc, who = ask(["python3", str(REPO / "airuleset.py"), "authority"], cwd)
    if rc or who not in ("full", "branch-merge", "fork-no-merge"):
        return "%s, the authority is unreadable" % out, AGAIN
    if out != "I=0 U=0 W=0" or who != "full":
        return out, WAIT if out.startswith("I=0 ") else WORK if who == "full" else STREAM_WORK
    ci, why = _green(cwd, ask)
    return (out if why is None else "%s, CI of the default branch: %s" % (out, ci)), why


def last_call(rows):
    """When the newest tool call of the transcript was made, "" for none."""
    return max((str(r.get("timestamp") or "") for r in rows if r["type"] == "assistant"
                and any(b["type"] == "tool_use" for b in r["message"]["content"])), default="")


def since(rows, call):
    """(was something changed after the tool call `call`, was a `stream-wait` started)."""
    used = [b for r in rows if r["type"] == "assistant" and str(r.get("timestamp") or "") > call
            for b in r["message"]["content"] if b["type"] == "tool_use"]
    ran = [str(b["input"].get("command") or "") for b in used if b["name"] == "Bash"]
    return (any(b["name"] in ("Edit", "Write") or b["name"].startswith("mcp__") for b in used) or any(_CHANGES.search(c) for c in ran),
            any("stream-wait" in c for c in ran))


def at_stop(path, agy, rows, ask=_ask, now=None):
    """Why the turn goes on, or None."""
    if not path.exists() or kept(path).get("rests"):
        return None
    state, call, now = kept(path), last_call(rows), now or time.time()
    waited, (changed, waits) = now - state.pop("waited", now), since(rows, state.get("call") or "")
    if waited >= QUICK_S:              # hours of waiting between two equal answers are no circle
        state.update(idle=0, same=0)
    if waited >= QUICK_S or changed:
        state["quick"] = 0
    if not agy.get("fullyIdle", True):         # agy goes on by itself when the command has ended
        quick = state.get("quick", 0) + 1 if waits and not changed and waited < QUICK_S else 0
        keep(path, {**state, "call": call, "waited": now, "quick": quick, "rests": quick > QUICK})
        return None
    state.update(idle=0 if call != state.get("call") else state.get("idle", 0) + 1, call=call)
    if state["idle"] < IDLE:
        line, why = left((agy.get("workspacePaths") or [agy.get("cwd") or "."])[0], ask)
        if why is None:
            path.unlink()
            return None
        said = "The backlog loop goes on, `stream-wait --left` says: %s\n%s" % (line, why)
        state.update(same=state.get("same", 0) + 1 if said == state.get("said") else 0, said=said)
    state["rests"] = state["idle"] >= IDLE or state["same"] >= SAME
    keep(path, state)
    return None if state["rests"] else said
