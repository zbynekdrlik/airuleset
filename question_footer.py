"""A question to the owner goes into the map the footer's `U` reads (#1648).

`hooks/question-to-footer.sh` starts this at Stop with the hook's payload on stdin. A question is
the last `❓ ASKED:` line of the message, else a `❓` that starts its last line. What is kept is the
whole block, so `airuleset.py question-block` can show it again: from its `**Otázka — projekt …:**`
line down to the marker, or without such a line the paragraph of the marker with up to three above.

The gates run beside this hook, so it waits for their verdict: a draft one of them refused is not
recorded, the rewrite is. `/tmp/claude-discord-lastq-<sid>` holds the last recorded question until a
person types (`clear-question-dedup.sh`); the same line again keeps the block that is there.
"""
import json
import os
import re
import stat
import sys
import time

BLOCK_MAX = 1800             # characters, `notify.record_question` cuts there too
KEY_MAX = 1500               # as stop-check-question-quality.sh cuts it
DECISION_MAX = 280
SETTLE_S = 3                 # the gates answer within it
PENDING_MAX_S = 7            # a gate that still reads holds its marker no longer than this
REFUSED_S = 12               # older markers belong to an earlier turn
GATES = ("question-quality", "owner-language")

_ASKED = re.compile(r"❓\s*\**\s*ASKED\s*\**\s*:", re.I)
_LAST = re.compile(r"\s*[*_>~#-]*\s*❓")
_LABEL = re.compile(r"^\s*(?:NEEDS\s+YOU|ASKED|Question)\s*:?\s*", re.I)
_BOLD_LABEL = re.compile(r"^(\s*[*_>~-]*\s*)❓\s*\**\s*(?:NEEDS\s+YOU|ASKED|Question)\**\s*:?\**\s*", re.I)
_HEAD = re.compile(r"Ot[áa]zka\s*[—–-]")
_ARM = re.compile(r"❓.*(?:vlož|vloz|pastni|paste).*/goal", re.I)
_ANY = re.compile(r"❓\s*\**\s*(?:NEEDS\s+YOU|ASKED)")
_CHROME = re.compile(r"\s*(?:#|---)")
_HEADING = re.compile(r"^\s*#{1,6}\s+")
_OPTION = re.compile(r"\s*•\s*|- ")


def _marker(lines):
    """Index of the line that asks, or None."""
    asked = [i for i, line in enumerate(lines) if _ASKED.search(re.sub(r"`[^`]*`", "", line))]
    if asked:
        return asked[-1]
    filled = [i for i, line in enumerate(lines) if line.strip()]
    return filled[-1] if filled and _LAST.match(lines[filled[-1]]) else None


def _paragraph_above(lines, end):
    """(start, end) of the paragraph that ends at or above `end`; end < 0 when there is none."""
    while end >= 0 and not lines[end].strip():
        end -= 1
    start = end
    while start > 0 and lines[start - 1].strip():
        start -= 1
    return start, end


def _cut(lines, m):
    """The lines of the question that ends at line `m`; headings and rules go, line `m` stays."""
    def part(first, end):
        return [_HEADING.sub("", line) if i == m else line
                for i, line in enumerate(lines[first:end + 1], first) if i == m or not _CHROME.match(line)]
    head = next((i for i in range(m, max(-1, m - 40), -1) if _HEAD.search(lines[i])), None)
    if head is not None:
        return part(head, m)
    start, _ = _paragraph_above(lines, m)
    block = lines[start:m] + part(m, m)
    for _ in range(3):
        if len("\n".join(block)) >= 600:
            break
        first, end = _paragraph_above(lines, start - 1)
        if end < 0:
            break
        block, start = part(first, end) + block, first
    return block


def _render(block):
    """Options are numbered, because the owner answers with a number; the marker keeps only its sign."""
    out, n = [], 0
    for line in block:
        line = _BOLD_LABEL.sub(r"\1❓ ", line)
        option = _OPTION.match(line)
        if option:
            n += 1
            line = "%d. %s" % (n, line[option.end():])
        out.append(line)
    text, decision = "\n".join(out).strip(), out[-1].strip()
    if len(text) > BLOCK_MAX:
        decision = decision[-DECISION_MAX:]
        text = text[:BLOCK_MAX - len(decision) - 3] + "\n… " + decision
    return text


def question_of(message):
    """(the line that asks, its block) of a message, or None."""
    lines = message.split("\n")
    m = None if any(_ARM.search(line) for line in lines) else _marker(lines)
    if m is None:
        return None
    line = lines[m]
    asked = list(_ASKED.finditer(line))
    key = line[asked[-1].end():] if asked else line[line.rindex("❓") + 1:]
    key = _LABEL.sub("", key.replace("**", ""), count=1).strip()
    block = _render(_cut(lines, m))
    return (key[:KEY_MAX] or block[:KEY_MAX]), block


def _age(path):
    """Seconds since our own plain file `path` was written, or None: no such file, or not ours."""
    try:
        st = os.lstat(path)
    except OSError:
        return None
    return time.time() - st.st_mtime if stat.S_ISREG(st.st_mode) and st.st_uid == os.getuid() else None


def refused(sid, settle=SETTLE_S):
    """Wait for the gates; the name of the one that refused this turn, or None."""
    time.sleep(settle)
    while 0 <= (_age("/tmp/airuleset-question-quality-pending-" + sid) or -1) < PENDING_MAX_S:
        time.sleep(0.2)
    for gate in GATES:
        age = _age("/tmp/airuleset-%s-block-%s" % (gate, sid))
        if age is not None and 0 <= age < REFUSED_S:
            return gate
    return None


def _sid(payload):
    return re.sub(r"[^A-Za-z0-9._-]", "", str(payload.get("session_id") or ""))


def _read(path):
    try:
        with open(path, encoding="utf-8") as fh:
            return fh.read()
    except (OSError, UnicodeDecodeError):
        return None


def record(payload, settle=SETTLE_S):
    """Returns (status, reason) for the log, or None when the turn asks nothing."""
    import notify
    asked_at = time.time()       # not after the wait: an answer typed meanwhile is newer than the question
    message = (payload.get("last_assistant_message") or "").encode("utf-8", "replace").decode("utf-8")
    sid = _sid(payload)
    found = question_of(message)
    if found is None:
        return ("suppressed", "marker-not-on-last-line", sid) if _ANY.search(message) else None
    if not sid:                  # nothing could ever take such an entry out again
        return "not-recorded", "no-session", "-"
    key, block = found
    last = "/tmp/claude-discord-lastq-" + sid
    if _read(last) == key and "suppressed:" + sid in notify.load_questions():
        return "suppressed", "repeat", sid
    gate = refused(sid, settle)
    if gate:
        return "suppressed", gate + "-rewrite", sid
    if not notify.record_question(sid, payload.get("cwd") or "", block, now=asked_at):
        print("question-to-footer: the question could not be recorded, the footer does not show it", file=sys.stderr)
        return "not-recorded", "map", sid
    try:
        with open(last, "w", encoding="utf-8") as fh:
            fh.write(key)
    except OSError as e:         # the footer has it; the gate will take a repeat for a new question
        return "recorded", type(e).__name__, sid
    return "recorded", "", sid


def main():
    try:
        payload = json.loads(sys.stdin.read())
        if not isinstance(payload, dict):
            raise ValueError("no object")
    except ValueError as e:
        print("question-to-footer: the Stop payload is unreadable (%s), nothing recorded" % e, file=sys.stderr)
        return
    try:
        done = record(payload, float(os.environ.get("AIRULESET_QUESTION_SETTLE_S") or SETTLE_S))
    except Exception as e:  # noqa: BLE001 -- a lost question must leave a line
        print("question-to-footer: %r, nothing recorded" % e, file=sys.stderr)
        done = "not-recorded", type(e).__name__, _sid(payload)
    if done:
        import notify
        notify.log_delivery(done[0], kind="question", key=done[2], reason=done[1])


if __name__ == "__main__":
    main()
