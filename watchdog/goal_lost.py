"""#1522 -- which windows lost their `/goal` to an error, for the footer's `goal lost`.

Claude Code ends a goal by itself after an unrecoverable error, mostly a login that was
renewed under a running request (zbynekdrlik/claudy#350; seven projects in one week). The
next request works again, so the window looks healthy and works no backlog. The watchdog
never sets a goal (#1324, the owner's ruling), so the owner has to see it.

Reads the marks the goal jobs keep in ``state["goal_mark"]`` (#1435: also where the owner's
flag switched automatic goals off) and writes one file next to the watchdog's state on every
full sweep; `statusbar.goal_lost_segment` stops trusting it when it gets old. The goal jobs
visit only the newest transcript of a folder, so a second window there is read here.

`/goal clear` typed while a turn runs leaves no record when no goal is set, so it takes the
word away only between two turns.
"""
import json
import logging
import os
from pathlib import Path

from watchdog.goal_mark_refresh import refresh_goal_mark

_log = logging.getLogger(__name__)
DIR = "goal-lost"
KINDS = ("auth", "error", "failed")      # ended by Claude Code, not `met` and not the owner
SHOW_S = 7 * 86400                       # nobody set it again for a week: it is not missed


def lost(state, now):
    """``{session id: when}`` of the goals an error ended in the last SHOW_S."""
    marks = state.get("goal_mark")
    out = {}
    for sid, rec in (marks.items() if isinstance(marks, dict) else ()):
        mark = rec.get("mark") if isinstance(rec, dict) else None
        if not isinstance(mark, dict) or mark.get("state") != "cleared" or mark.get("clear_kind") not in KINDS:
            continue
        ts = mark.get("ts")
        if isinstance(ts, (int, float)) and now - ts < SHOW_S:
            out[str(sid)] = int(ts)
    return out


def refresh_known(state):
    """Read what was appended to every transcript a goal mark came from. ``tmtime`` stays as
    it was: `goal_dark_watch` compares it with the next sweep's to see that a window lives."""
    marks = state.get("goal_mark")
    for sid, rec in (list(marks.items()) if isinstance(marks, dict) else ()):
        path = rec.get("path") if isinstance(rec, dict) else None
        try:
            if path and os.path.getsize(path) != rec.get("off"):      # grown, or shrunk
                refresh_goal_mark(marks, sid, Path(path), rec.get("tmtime"), "goal-lost-note")
        except (OSError, ValueError, TypeError):    # gone, or a damaged record: it ages out (#519)
            continue


def _known(path):
    try:
        old = json.loads(path.read_text(encoding="utf-8")).get("lost")
        return old if isinstance(old, dict) else {}
    except (OSError, ValueError, AttributeError):       # none yet, or unreadable: write it anew
        return {}


def note(state, now, state_path, dry_run=False):
    """Write the file; one journal line for each goal that was not in it before."""
    if not dry_run:
        refresh_known(state)
    rows = lost(state, now)
    path = Path(state_path).parent / DIR / "status.json"
    known = _known(path)
    if not dry_run:
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps({"ts": int(now), "lost": rows}), encoding="utf-8")
            os.replace(tmp, path)
        except OSError as e:     # airuleset:script-ok a footer file, written again next sweep; logged
            _log.warning("goal-lost: footer file not written (%s)", e)
            return []
    return ["goal-lost-note: %s lost its goal to an error, shown in its footer (#1522)" % sid[:8]
            for sid, ts in rows.items() if known.get(sid) != ts]
