"""#1435 -- the `/goal` mark refresh shared by dark_watch and Job 20.

On a box with the owner flag `~/.claude/watchdog-disable-goal` dark_watch never
runs, so Job 20 (which since #1435 runs there) keeps `state["goal_mark"]`
itself; otherwise its one-glance read every owner-armed loop as not armed.
A leaf module because watchdog/goal.py sits at its size-ratchet ceiling.
"""


def refresh_goal_mark(off_state, sid, tpath, tmtime, loc):
    """Advance ``off_state[sid]`` to the session's newest `/goal` marker;
    returns ``(rec_before, seed_log)``."""
    from watchdog import goal
    rec = off_state.get(sid)
    off = rec.get("off") if isinstance(rec, dict) else None
    prior_mark = rec.get("mark") if isinstance(rec, dict) else None
    # #675 -- a mark stamped by an older parser version is reseeded from EOF.
    older = None
    if not (isinstance(rec, dict)
            and rec.get("pv") == goal._GOAL_MARK_PARSER_VERSION):
        off, older, prior_mark = None, prior_mark, None
    new_off, new_mark, seedlog = goal._seed_or_scan_marker(tpath, off, loc, sid)
    # the incremental scan returns None when no NEW marker was appended: keep
    # the last known one (CC writes the arm marker once).
    mark = new_mark if new_mark is not None else prior_mark
    # #1522 -- the reseed stopped at its cap (``seedlog``): an END the older parser
    # had read stays, an arm it had read does not (it may have ended since).
    if mark is None and seedlog and isinstance(older, dict) and older.get("state") == "cleared":
        mark = older
    off_state[sid] = {"off": new_off, "mark": mark, "tmtime": tmtime, "path": str(tpath),
                      "pv": goal._GOAL_MARK_PARSER_VERSION}   # #675 reseed stamp
    return rec, seedlog


def lane_goal_mark(state, sid, tpath, tmtime, loc):
    """Job 20's mark refresh under the goal flag; returns the marks dict."""
    marks = state.setdefault("goal_mark", {})
    refresh_goal_mark(marks, sid, tpath, tmtime, loc)
    return marks
