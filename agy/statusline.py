#!/usr/bin/env python3
"""The footer of agy (#1631): the segments of Claude Code's footer from the same caches, plus the loop of
`/autopilot`, which agy does not show itself. agy sends JSON on stdin at every change of its state."""
import json
import os
import re
import sys
import time
from datetime import datetime
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "agy"))
GREEN, YELLOW, RED = 40, 220, 196


def colour(text, code):
    return "\033[38;5;%dm%s\033[0m" % (code, text)


def usage(quota):
    """`wk 16%(2d)` for each length of a limit, the fullest of the model groups."""
    fullest = {}
    for key, q in quota.items():
        if isinstance(q, dict) and isinstance(q.get("remaining_fraction"), (int, float)) and not q.get("disabled"):
            label = "wk" if "week" in key else "5h" if re.search(r"5|five|hour", key) else key.split("-")[-1]
            used = round(100 * (1 - q["remaining_fraction"]))
            if used >= fullest.get(label, (-1,))[0]:
                fullest[label] = (used, q.get("reset_time") or "")
    out = []
    for label, (used, reset) in sorted(fullest.items()):
        try:
            s = datetime.fromisoformat(reset.replace("Z", "+00:00")).timestamp() - time.time()
        except (ValueError, AttributeError):       # airuleset:script-ok the limit is shown without its reset
            s = 0
        when = "(%dd)" % round(s / 86400) if s >= 86400 else "(%dh)" % round(s / 3600) if s >= 3600 else "(%dm)" % (s // 60 + 1) if s > 0 else ""
        out.append(colour("%s %d%%" % (label, used), GREEN if used < 70 else YELLOW if used < 90 else RED) + "\033[2m%s\033[0m" % when)
    return out


def model(m):
    """`helium-xh` of "Gemini Helium (XHigh)"."""
    name = (m.get("display_name") or m.get("id") or "") if isinstance(m, dict) else str(m or "")
    effort = re.search(r"\((\w+)\)", name)
    name = re.sub(r"\(\w+\)|gemini", "", name, flags=re.I).strip().lower().replace(" ", "-")
    short = {"xhigh": "-xh", "high": "-h", "medium": "-m", "low": "-l"}.get((effort[1] if effort else "").lower(), "")
    return ["\033[36m%s%s\033[0m" % (name, short)] if name else []


def context(window):
    now = window.get("current_usage") or {}
    size = sum(v for k, v in now.items() if k != "output_tokens" and isinstance(v, int))
    return ["ctx %dK" % round(size / 1000)] if size else []


def loop_state(sid):
    import hook_adapter
    import loop
    path = hook_adapter.STATE / hook_adapter.state_name("loop", sid)
    if not path.exists():
        return []
    rests = loop.kept(path).get("rests")
    return [colour("loop rests", RED) if rests else colour("loop", GREEN)]


def bar(name, *args):
    import statusbar
    return [getattr(statusbar, name)(*args)]


def line(d):
    cwd = (d.get("workspace") or {}).get("current_dir") or d.get("cwd") or os.getcwd()
    parts = (lambda: usage(d.get("quota") or {}), lambda: model(d.get("model")),
             lambda: bar("tickets_segment", cwd), lambda: loop_state(d.get("conversation_id") or ""),
             lambda: bar("disk_segment"), lambda: bar("quota_segment"),
             lambda: context(d.get("context_window") or {}))
    segs = []
    for part in parts:
        try:
            segs += [s for s in part() if s]
        except Exception as e:  # noqa: BLE001 -- one segment must not take the others with it
            print("agy footer: %r" % e, file=sys.stderr)
    return "  ".join(segs)


if __name__ == "__main__":
    try:
        given = json.loads(sys.stdin.read() or "{}")
    except ValueError:                 # airuleset:script-ok an empty footer says nothing wrong
        given = {}
    print(line(given if isinstance(given, dict) else {}))
