"""#1610 — one typist per pane, across processes.

Until the fast goal delivery every machine keystroke came from the watchdog's sweep, one after
the other. The delivery unit is a second process, and the sweep's janitor would take a `/goal`
line it is half through typing for a stranded one. So the unit calls `begin()`, and its first
key marks the pane as its own; `tmux_io.keys`, the one place that types, withholds every key of
another process into that pane while the mark is young and its writer lives.
"""
import json
import os
import time
from pathlib import Path

HOLD_S = 30                 # a goal is typed, checked and sent in under ten seconds
_mine = False


def path():
    return Path.home() / ".claude" / "goal-typing.json"


def begin():
    global _mine
    _mine = True


def end():
    global _mine
    _mine = False
    path().unlink(missing_ok=True)


def taken(pane_id, logs=None, now=None):
    """True when another live process types into `pane_id` right now. In the process that
    called `begin` it marks the pane instead."""
    now = time.time() if now is None else now
    if _mine:
        path().write_text(json.dumps({"pane": pane_id, "ts": now, "pid": os.getpid()}))
        return False
    try:
        mark = json.loads(path().read_text())
        fresh = mark["pane"] == pane_id and 0 <= now - mark["ts"] < HOLD_S and mark["pid"] != os.getpid()
        held = bool(fresh and os.path.exists("/proc/%d" % mark["pid"]))
    except (OSError, ValueError, KeyError, TypeError):
        held = False        # no mark, or one that cannot be read, holds nobody back
    if held and isinstance(logs, list):
        logs.append("withheld a keystroke into %s: the goal unit is typing there" % pane_id)
    return held
