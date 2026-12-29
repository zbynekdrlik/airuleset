"""The loop of `/autopilot` in agy (#1631). In Claude Code it is `/goal`, and a model judges the end.

The owner types `/autopilot` and the loop runs in that conversation until nothing is left. At each Stop
of agy, `at_stop` says what is left, or None when the turn may end: nothing is left and the default branch
is green, a command still runs in the background (agy goes on by itself when it has ended), or REST_AFTER
turns in a row used no tool, so that a model which only talks does not spend the week's quota. The next
words of the owner wake a loop at rest; `/autopilot stop` ends it. Nothing but typed words starts it.
"""
import json
import re
import subprocess
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
REST_AFTER = 5
SECONDS = 70                  # one question to GitHub; cli_agy.LOOP_SECONDS holds both
_TYPED = re.compile(r"\s*/autopilot(?:\s+(\w+))?(?:\s|$)")
START = """The owner started the backlog loop. In agy it already runs: airuleset checks after every turn what \
is left and lets you go on. So of the skill `autopilot` do Step 1, leave out Step 2 (no `/goal` line, no \
`goal-arm`) and go on with Step 3. Start what takes long (CI, `stream-wait`) as a background command that you \
do not wait for, and end the turn: you are woken when it has ended."""
END = "The owner ended the backlog loop. Finish the step you are in and start no new ticket."
WORK = "Take the next one from `core-quals --list` (skill `autopilot`, Step 3)."
WAIT = """Nothing of it is left to work on. Start exactly one `python3 ~/devel/airuleset/airuleset.py stream-wait` as a \
background command that you do not wait for, and end the turn; you are woken when it has ended. When it refuses, do \
what it prints first."""
RED = "The loop ends when it is green. Look at the run: repair what failed, or wait for it in the background."
AGAIN = "Go on with the work you know and read the count again."


def typed(path, prompt):
    """What the owner's typed `prompt` does to the loop kept in `path`: a text for the model, or None."""
    m = _TYPED.match(prompt or "")
    if m and m[1] in ("stop", "off", "koniec"):
        had = path.exists()
        path.unlink(missing_ok=True)
        return END if had else None
    if m and m[1] != "status":
        path.write_text(json.dumps({"idle": 0}), encoding="utf-8")
        return START
    if path.exists():
        path.write_text(json.dumps({**json.loads(path.read_text(encoding="utf-8")), "idle": 0}), encoding="utf-8")
    return None


def _ask(argv, cwd):
    try:
        p = subprocess.run(argv, cwd=cwd, capture_output=True, text=True, timeout=SECONDS)
    except (OSError, subprocess.TimeoutExpired) as e:
        return 1, type(e).__name__
    return p.returncode, p.stdout.strip() or p.stderr.strip()


def left(cwd, ask=_ask):
    """(what is left, why the turn goes on or None): the same proof as the `/goal` of Claude Code asks for."""
    rc, out = ask(["python3", str(REPO / "airuleset.py"), "stream-wait", "--left"], cwd)
    line = next((ln for ln in out.splitlines() if ln.startswith("I=")), "")
    if rc or not line:
        return "no count (%s)" % (out.splitlines() or ["no answer"])[-1][:200], AGAIN
    if line != "I=0 U=0 W=0":
        return line, WORK if not line.startswith("I=0 ") or " P=" in line or " M=" in line else WAIT
    rc, main = ask(["bash", "-c", 'gh run list -b "$(gh repo view --json defaultBranchRef --jq .defaultBranchRef.name)" -L 1 '
                                  "--json conclusion --jq 'if length == 0 then \"none\" else .[0].conclusion end'"], cwd)
    if not rc and main in ("success", "none"):
        return line, None
    return "%s, CI of the default branch: %s" % (line, (main or "runs")[:200]), RED


def last_call(rows):
    """When the newest tool call of the transcript was made, "" for none."""
    return max((str(r.get("timestamp") or "") for r in rows if r["type"] == "assistant"
                and any(b["type"] == "tool_use" for b in r["message"]["content"])), default="")


def at_stop(path, agy, rows, ask=_ask):
    """Why the turn goes on, or None."""
    if not path.exists() or not agy.get("fullyIdle", True):
        return None
    state = json.loads(path.read_text(encoding="utf-8"))
    call = last_call(rows)
    state["idle"] = 0 if call != state.get("call") else state["idle"] + 1
    state["call"] = call
    path.write_text(json.dumps(state), encoding="utf-8")
    if state["idle"] >= REST_AFTER:
        return None
    line, why = left(agy.get("cwd") or (agy.get("workspacePaths") or ["."])[0], ask)
    if why is None:
        path.unlink()
        return None
    return "The backlog loop goes on, `stream-wait --left` says: %s\n%s" % (line, why)
