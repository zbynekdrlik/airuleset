"""cli_own_writes -- which of the changed tickets did this session change itself (#1522).

`stream-wait` ends when a ticket of the box changes. All accounts of the house
write on GitHub under one login, so the ticket does not say whether the session
that waits made the change itself: of 318 wakes on dev1 in three days (25.12. to
28.12.2026) 236 named only tickets the woken session had just written on.

The session's transcript does say it. Every Bash call stands there with its start,
its end and its output. A change is the session's own when all of this holds:

- every comment made or edited since the last look was written while a call of this
  session ran that posted it (its id is in the output), patched it, or closed the
  ticket with that text;
- every label that came was added, and every label that went was removed, by a
  `gh issue edit` of this session for that ticket of this repository since the last
  look; a closed ticket was closed by its `gh issue close`;
- nothing happened on the ticket after the last of these writes.

Anything else wakes: a comment only read, a write of a subagent or of a script that
prints no id, a refused command, a repository that is not plain from the command, a
transcript that cannot be read. A missed answer costs hours, one wake too many costs
a turn. One gap is accepted: a description that somebody else edited between the last
look and a later write of this session on the same ticket, for the ticket shows
neither the edit nor its author here.
"""

import json
import os
import re
import shlex
import sys
from collections import namedtuple
from datetime import datetime
from pathlib import Path

TAIL_BYTES = 32 * 1024 * 1024       # the end of a transcript, enough for days of an idle loop
CLOCK_SKEW_S = 5                    # GitHub's clock against this box's
SAME_WRITE_S = 2                    # a comment and the `updatedAt` it causes
PAGE = 100
MAX_CHANGED = 20                    # one read or two for each: more than this is no idle box
_CALL_WORDS = (b"gh issue", b"gh pr", b"design-record", b"issues/comments/")
_COMMENT_ID_RE = re.compile(r"#issuecomment-(\d+)")
_PATCHED_RE = re.compile(r"issues/comments/(\d+)")
_POSTS_RE = re.compile(r"\bgh\s+(?:issue|pr)\s+comment\b|\bdesign-record\b")
_WRITE_RE = re.compile(r"\bgh\s+issue\s+(?:edit|close|reopen)\b")
_ELSEWHERE_RE = re.compile(r"[()`]|\bGH_REPO\b|\b(?:pushd|popd)\b")   # the directory is not plain
_HEREDOC_MIDLINE_RE = re.compile(r"(?<!<)<<-?\s*(['\"]?)\w+\1[ \t]*[^\s]")   # its body is not cut out
_ISSUE_VERBS = {"edit": ("--add-label", "--remove-label", "--add-assignee", "--remove-assignee",
                         "--add-project", "--remove-project", "--milestone", "-m", "--title", "-t",
                         "--body", "-b", "--body-file", "-F"),
                "close": ("--comment", "-c", "--reason", "-r"),
                "reopen": ("--comment", "-c")}

Call = namedtuple("Call", "start end command cwd output")
Write = namedtuple("Write", "verb number repo directory added removed text")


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


def _result_text(block):
    content = block.get("content")
    if isinstance(content, str):
        return content
    return "\n".join(b.get("text") or "" for b in content or [] if isinstance(b, dict))


def calls_since(path, since):
    """The Bash calls that write on GitHub and ended well at or after `since` (epoch),
    from the last TAIL_BYTES of the transcript."""
    begun, calls = {}, []
    with open(path, "rb") as fh:
        size = os.fstat(fh.fileno()).st_size
        if size > TAIL_BYTES:
            fh.seek(size - TAIL_BYTES)
            fh.readline()
        for line in fh:
            if not (any(word in line for word in _CALL_WORDS) or any(call_id in line for call_id in begun)):
                continue
            try:
                entry = json.loads(line)
            except ValueError:
                continue            # the last line may be half written
            if not isinstance(entry, dict) or entry.get("isSidechain"):
                continue
            ts, message = _epoch(entry.get("timestamp")), entry.get("message")
            content = message.get("content") if isinstance(message, dict) else None
            for block in content if ts is not None and isinstance(content, list) else ():
                if not isinstance(block, dict):
                    continue
                if block.get("type") == "tool_use" and block.get("name") == "Bash":
                    begun[str(block.get("id")).encode()] = (
                        ts, (block.get("input") or {}).get("command") or "", entry.get("cwd"))
                elif block.get("type") == "tool_result" and str(block.get("tool_use_id")).encode() in begun:
                    start, command, cwd = begun.pop(block["tool_use_id"].encode())
                    if ts >= since and not block.get("is_error"):
                        calls.append(Call(start, ts, command, cwd, _result_text(block)))
    return calls


def _one_write(tokens, directory):
    """The `Write`s of `gh issue edit|close|reopen …`, or [] when one word of it is not plain."""
    verb, values, numbers = tokens[2], {}, []
    rest = iter(tokens[3:])
    for word in rest:
        if word.isdigit():
            numbers.append(int(word))
            continue
        flag, eq, value = word.partition("=")
        if flag in ("-R", "--repo") or flag in _ISSUE_VERBS[verb]:
            value = value if eq else next(rest, None)
            if value is None:
                return []
            values.setdefault(flag, []).append(value)
        elif flag != "--remove-milestone":
            return []
    names = [{n.strip() for v in values.get(flag, ()) for n in v.split(",")} for flag in ("--add-label", "--remove-label")]
    repo = (values.get("-R") or values.get("--repo") or [None])[-1]
    text = (values.get("--comment") or values.get("-c") or [None])[-1] if verb != "edit" else None
    return [Write(verb, n, repo.lower() if repo else None, directory, *names, text) for n in numbers]


def issue_writes(command, cwd):
    """The `gh issue edit|close|reopen` of one Bash command, as `Write`s. `directory` is
    None where the command does not show plainly in which repository it runs."""
    from gates import selfservice
    from gates.shellcmd import split_top_level, strip_quoted
    if not _WRITE_RE.search(command) or _HEREDOC_MIDLINE_RE.search(command):
        return []
    skeleton = selfservice._capture_heredocs(command)[2]
    out, directory = [], None if _ELSEWHERE_RE.search(strip_quoted(skeleton)) else cwd
    for segment in split_top_level(skeleton):
        try:
            tokens = shlex.split(segment, comments=True)
        except ValueError:
            continue
        if tokens[:1] == ["cd"]:
            directory = directory and selfservice._apply_cd(directory, tokens)
        elif tokens[:2] == ["gh", "issue"] and tokens[2:3] and tokens[2] in _ISSUE_VERBS:
            out += _one_write(tokens, directory)
    return out


class Session:
    """The writes of this session on the tickets of one repository."""

    def __init__(self, calls, slug, slug_of):
        self.posts, self.writes = [], {}
        for call in calls:
            ids = _COMMENT_ID_RE.findall(call.output) if _POSTS_RE.search(call.command) else []
            ids += _PATCHED_RE.findall(call.command) if "PATCH" in call.command else []
            self.posts += [(int(cid), call) for cid in ids]
            for write in issue_writes(call.command, call.cwd):
                if (write.repo or (slug_of(write.directory) or "").lower()) == slug.lower():
                    self.writes.setdefault(write.number, []).append((write, call))

    def made(self, number, old, new, state, comments):
        """`old` / `new` = `(updatedAt, labels)`, `state` = open / closed now, `comments` =
        `[(id, last edit, text)]` since `old`."""
        after = _epoch(old[0])
        writes = [(w, call) for w, call in self.writes.get(number, ()) if call.end >= after]

        def during(call, at):
            return call.start - CLOCK_SKEW_S <= at <= call.end + CLOCK_SKEW_S
        for cid, edited, text in comments:
            if not (any(cid == own and during(call, edited) for own, call in self.posts)
                    or any(w.text and w.text.strip() == (text or "").strip() and during(call, edited) for w, call in writes)):
                return False
        added = {name for w, _call in writes for name in w.added}
        removed = {name for w, _call in writes for name in w.removed}
        if set(new[1]) - set(old[1]) - added or set(old[1]) - set(new[1]) - removed:
            return False
        if state != "open" and not any(w.verb == "close" for w, _call in writes):
            return False
        until = [edited + SAME_WRITE_S for _cid, edited, _text in comments]
        until += [call.end + CLOCK_SKEW_S for _w, call in writes]
        return bool(until) and _epoch(new[0]) <= max(until)


def _gh(path, root):
    """The answer of one REST read; ValueError when there is none."""
    from gates import ghread
    rc, out, err = ghread._run(["gh", "api", path], root, 30, ghread._gh_env(), None)
    if rc != 0:
        raise ValueError("%s: %s" % (path.split("?")[0], (err or "").strip()[-120:]))
    return json.loads(out)


def comments_since(slug, number, stamp, root):
    """`[(id, epoch of the last edit, text)]` of the comments made or edited after `stamp`."""
    rows = _gh("repos/%s/issues/%d/comments?since=%s&per_page=%d" % (slug, number, stamp, PAGE), root)
    if len(rows) >= PAGE:
        raise ValueError("#%d has more comments than one page" % number)
    after = _epoch(stamp)
    rows = [(c["id"], _epoch(c["updated_at"]), c.get("body")) for c in rows]
    return [row for row in rows if row[1] > after]


def own_changes(old, new, root):
    """The tickets whose change between two fingerprints (`{number: (updatedAt, labels)}`)
    is this session's own. Any failure is the empty set (logged): it wakes."""
    try:
        from gates import ghread
        changed = [n for n in sorted(set(old) | set(new)) if old.get(n) != new.get(n)]
        path, slug = transcript_path(), ghread.canonical_slug(root)
        if not (path and slug) or len(changed) > MAX_CHANGED or set(changed) - set(old):
            return set()            # a ticket that came in is work, whoever sent it
        slugs = {None: None}

        def slug_of(directory):
            if directory not in slugs:
                slugs[directory] = ghread.canonical_slug(directory)
            return slugs[directory]
        session = Session(calls_since(path, min(_epoch(old[n][0]) for n in changed)), slug, slug_of)
        own = set()
        for n in changed:
            now, state = new.get(n), "open"
            if now is None:         # it left the set: closed, or relabelled out of it
                issue = _gh("repos/%s/issues/%d" % (slug, n), root)
                now, state = (issue["updated_at"], [lb["name"] for lb in issue["labels"]]), issue["state"]
            if session.made(n, old[n], now, state, comments_since(slug, n, old[n][0], root)):
                own.add(n)
        return own
    except Exception as exc:  # noqa: BLE001 -- unsure is a wake, never a dead waiter; logged
        sys.stderr.write("stream-wait: own writes unreadable (%s: %s)\n" % (type(exc).__name__, exc))
        return set()
