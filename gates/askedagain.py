"""gates.askedagain -- has the owner written since the stored question was asked?

`hooks/stop-check-question-quality.sh` refuses a question that was delivered and not
answered. The stored question goes when the owner writes (`clear-question-dedup.sh`),
but it is stored some seconds after its message, so a prompt sent in between clears
nothing, and the next answer was refused as a repeat (22.12.2026, "U 6?"). The order in
the transcript decides instead: when Claude asked nothing between the owner's newest
prompt and the moment of storing, the stored question is older than that prompt.

`python3 -m gates.askedagain <stored question file>`, the Stop payload on stdin.
Exit 0: the owner wrote since. Exit 1: no, or it cannot be told, so the check stays on.
"""
import json
import os
import re
import sys
import time
from datetime import datetime

from gates import ownerlang, read_payload

MAX_BYTES = 8 * 1024 * 1024
BUDGET_S = 3
_ASSISTANT_RE = re.compile(rb'"type"\s*:\s*"assistant"')


def _asked_at(raw):
    """When Claude asked the owner in this line (epoch), or None for any other line."""
    if not _ASSISTANT_RE.search(raw):
        return None
    try:
        entry = json.loads(raw)
    except ValueError:
        return None
    if not isinstance(entry, dict) or entry.get("type") != "assistant" or entry.get("isSidechain"):
        return None
    content = (entry.get("message") or {}).get("content")
    if not any(isinstance(b, dict) and "❓" in str(b.get("text")) for b in content or ()):
        return None
    return datetime.fromisoformat(entry["timestamp"].replace("Z", "+00:00")).timestamp()


def owner_wrote_since(transcript, stored_at):
    """Whether the newest prompt of the owner came after the question stored at `stored_at` (epoch)."""
    for raw in ownerlang._lines_backwards(transcript, MAX_BYTES, deadline=time.monotonic() + BUDGET_S):
        turn = ownerlang.turn_of(raw)
        if turn and turn[0] == "prompt" and turn[1].strip():    # "" is a machine's text or a bare image
            return True
        asked = _asked_at(raw)
        if asked is not None and asked < stored_at:
            return False
    return False


def main():
    try:
        transcript = json.loads(read_payload())["transcript_path"]
        return 0 if owner_wrote_since(transcript, os.path.getmtime(sys.argv[1])) else 1
    except Exception as e:  # noqa: BLE001 -- not readable: the check stays on
        print("askedagain: %r" % e, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
