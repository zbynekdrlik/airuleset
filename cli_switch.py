"""Switch a window between Claude Code and agy (#1631): `airuleset.py switch agy|claude`.

The owner says it in the window, and the program there runs this command. `request` writes the hand-over
(the end of the conversation, what is not committed) and leaves the rest to a unit of its own, because a
program cannot end itself in the middle of its answer. `finish` waits until the turn is over, ends the
program with SIGTERM (Claude Code takes that as closed by the owner, `watchdog/start_again.py`), starts
the other one in the same pane and gives it a first message that names the hand-over. The backlog loop goes
along: agy starts with `/autopilot`, and Claude Code brings its own `/goal` back with the conversation.
"""
import argparse
import json
import os
import shlex
import signal
import subprocess
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent
sys.path.insert(0, str(REPO))

import cli_agy  # noqa: E402
from cli_session_live import proc_identity, same_process  # noqa: E402

NAMES = {"claude": "Claude Code", "agy": "agy"}
HANDOVER = Path(".local/state/airuleset/handover.md")
HERE = Path(".gemini/state/airuleset/here.json")          # agy's conversation, written by agy/hook_adapter.py
MESSAGES, MESSAGE_MAX, SUMMARY_MAX, TOTAL_MAX = 40, 2_000, 8_000, 40_000
TAIL = 4 * 1024 * 1024
TURN_S, END_S, SHELL_S, CLAUDE_S = 600, 40, 30, 300


def run(argv, cwd=None, timeout=20):
    """What a command prints, "" when it fails."""
    try:
        p = subprocess.run(argv, cwd=cwd, capture_output=True, text=True, errors="replace", timeout=timeout)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return p.stdout if p.returncode == 0 else ""


def program(pane, ask=run):
    """(name, pid, its start time) of Claude Code or agy in the pane, or None."""
    tty = ask(["tmux", "display-message", "-p", "-t", pane, "#{pane_tty}"]).strip()
    for line in sorted(ask(["ps", "-t", tty, "-o", "pid=,comm="]).splitlines(), key=lambda s: int(s.split()[0])) if tty else []:
        pid, name = line.split(None, 1)
        if name.strip() in NAMES:
            return name.strip(), int(pid), (proc_identity(pid) or ("", ""))[1]
    return None


def session(home, pid):
    """Claude Code's own record of the session in process `pid`."""
    try:
        return json.loads((home / ".claude/sessions" / ("%d.json" % pid)).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def said_in_claude(path):
    """[(who, text)] of Claude Code's transcript: typed words and answers, no tools, no notices."""
    out = []
    with open(path, "rb") as f:
        f.seek(max(0, os.path.getsize(path) - TAIL))
        lines = f.read().decode("utf-8", "replace").splitlines()
    for line in lines:
        try:
            row = json.loads(line)
        except ValueError:             # airuleset:script-ok the first line of a tail is cut
            continue
        if not isinstance(row, dict) or row.get("type") not in ("user", "assistant") or row.get("isMeta") or row.get("isSidechain"):
            continue
        content = (row.get("message") or {}).get("content")
        blocks = [{"type": "text", "text": content}] if isinstance(content, str) else content or []
        text = "\n".join(b.get("text") or "" for b in blocks if isinstance(b, dict) and b.get("type") == "text").strip()
        if text and not text.startswith(("<", "[Request interrupted")):
            out.append(("summary" if row.get("isCompactSummary") else "owner" if row["type"] == "user" else "Claude Code", text))
    return out


def said_in_agy(path):
    sys.path.insert(0, str(REPO / "agy"))
    import hook_adapter
    out = []
    for row in hook_adapter.claude_rows(path):
        content = row["message"]["content"]
        text = content if isinstance(content, str) else "\n".join(b["text"] for b in content if b["type"] == "text")
        if text.strip():
            out.append(("owner" if row["type"] == "user" else "agy", text.strip()))
    return out


def handover(name, said, loop, cwd, ask=run, goal=""):
    """The text the other program reads first."""
    parts, size = [], 0
    for who, text in reversed(said[-MESSAGES:]):
        most = SUMMARY_MAX if who == "summary" else MESSAGE_MAX
        part = "**%s:** %s" % (who, text if len(text) <= most else text[:most] + " […]")
        if size + len(part) > TOTAL_MAX:
            break
        parts.append(part)
        size += len(part)

    def git(*args):
        return "\n".join(ask(["git", *args], cwd=cwd).splitlines()[:40]) or "(nothing)"

    return """# Hand-over from %s

Written %s by `airuleset.py switch`, folder %s. The owner switched the program in this window. What the
messages below ask for was asked there: go on with what is open, do not do it twice. Commands that %s had in the
background ended with it.

The backlog loop (`/autopilot`): %s
%s
## Not committed, and the last commits

```
%s
%s
```

## The end of the conversation, oldest first

%s
""" % (name, time.strftime("%Y-%m-%d %H:%M %Z"), cwd, name, "it was running" if loop else "not running",
       "\nIts own `/goal`, not reached yet, so it is your task now:\n\n%s\n" % goal if goal and not loop else "",
       git("status", "--short", "--branch"), git("log", "--oneline", "-5"), "\n\n".join(reversed(parts)) or "(nothing was said)")


def first_message(source, target, loop, path):
    text = ("You take over this window from %s, the owner switched the program. Read %s first: the end of the "
            "conversation and what is not committed. Then go on with what is open." % (NAMES[source], path))
    return "/autopilot " + text if loop and target == "agy" else text


def request(target, home=None, ask=run, user=None, pane=None):
    """Prepare the switch and start `finish`; returns the text for the program that asked."""
    import airuleset
    home, user = home or Path.home(), user or airuleset._current_user()
    if user not in cli_agy.AGY_ACCOUNTS:
        raise SystemExit("switch: the account %s has only Claude Code; airuleset adds it to AGY_ACCOUNTS (cli_agy.py)" % user)
    pane = pane or os.environ.get("TMUX_PANE") or ""
    now = program(pane, ask) if pane else None
    if not now:
        raise SystemExit("switch: neither Claude Code nor agy runs in this tmux window (pane %r)" % pane)
    source, pid, start = now
    if source == target:
        raise SystemExit("switch: %s runs here already" % NAMES[target])
    if target == "agy" and subprocess.run(["bash", "-c", cli_agy.START + " login --status"], capture_output=True, timeout=60).returncode:
        raise SystemExit("switch: agy is not signed in in this account. The owner does it once: `agy` in this window, then its sign-in.")
    if source == "claude":
        rec = session(home, pid)
        paths = sorted((home / ".claude/projects").glob("*/%s.jsonl" % rec.get("sessionId")), key=os.path.getmtime)
        cwd, said = rec.get("cwd") or os.getcwd(), said_in_claude(paths[-1]) if paths else []
        import watchdog
        mark = watchdog.seed_goal_marker(str(paths[-1]))[1] if paths else None
        goal = (mark.get("payload") or "") if mark and mark["state"] == "set" else ""
        loop = goal.startswith("STOP CONDITIONS")         # what `/autopilot` arms, `goal_registry.py`
    else:
        here = json.loads((home / HERE).read_text(encoding="utf-8"))
        cwd, said, goal = here["cwd"], said_in_agy(here.get("transcript") or ""), ""
        loop = (home / HERE).with_name(here["loop"]).exists()
    out = home / HANDOVER
    out.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    out.touch(mode=0o600, exist_ok=True)
    out.write_text(handover(NAMES[source], said, loop, cwd, ask, goal), encoding="utf-8")
    argv = ["systemd-run", "--user", "--collect", "--quiet", "--unit=airuleset-switch-%d" % pid,
            "--setenv=PATH=" + os.environ.get("PATH", ""), sys.executable, str(REPO / "cli_switch.py"), "finish", source, str(pid),
            str(start), pane, target, first_message(source, target, loop, out)]
    subprocess.run(argv, check=True, timeout=30)
    return ("%s ends when this turn is over, and %s starts in the same window. The hand-over is in %s. End the turn now with one "
            "short sentence to the owner; start nothing else." % (NAMES[source], NAMES[target], out))


def at_work(here, now=None):
    """agy is in a turn. It takes ten answers "go on" of a Stop hook in a row; the next one it drops without a word,
    so a Stop that no model call follows was the end."""
    return bool(here.get("busy")) and not (here.get("event") == "Stop" and (now or time.time()) - here.get("at", 0) > 20)


def turn_over(source, pid, home):
    if source == "claude":
        return session(home, pid).get("status") not in (None, "busy")
    return not at_work(json.loads((home / HERE).read_text(encoding="utf-8")))


def until(ready, seconds, sleep=time.sleep):
    """True once `ready` holds twice in a row, within `seconds`."""
    held = 0
    for _ in range(seconds):
        held = held + 1 if ready() else 0
        if held == 2:
            return True
        sleep(1)
    return False


def finish(source, pid, start, pane, target, text, home=None, kill=os.kill, sleep=time.sleep, tmux=None, ask=run):
    """End the program after its turn, start the other one and give it `text`; returns what happened."""
    import watchdog
    from watchdog.resurrect import pane_is_bare_idle
    home, tmux = home or Path.home(), tmux or watchdog._default_run

    def enter(line):                   # `open-session`: the owner ordered it, so no latch holds it back
        watchdog._type_literal(pane, tmux, line, sleep, kind="open-session")
        sleep(0.5)
        watchdog.keys(pane, "Enter", kind="open-session", run=tmux)

    if not until(lambda: turn_over(source, pid, home), TURN_S, sleep):
        return "the turn did not end in %d s, nothing was ended" % TURN_S
    if not same_process(pid, start):
        return "the program had ended before, nothing was typed"
    kill(pid, signal.SIGTERM)
    if not until(lambda: not same_process(pid, start), END_S, sleep):
        return "%s did not end in %d s, nothing was typed" % (NAMES[source], END_S)
    if not until(lambda: pane_is_bare_idle(pane, tmux), SHELL_S, sleep):
        return "no empty shell in %s, nothing was typed" % pane
    if target == "agy":
        enter(cli_agy.START + " --dangerously-skip-permissions -i " + shlex.quote(text))
        return "agy started in %s" % pane
    # Claude Code's launcher shrinks and resumes only without arguments, so the message comes after the start
    enter("claude")

    def waits():
        from watchdog.start_again import _summary_question
        if _summary_question(pane, tmux):
            return False
        now = program(pane, ask)
        return bool(now) and session(home, now[1]).get("status") not in (None, "busy") \
            and watchdog.pane_at_idle_prompt(watchdog.capture_pane(pane, tmux))

    if not until(waits, CLAUDE_S, sleep):
        return "Claude Code started in %s, but takes no message; the hand-over is in %s" % (pane, home / HANDOVER)
    enter(text)
    return "Claude Code started in %s and has the message" % pane


def main(argv=None):
    p = argparse.ArgumentParser(prog="switch", description=__doc__.split("\n")[0])
    p.add_argument("target", choices=[*NAMES, "finish"])
    p.add_argument("rest", nargs="*", help=argparse.SUPPRESS)
    a = p.parse_args(argv)
    if a.target == "finish":
        source, pid, start, pane, target, text = a.rest
        print(finish(source, int(pid), start, pane, target, text))
    else:
        print(request(a.target))
    return 0


if __name__ == "__main__":
    sys.exit(main())
