"""cli_own_writes -- which of the changed tickets does this session know already (#1522).

`stream-wait` ends when a ticket of the box changes. All accounts of the house
write on GitHub under one login, so the ticket does not say whether the session
that waits made the change itself: of 318 wakes on dev1 in three days (25.12. to
28.12.2026) 236 named only tickets the woken session had just written on.

The session's transcript does say it. A change is known when both hold:

- every comment made or edited since the last look is one this session wrote or read:
  its id stands in a tool result at or after the comment's last edit (`gh` prints it for
  a comment it posts, a read shows it), or in a `PATCH` of this session, or its text is
  the one given to `gh issue close --comment`, which prints no id;
- a changed label, a close, or a change with no comment at all has a `gh issue`
  command of this session for that ticket of this repository, and the command names
  every label that changed.

Anything else wakes: somebody else's comment or label, a write of a subagent or a
script that prints no id, a transcript that cannot be read. One gap is accepted: an
edit of the description by somebody else in the same span as this session's own edit
of that ticket is taken for its own, for GitHub shows no author of it here.
"""

import json
import os
import re
import sys
from datetime import datetime
from pathlib import Path

TAIL_BYTES = 32 * 1024 * 1024       # the end of a transcript, enough for days of an idle loop
CLOCK_SKEW_S = 5                    # GitHub's clock against this box's
_COMMENT_ID_RE = re.compile(r"#issuecomment-(\d+)")
_PATCHED_RE = re.compile(r"issues/comments/(\d+)")
_LABEL_FLAGS = ("--add-label", "--remove-label")


def _epoch(stamp):
    """ISO time -> epoch seconds, or None."""
    try:
        return datetime.fromisoformat(str(stamp).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def transcript_path(sid=None, projects_dir=None):
    """This session's transcript, or None."""
    from watchdog.sweep_jobs import _transcript_for_sid
    sid = sid or os.environ.get("CLAUDE_CODE_SESSION_ID")
    return _transcript_for_sid(projects_dir or Path.home() / ".claude" / "projects", sid)


def entries_since(path, since):
    """The transcript's entries from `since` (epoch) on that can hold a write or a read
    of a ticket, from its last TAIL_BYTES."""
    with open(path, "rb") as fh:
        size = os.fstat(fh.fileno()).st_size
        if size > TAIL_BYTES:
            fh.seek(size - TAIL_BYTES)
            fh.readline()
        for line in fh:
            if not any(word in line for word in (b"issuecomment-", b"gh issue", b"issues/comments/", b"tool_result")):
                continue
            try:
                entry = json.loads(line)
            except ValueError:
                continue            # the last line may be half written
            ts = _epoch(entry.get("timestamp")) if isinstance(entry, dict) else None
            if ts is not None and ts >= since:
                yield ts, entry


def _blocks(entry):
    content = (entry.get("message") or {}).get("content")
    return [b for b in content if isinstance(b, dict)] if isinstance(content, list) else []


def _result_text(block):
    content = block.get("content")
    if isinstance(content, str):
        return content
    return "\n".join(b.get("text") or "" for b in content or [] if isinstance(b, dict))


def issue_commands(command, cwd):
    """`[(ticket, repo or None, directory, labels, closing comment or None)]` of the
    `gh issue` writes in one Bash command. A comment of its own needs none: its id is printed."""
    from gates import opswait, selfservice
    from gates.shellcmd import split_top_level
    out, directory = [], cwd
    for segment in split_top_level(selfservice._capture_heredocs(command)[2]):
        tokens = selfservice._strip_prefix(selfservice._tokens_of(segment))
        if not tokens:
            continue
        if tokens[0] == "cd":
            directory = selfservice._apply_cd(directory, tokens)
        elif tokens[:2] == ["gh", "issue"] and tokens[2:3] and tokens[2] in ("edit", "close", "reopen"):
            labels = set(selfservice._all_flag_values(tokens, _LABEL_FLAGS))
            text = selfservice._flag_value(tokens, ("--comment", "-c")) if tokens[2] != "edit" else None
            out += [(int(key), opswait._repo_of(tokens), directory, labels, text)
                    for key in opswait._ticket_keys(tokens) if key.isdigit()]
    return out


class Session:
    """What this session wrote and read on tickets since the last look."""

    def __init__(self, entries, slug, slug_of):
        self.seen, self.labels, self.texts = {}, {}, {}
        self.slug, self.slug_of = slug.lower(), slug_of
        patched = {}                # tool call -> the comments it edits
        for ts, entry in entries:
            for block in _blocks(entry):
                if block.get("type") == "tool_result":
                    ids = _COMMENT_ID_RE.findall(_result_text(block)) + patched.pop(block.get("tool_use_id"), [])
                    for cid in map(int, ids):
                        self.seen[cid] = max(ts, self.seen.get(cid, 0))
                elif block.get("type") == "tool_use" and block.get("name") == "Bash":
                    command = (block.get("input") or {}).get("command") or ""
                    if "PATCH" in command:
                        patched[block.get("id")] = _PATCHED_RE.findall(command)
                    self._writes(command, entry.get("cwd"))

    def _writes(self, command, cwd):
        for number, repo, directory, labels, text in issue_commands(command, cwd):
            if (repo or (self.slug_of(directory) or "").lower()) == self.slug:
                self.labels.setdefault(number, set()).update(labels)
                self.texts.setdefault(number, set()).add((text or "").strip())

    def knows(self, number, old, new, comments):
        """`old` / `new` = `(updatedAt, labels)`, `new` None when the ticket left the
        box's set; `comments` = `[(id, last edit, text)]` since `old`."""
        for cid, edited, text in comments:
            if self.seen.get(cid, 0) + CLOCK_SKEW_S < edited and (text or "-").strip() not in self.texts.get(number, ()):
                return False
        if new is None:
            return number in self.labels
        moved = set(old[1]) ^ set(new[1])
        if moved:
            return moved <= self.labels.get(number, set())
        return bool(comments) or number in self.labels


def comments_since(slug, number, stamp, root):
    """`[(id, epoch of the last edit, text)]` of the comments made or edited after
    `stamp`, or None when they could not be read."""
    from gates import ghread
    rc, out, err = ghread._run(["gh", "api", "repos/%s/issues/%d/comments?since=%s&per_page=100"
                                % (slug, number, stamp)], root, 30, None, None)
    if rc != 0:
        sys.stderr.write("stream-wait: comments of #%d not read (%s)\n" % (number, (err or "").strip()[-160:]))
        return None
    after = _epoch(stamp)
    rows = [(c["id"], _epoch(c["updated_at"]), c.get("body")) for c in json.loads(out)]
    return [row for row in rows if row[1] > after]


def known_changes(old, new, root):
    """The tickets whose change between two fingerprints (`{number: (updatedAt, labels)}`)
    this session made or read itself. Any failure is the empty set (logged): it wakes."""
    from gates import ghread
    changed = [n for n in sorted(set(old) | set(new)) if old.get(n) != new.get(n)]
    try:
        path, slug = transcript_path(), ghread.canonical_slug(root)
        stamps = [old[n][0] for n in changed if n in old]
        if not (path and slug and stamps):
            return set()
        since = min(_epoch(s) for s in stamps) - CLOCK_SKEW_S
        slugs = {}

        def slug_of(directory):     # None = a `cd $X` nobody can follow here
            if directory and directory not in slugs:
                slugs[directory] = ghread.canonical_slug(directory)
            return slugs.get(directory)
        session = Session(entries_since(path, since), slug, slug_of)
        known = set()
        for n in changed:
            # a ticket that came in is work, whoever sent it
            comments = comments_since(slug, n, old[n][0], root) if n in old else None
            if comments is not None and session.knows(n, old[n], new.get(n), comments):
                known.add(n)
        return known
    except Exception as exc:  # noqa: BLE001 -- unsure is a wake, never a dead waiter; logged
        sys.stderr.write("stream-wait: own writes unreadable (%s: %s)\n" % (type(exc).__name__, exc))
        return set()
