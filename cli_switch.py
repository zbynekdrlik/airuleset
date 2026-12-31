"""Switch a window between Claude Code and agy (#1631): `airuleset.py switch agy|claude`, `switch stop` takes it back.

The owner says it in the window, and the program there runs this command. `request` writes the hand-over (the end of
the conversation, what is not committed) and an order, and leaves the rest to a unit of its own, because a program
cannot end itself in the middle of its answer. `finish` waits until the answer is given, ends the program with SIGTERM
(Claude Code takes that as closed by the owner, `watchdog/start_again.py`), starts the other one in the same pane and
gives it a first message that names the hand-over. New words of the owner in between, or an Escape, take the order back.

The backlog loop goes along to agy, which starts with `/autopilot`. Claude Code brings a `/goal` of its own back with
the conversation; one that began in agy the owner starts again, because only he may arm a `/goal`.

Typed by hand, `agy` (`agy/start.sh`) and `claude` (its launcher) ask `by-hand` what to go on with (#1634).
"""
import argparse
import json
import os
import re
import shlex
import signal
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

REPO = Path(__file__).resolve().parent
sys.path.insert(0, str(REPO))

import cli_agy  # noqa: E402
from cli_session_live import proc_identity, same_process  # noqa: E402

NAMES = {"claude": "Claude Code", "agy": "agy"}
FOLDER = Path(".local/state/airuleset")                   # of the orders and hand-overs, one each per pane
STATE = Path(".gemini/state/airuleset")                   # of agy: `here-<conversation>.jsonl` and `loop-…`, written by agy/hook_adapter.py
MESSAGES, MESSAGE_MAX, SUMMARY_MAX, TOTAL_MAX = 40, 2_000, 8_000, 40_000
TAIL = 4 * 1024 * 1024
TURN_S, END_S, SHELL_S, CLAUDE_S = 600, 40, 30, 300
ENDS = ("end_turn", "stop_sequence", "refusal")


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


def rows_of(path):
    """The newest rows of a transcript."""
    try:
        with open(path, "rb") as f:
            f.seek(max(0, os.path.getsize(path) - TAIL))
            lines = f.read().decode("utf-8", "replace").splitlines()
    except OSError:                    # airuleset:script-ok agy named none, or it is gone
        return
    for line in lines:
        try:
            row = json.loads(line)
        except ValueError:             # airuleset:script-ok the first line of a tail is cut
            continue
        if isinstance(row, dict) and not row.get("isMeta") and not row.get("isSidechain"):
            yield row


def text_of(content):
    blocks = [{"type": "text", "text": content}] if isinstance(content, str) else content or []
    return "\n".join(b.get("text") or "" for b in blocks if isinstance(b, dict) and b.get("type") == "text").strip()


def owner_said(row):
    """What the owner typed, also while a turn ran (a `queued_command`), "" for a machine's words."""
    from watchdog.questions import _is_genuine_human_prompt
    if row.get("type") == "queue-operation":
        row = {"type": "user", "message": {"content": row.get("content") if row.get("operation") == "enqueue" else ""}}
    if not _is_genuine_human_prompt(row):
        return ""
    text = text_of((row.get("attachment") or {}).get("prompt") if row.get("type") == "attachment" else row["message"].get("content"))
    return "" if text.startswith(("<command-", "<local-command", "[Request interrupted")) else text


def said_in_claude(path):
    """[(who, text)]: typed words and answers, no tools, no notices."""
    out = []
    for row in rows_of(path):
        content = (row.get("message") or {}).get("content")
        who, text = (("summary", text_of(content)) if row.get("isCompactSummary") else
                     ("Claude Code", text_of(content)) if row.get("type") == "assistant" else
                     ("owner", "" if row.get("type") == "queue-operation" else owner_said(row)))      # it comes again as said
        if text:
            out.append((who, text))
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
        return "\n".join(ask(["git", *args], cwd=cwd).splitlines()[:40]) or "(git %s says nothing)" % args[0]

    return """# Hand-over from %s

Written %s by `airuleset.py switch`, folder %s. The owner switched the program in this window. What the
messages below ask for was asked there: go on with what is open, do not do it twice. Commands and subagents that %s
had in the background ended with it; what a subagent committed is in its worktree.

The backlog loop (`/autopilot`): %s
%s
## Not committed, and the last commits

```
%s
%s
%s
```

## The end of the conversation, oldest first

%s
""" % (name, time.strftime("%Y-%m-%d %H:%M %Z"), cwd, name, "it was running" if loop else "not running",
       "\nIts own `/goal`, not reached yet, so it is your task now:\n\n%s\n" % goal if goal and not loop else "",
       git("status", "--short", "--branch"), git("log", "--oneline", "-5"), git("worktree", "list"), "\n\n".join(reversed(parts)) or "(nothing was said)")


def first_message(source, target, loop, path):
    text = ("You take over this window from %s, the owner switched the program. Read %s first: the end of the "
            "conversation and what is not committed. Then go on with what is open." % (NAMES[source], path))
    if loop and target == "agy":
        return "/autopilot " + text
    return text + (" The backlog loop ran there; when no `/goal` is active here, ask the owner to type `/autopilot`." if loop else "")


def claude_work(transcript):
    """(what was said, its goal, does the backlog loop run)"""
    from cli_session_shrink import goal_active
    goal = goal_active(transcript)
    return said_in_claude(transcript), goal, goal is not None and (not goal or goal.startswith("STOP CONDITIONS"))      # what `/autopilot` arms


def handover_file(home, pane):
    return home / FOLDER / ("handover-%s.md" % (re.sub(r"\W", "", pane) or "shell"))


def last_file(home, cwd):
    """What agy did last in this folder, also after it was closed; written by agy/hook_adapter.py."""
    return home / STATE / ("last-%s.jsonl" % re.sub(r"\W", "-", os.path.realpath(cwd)))


def last_said(transcript):
    """When the owner or Claude Code said something; a session that was only opened and closed said nothing."""
    return max((when(row) for row in rows_of(transcript)
                if row.get("type") == "assistant" and row["message"].get("model") != "<synthetic>" or owner_said(row)), default=0)


def agy_works(projects_dir, sid):
    """The conversation `sid` of agy is in a turn or waits for a command of its own, for `watchdog/sweep_jobs.py`."""
    here = read(Path(projects_dir).parent.parent / STATE / ("here-%s.jsonl" % sid))
    return bool(here.get("busy")) or not here.get("idle", True)


def typed_at(home, sid, cwd, claude):
    """When a person last typed in agy's conversation `sid`, or in the one used last in this folder when `sid` is
    none of agy, with `claude` also in the newest conversation of Claude Code here; 0 for never. `watchdog/questions.py` takes it as the answer
    to a question that one of the two programs asked: agy keeps no transcript among Claude Code's, and a window can
    change its program between question and answer."""
    from cli_claude_scripts import encode_project_dir
    from watchdog.questions import _is_genuine_human_prompt
    state, best = home / STATE, 0
    if not state.is_dir():
        return 0
    files = [state / ("prompt-%s.jsonl" % re.sub(r"[^\w-]", "_", str(one)))         # agy/hook_adapter.py: `new_prompt`
             for one in (sid, read(last_file(home, cwd)).get("conversation"))]
    path = files[0] if files[0].exists() else files[1]
    words = read(path).get("words")
    if _is_genuine_human_prompt({"type": "user", "message": {"content": words}}) and not re.match(r"\s*/[a-z][\w-]*(\s|$)", str(words)):
        best = when({"timestamp": read(path).get("at")}) or path.stat().st_mtime
    if claude:
        newest = max((home / ".claude/projects" / encode_project_dir(cwd)).glob("*.jsonl"), key=os.path.getmtime, default=None)
        best = max([best, *(when(row) for row in rows_of(newest) if owner_said(row))]) if newest else best
    return best


def open_here(name, cwd, ask=run):
    """The program runs in some terminal in this folder."""
    for line in ask(["ps", "-u", str(os.getuid()), "-o", "pid=,tty=,comm="]).splitlines():
        pid, tty, comm = line.split(None, 2)
        try:
            if comm.strip() == name and tty != "?" and os.readlink("/proc/%s/cwd" % pid) == os.path.realpath(cwd):
                return True
        except OSError:                # airuleset:script-ok it has just ended
            continue
    return False


def worked_in_claude(home, cwd, since):
    """The conversation of this folder in which something was said last, after `since`; None for none. One of a program
    (`claude -p`) is nobody's window."""
    from cli_claude_scripts import encode_project_dir
    from cli_session_shrink import shown_entrypoint
    best = None
    for path in sorted((home / ".claude/projects" / encode_project_dir(cwd)).glob("*.jsonl"), key=os.path.getmtime, reverse=True):
        if os.path.getmtime(path) <= since:
            break                      # nor can an older file hold anything later
        said = 0 if (shown_entrypoint(path) or (0, ""))[1].startswith("sdk") else last_said(path)
        if said > since:
            best, since = path, said
    return best


def opened_by_watchdog(home, cwd):
    """`watchdog/start_again.py` typed `claude`, no person: the session comes back as it was, without new work."""
    try:
        state = json.loads((home / ".claude/api-watchdog-state.json").read_text(encoding="utf-8"))
        todo = state["start_again"]["todo"].values()
    except (OSError, ValueError, KeyError):        # airuleset:script-ok it opens nothing
        return False
    return any(r.get("typed") and os.path.realpath(r["cwd"]) == os.path.realpath(cwd) for r in todo)


def by_hand(target, home, cwd, ask=run):
    """(arguments for a program the owner typed, a line for him): whoever worked in this folder last, his work goes on."""
    from agy import loop
    here = read(last_file(home, cwd))
    path = worked_in_claude(home, cwd, here.get("at", 0))
    source = "claude" if path else "agy" if here else target
    model = ["--model", here["model"]] if target == "agy" and here.get("model") else []         # else the dearest
    # `--continue` takes the newest conversation, also one without a word, and opens a new one when there is none
    mine = [] if target == "claude" else [*model, "--conversation", here["conversation"]] if here else ["--continue"]
    if target == "agy" and open_here(target, cwd, ask):
        return model, "airuleset: agy v tomto priečinku už beží v inom okne, preto začína nový rozhovor. Dva naraz si navzájom prepisujú súbory."
    if source == target:
        kept = home / STATE / here["loop"] if here and target == "agy" else None
        if kept and kept.exists() and not read(kept).get("rests") and here.get("end") != "USER_CANCELED":        # Escape
            mine += ["-i", loop.REOPENED]
        return mine, ""
    if target == "claude" and opened_by_watchdog(home, cwd):
        return mine, ""
    if open_here(source, cwd, ask):
        return mine, "airuleset: %s v tomto priečinku ešte beží, preto jeho prácu nepreberám. Dva naraz si navzájom prepisujú súbory." % NAMES[source]
    said, goal, runs = claude_work(path) if path else (said_in_agy(here["transcript"]), None, (home / STATE / here["loop"]).exists())
    out = handover_file(home, os.environ.get("TMUX_PANE") or "")
    write(out, handover(NAMES[source], said, runs, cwd, ask, goal or ""))
    return [*model, "-i" if target == "agy" else "--", first_message(source, target, runs, out)], ""


def order_file(home, pane):
    return home / FOLDER / ("switch-%s.json" % re.sub(r"\W", "", pane))


def ordered(home, pane):
    """The switch that waits for the end of the turn in this pane, {} for none."""
    path = order_file(home, pane)
    try:
        order = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):      # airuleset:script-ok no order
        return {}
    return order if time.time() - order["at"] < TURN_S + 60 and same_process(order["pid"], order["start"]) else {}


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    tmp = path.with_suffix(".tmp")
    tmp.touch(mode=0o600)
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)


def request(target, home=None, ask=run, user=None, pane=None):
    """Prepare the switch and start `finish`; returns the text for the program that asked."""
    import airuleset
    from watchdog import user_unit
    home, user = home or Path.home(), user or airuleset._current_user()
    pane = pane or os.environ.get("TMUX_PANE") or ""
    if target == "stop":
        there = bool(pane) and bool(ordered(home, pane))
        order_file(home, pane).unlink(missing_ok=True)
        return "The switch is taken back, this program stays." if there else "No switch was under way."
    if user not in cli_agy.AGY_ACCOUNTS:
        raise SystemExit("switch: the account %s has only Claude Code; airuleset adds it to AGY_ACCOUNTS (cli_agy.py)" % user)
    now = program(pane, ask) if pane else None
    if not now:
        raise SystemExit("switch: neither Claude Code nor agy runs in this tmux window (pane %r)" % pane)
    source, pid, start = now
    if source == target:
        raise SystemExit("switch: %s runs here already" % NAMES[target])
    if ordered(home, pane):
        raise SystemExit("switch: it is under way already. End the turn, or take it back with `switch stop`.")
    if source == "claude":
        if not (home / ".local/bin/agy").exists():
            raise SystemExit("switch: agy is not installed in this account; that is airuleset's part (docs/switch-to-agy.md)")
        if ask(["bash", "-c", cli_agy.LINE + " login --status > /dev/null 2>&1 && echo yes"], timeout=60).strip() != "yes":
            raise SystemExit("switch: agy is not signed in in this account. The owner does it once: `agy` in this window, then its sign-in.")
        rec = session(home, pid)
        paths = sorted((home / ".claude/projects").glob("*/%s.jsonl" % rec.get("sessionId")), key=os.path.getmtime)
        if not paths:
            raise SystemExit("switch: the conversation of this session was not found, nothing would be handed over")
        cwd, transcript = rec["cwd"], str(paths[-1])
        shell = shell_folder(pane, ask)
        if os.path.realpath(cwd) != os.path.realpath(shell):
            raise SystemExit("switch: this session works in %s, the window stands in %s, and there both programs start. Leave the "
                             "worktree first (commit, then ExitWorktree with action keep), then switch again." % (cwd, shell))
        said, goal, loop = claude_work(transcript)
    else:
        here = conversation(home, pid)
        if not here:
            raise SystemExit("switch: the conversation of this agy was not found, nothing would be handed over")
        cwd, transcript, goal = here["cwd"], here.get("transcript") or "", None
        said, loop = said_in_agy(transcript), (home / STATE / here["loop"]).exists()
    out = handover_file(home, pane)
    write(out, handover(NAMES[source], said, loop, cwd, ask, goal or ""))
    order = {"source": source, "target": target, "pid": pid, "start": start, "pane": pane, "transcript": transcript,
             "at": time.time(), "text": first_message(source, target, loop, out)}
    write(order_file(home, pane), json.dumps(order))
    ok, why = user_unit.launch("airuleset-switch-%d-%d" % (pid, order["at"]), str(home), [sys.executable, str(REPO / "cli_switch.py"), "finish", pane],
                               TURN_S + END_S + SHELL_S + CLAUDE_S + 60, env_keys=("PATH", "HOME", "LANG", "TMUX_TMPDIR"), env_prefixes=())
    if not ok and why != user_unit.TIMEOUT_WHY:
        order_file(home, pane).unlink()
        raise SystemExit("switch: the unit that does it could not start (%s); nothing changed" % why)
    return ("%s ends when this turn is over, and %s starts in the same window. The hand-over is in %s. End the turn now with one "
            "short sentence to the owner; start nothing else. `switch stop` takes it back." % (NAMES[source], NAMES[target], out))


def read(path):
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):      # airuleset:script-ok it is gone, or no JSON
        return {}
    return doc if isinstance(doc, dict) else {}


def conversation(home, pid):
    """What agy with this pid wrote last about itself, {} for nothing."""
    return max((d for d in map(read, (home / STATE).glob("here-*.jsonl")) if d.get("pid") == pid), key=lambda d: d["at"], default={})


def shell_folder(pane, ask=run):
    """The folder of the shell under the program."""
    try:
        return os.readlink("/proc/%d/cwd" % int(ask(["tmux", "display-message", "-p", "-t", pane, "#{pane_pid}"])))
    except (OSError, ValueError):
        return ""


def at_work(here, now=None):
    """agy is in a turn. It takes ten answers "go on" of a Stop hook in a row; the next one it drops without a word,
    so a Stop that no model call follows was the end."""
    return bool(here.get("busy")) and not (here.get("event") == "Stop" and (now or time.time()) - here.get("at", 0) > 20)


def turn(order, home):
    """"over", "back" when the owner stopped it or wrote something new, "" while it runs."""
    new = [row for row in rows_of(order["transcript"]) if when(row) > order["at"]]
    if order["source"] == "agy":
        here = conversation(home, order["pid"])
        if here.get("end") == "USER_CANCELED" and here["at"] > order["at"] or any(row.get("type") == "USER_INPUT" for row in new):
            return "back"
        return "over" if here.get("at", 0) > order["at"] and not at_work(here) else ""
    # Not by the status: an armed `/goal` begins the next turn at once, and a dialog is no end. Words typed while the
    # last answer is written stand as `enqueue` before its end and become a row of the owner after it.
    if any(owner_said(row) or row.get("type") == "user" and text_of((row.get("message") or {}).get("content")).startswith("[Request interrupted")
           for row in new):
        return "back"
    return "over" if any(row.get("type") == "assistant" and row["message"].get("stop_reason") in ENDS for row in new) else ""


def when(row):
    try:
        return datetime.fromisoformat((row.get("timestamp") or row["created_at"]).replace("Z", "+00:00")).timestamp()
    except (KeyError, ValueError, AttributeError):
        return 0


def until(ready, seconds, sleep=time.sleep):
    """True once `ready` holds twice in a row, within `seconds`."""
    held = 0
    for _ in range(seconds):
        held = held + 1 if ready() else 0
        if held == 2:
            return True
        sleep(1)
    return False


def finish(pane, home=None, kill=os.kill, sleep=time.sleep, tmux=None, ask=run):
    """Carry out the order of this pane; returns (did it work, what happened)."""
    import watchdog
    from watchdog.pane_text import _input_box_head_text
    from watchdog.resurrect import pane_is_bare_idle
    from watchdog.start_again import _summary_question
    home, tmux = home or Path.home(), tmux or watchdog._default_run
    order = ordered(home, pane)
    if not order:
        return False, "no order"
    source, target, pid, start = (order[k] for k in ("source", "target", "pid", "start"))

    def enter(line):                   # `open-session`: the owner ordered it, so no latch holds it back
        watchdog._type_literal(pane, tmux, line, sleep, kind="open-session")
        sleep(0.5)
        watchdog.keys(pane, "Enter", kind="open-session", run=tmux)

    said = []

    def ended():
        said[:] = [turn(order, home) if ordered(home, pane) else "back"]
        return said[0] == "over"

    for _ in range(3):                 # `until` looks every second; an order taken back needs no ten minutes
        if until(lambda: ended() or said[0] == "back", TURN_S // 3, sleep):
            break
    order_file(home, pane).unlink(missing_ok=True)
    if said[0] != "over":
        return False, "taken back" if said[0] else "the answer did not end in %d s" % TURN_S
    kill(pid, signal.SIGTERM)
    if not until(lambda: not same_process(pid, start), END_S, sleep):
        return False, "%s does not end" % NAMES[source]
    for path in (home / STATE).glob("here-*.jsonl"):
        if read(path).get("pid") == pid:
            path.unlink(missing_ok=True)           # the watchdog must not bring it back

    def shell():
        if watchdog.pane_in_mode(pane, tmux):       # somebody scrolled up: a typed line would go there
            tmux(["tmux", "copy-mode", "-q", "-t", pane])
        return pane_is_bare_idle(pane, tmux) and not watchdog.pane_in_mode(pane, tmux)

    if not until(shell, SHELL_S, sleep):
        return False, "%s ended, but the window shows no empty shell. Start %s by hand" % (NAMES[source], target)
    if target == "agy":
        enter(cli_agy.LINE + " -i " + shlex.quote(order["text"]))
        if not until(lambda: (program(pane, ask) or ("",))[0] == "agy", SHELL_S, sleep):
            return False, "agy did not start, the window shows why"
        return True, "agy started in %s" % pane
    # Claude Code's launcher shrinks and resumes only without arguments, so the message comes after the start.
    # It would hand over what agy did itself, as for one that the owner typed.
    last = last_file(home, shell_folder(pane, ask))
    did = last.read_text(encoding="utf-8") if last.exists() else ""
    last.unlink(missing_ok=True)
    enter("claude")
    works = []

    def takes():
        if _summary_question(pane, tmux):
            return False
        now = program(pane, ask)
        status = session(home, now[1]).get("status") if now else None
        works.append(status == "busy")
        # a `/goal` that came back may work at once; then the message waits in the queue for the next step
        return (status in ("idle", "shell") or len(works) > 10 and all(works[-10:])) and _input_box_head_text(watchdog.capture_pane(pane, tmux)) == ""

    if not until(takes, CLAUDE_S, sleep):
        if did:
            write(last, did)           # the next `claude` hands it over
        return False, "Claude Code started, but takes no message; the hand-over lies in ~/%s" % FOLDER
    enter(order["text"])
    return True, "Claude Code started in %s and got the message" % pane


def tell(pane, text):
    """Everybody who looks at the window; when nothing runs in it any more, the text stays there too."""
    for client in run(["tmux", "list-clients", "-t", pane, "-F", "#{client_name}"]).split():
        run(["tmux", "display-message", "-c", client, "-d", "20000", text])
    tty = run(["tmux", "display-message", "-p", "-t", pane, "#{pane_tty}"]).strip()
    if tty and not program(pane):
        with open(tty, "w") as f:
            f.write("\r\n%s\r\n" % text)


def main(argv=None):
    p = argparse.ArgumentParser(prog="switch", description=__doc__.split("\n")[0])
    p.add_argument("target", choices=[*NAMES, "stop", "finish", "by-hand"])
    p.add_argument("pane", nargs="?", help=argparse.SUPPRESS)
    a = p.parse_args(argv)
    if a.target == "by-hand":
        args, note = by_hand(a.pane, Path.home(), os.getcwd())
        print("".join(x + "\n" for x in args), end="")
        pane = os.environ.get("TMUX_PANE")
        if note and pane:              # what is printed goes away when the program draws its screen
            tell(pane, note)
        elif note:
            print(note, file=sys.stderr)
        return 0
    if a.target != "finish":
        print(request(a.target))
        return 0
    ok, said = finish(a.pane)
    print(said)
    if not ok:                         # the owner looks at this window and waits
        tell(a.pane, "airuleset switch: " + said)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
