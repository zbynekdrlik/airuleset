"""cli_own_writes -- which of the changed tickets did this session change itself (#1522).

`stream-wait` ends when a ticket of the box changes. All accounts of the house
write on GitHub under one login, so the ticket does not say whether the session
that waits made the change itself: of 318 wakes on dev1 in three days (25.12. to
28.12.2026) 236 named only tickets the woken session had just written on.

The session's transcript does say it. Every Bash call stands there with its start,
its end and its output. A change is the session's own when all of this holds:

- every comment made or edited since the last look was written while a call of this
  session ran that posted it (its id is in the output, and the call posted as
  many as are taken for its own), patched it, or closed the ticket with that text;
- the ticket stands now as the last look and this session's `gh issue edit`, `close`
  and `reopen` for it since then, played one after the other, leave it: the same
  labels, open or closed;
- every edit of its description since the last look is such an `edit`;
- nothing happened on the ticket after the last of these writes.

Anything else wakes: a comment only read, a write of a subagent or of a script that
prints no id, a refused command, a call that also waited for something, a repository
that is not plain from the command, a transcript that cannot be read. A missed answer
costs hours, one wake too many costs a turn.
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
LONG_CALL_S = 90                    # what a longer call did, and when, is not plain
PAGE = 100
MAX_CHANGED = 20                    # a read for each: more than this is no idle box
_CALL_WORDS = (b"gh issue", b"design-record", b"gh api", b"issues/comments/")
_COMMENT_ID_RE = re.compile(r"#issuecomment-(\d+)")
_PATCHED_RE = re.compile(r"issues/comments/(\d+)")
_API = r"(?=(?:[^;&|\n()]|\\\n){0,800}?%s)"     # within one command, over a line that goes on
_POSTS_RE = re.compile(r"\bgh\s+issue\s+comment\b|\bdesign-record\b|\bgh\s+api\b" + _API % r"\bissues/[^/\s]+/comments\b"
                       + _API % r"\s(?:(?:-[fF]|--(?:raw-)?field)[ =]*['\"]?body=|--input\b)")
_WRITE_RE = re.compile(r"\bgh\s+issue\s+(?:edit|close|reopen)\b")
_ELSEWHERE_RE = re.compile(r"^\s*\(|`|\bGH_REPO\b|\b(?:pushd|popd)\b")   # what follows may run in another place
_REDIRECT_RE = re.compile(r"\s(?:\d?>&\d|(?:\d|&)?>>?\s*[^\s;&|<>()'\"]+)")
_ESCAPED_RE = re.compile(r"\\([\\\"])")
_QUOTE, _SLASH = "\ue000", "\ue001"       # an escaped one, which ends no quoted text
_HEREDOC_RE = re.compile(r"(?<!<)<<(?!<)")
_ISSUE_VERBS = {"edit": ("--add-label", "--remove-label", "--add-assignee", "--remove-assignee",
                         "--add-project", "--remove-project", "--milestone", "-m", "--title", "-t",
                         "--body", "-b", "--body-file", "-F"),
                "close": ("--comment", "-c", "--reason", "-r"),
                "reopen": ("--comment", "-c")}

Call = namedtuple("Call", "start end command cwd output")
Write = namedtuple("Write", "verb number repo directory added removed text body")
Now = namedtuple("Now", "stamp labels closed edits")        # a ticket as GitHub shows it at this moment
_NOW_GQL = ("issue(number:%d){state updatedAt labels(first:100){nodes{name}} "
            "userContentEdits(first:100){nodes{editedAt}}}")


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
        for line in fh:
            if not (any(word in line for word in _CALL_WORDS) or any(call_id in line for call_id in begun)):
                continue
            try:
                entry = json.loads(line)
            except ValueError:
                continue            # the first and the last line may be half a line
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
                    if since <= ts <= start + LONG_CALL_S and not block.get("is_error"):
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
    body = any(flag in values for flag in ("--body", "-b", "--body-file", "-F"))
    return [Write(verb, n, repo.lower() if repo else None, directory, *names, text, body) for n in numbers]


def _without_comments(text):
    """`text` without its shell comments: an apostrophe in one would open a quoted text."""
    out, quote = [], None
    for line in text.split("\n"):
        for i, c in enumerate(line):
            if quote:
                quote = None if c == quote else quote
            elif c in "'\"":
                quote = c
            elif c == "#" and (i == 0 or line[i - 1] in " \t;&|("):
                line = line[:i]
                break
        out.append(line)
    return "\n".join(out)


def issue_writes(command, cwd):
    """The `gh issue edit|close|reopen` of one Bash command, as `Write`s. `directory` is
    None where the command does not show plainly in which repository it runs."""
    from gates import selfservice
    from gates.shellcmd import split_top_level, strip_quoted
    if not _WRITE_RE.search(command):
        return []
    skeleton = _ESCAPED_RE.sub(lambda m: _QUOTE if m[1] == '"' else _SLASH, selfservice._capture_heredocs(command)[2])
    skeleton = _without_comments(skeleton)
    if any(_HEREDOC_RE.search(ln) and not selfservice._HEREDOC_RE.search(ln.rstrip()) for ln in skeleton.split("\n")):
        return []                   # a heredoc whose body is still in the text
    skeleton = _REDIRECT_RE.sub(" ", skeleton)
    out, directory = [], cwd
    for segment in split_top_level(skeleton):
        bare = strip_quoted(segment)
        if _ELSEWHERE_RE.search(bare) or bare.count("(") != bare.count(")"):
            directory = None
        try:
            tokens = [w.replace(_QUOTE, '"').replace(_SLASH, "\\") for w in shlex.split(segment)]
        except ValueError:
            continue
        if tokens[:1] == ["cd"]:
            directory = directory and selfservice._apply_cd(directory, [os.path.expanduser(w) for w in tokens])
        elif "cd" in tokens:        # `{ cd x`, `then cd x`
            directory = None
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

    def made(self, number, old, now, comments):
        """Is the way from `old` (`(updatedAt, labels)`) to `now` this session's own?
        `comments` = `[(id, last edit, text)]` since `old`."""
        after = _epoch(old[0])
        writes = [(w, call) for w, call in self.writes.get(number, ()) if call.end >= after]

        def during(call, at):
            return call.start - CLOCK_SKEW_S <= at <= call.end + CLOCK_SKEW_S
        room = {}                   # how many of the comments a call can have written: it may have read others
        for cid, edited, text in comments:
            if any(w.text and w.text.strip() == (text or "").strip() and during(call, edited) for w, call in writes):
                continue
            call = next((call for own, call in self.posts if cid == own and during(call, edited)), None)
            if call is None:
                return False
            room[call] = room.get(call, len(_POSTS_RE.findall(call.command)) + call.command.count("PATCH")) - 1
            if room[call] < 0:
                return False
        labels, closed = set(old[1]), False
        for w, _call in writes:
            labels = (labels | w.added) - w.removed
            closed = w.verb == "close" if w.verb != "edit" else closed
        if labels != set(now.labels) or closed != now.closed:
            return False
        if not all(any(w.body and during(call, at) for w, call in writes) for at in now.edits if at > after):
            return False
        until = [edited + SAME_WRITE_S for _cid, edited, _text in comments]
        until += [call.end + CLOCK_SKEW_S for _w, call in writes]
        return bool(until) and now.stamp <= max(until)


def _gh(args, root):
    """The answer of one `gh api` read; ValueError when there is none."""
    from gates import ghread
    rc, out, err = ghread._run(["gh", "api"] + args, root, 30, ghread._gh_env(), None)
    if rc != 0:
        raise ValueError("%s: %s" % (args[0].split("?")[0], (err or "").strip()[-120:]))
    return json.loads(out)


def tickets_now(slug, numbers, root):
    """`{number: Now}`, one read for all of them. The search the waiter polls lags behind."""
    import cli_gh_rate_cost
    query = 'query={rateLimit{cost remaining} repository(owner:"%s",name:"%s"){%s}}' % (
        *slug.split("/", 1), " ".join("i%d: %s" % (n, _NOW_GQL % n) for n in numbers))
    answer = _gh(["graphql", "-f", query], root)
    cli_gh_rate_cost.record_query_cost("stream-wait-own", answer)
    found = answer["data"]["repository"]
    return {n: Now(_epoch(i["updatedAt"]), [lb["name"] for lb in i["labels"]["nodes"]], i["state"] != "OPEN",
                   [_epoch(e["editedAt"]) for e in (i["userContentEdits"] or {}).get("nodes") or []])
            for n in numbers for i in [found["i%d" % n]]}


def comments_since(slug, number, stamp, root):
    """`[(id, epoch of the last edit, text)]` of the comments made or edited after `stamp`."""
    rows = _gh(["repos/%s/issues/%d/comments?since=%s&per_page=%d" % (slug, number, stamp, PAGE)], root)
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
        now, own = tickets_now(slug, changed, root), set()
        for n in changed:
            seen = new.get(n)       # None = it left the set, so it must look different now
            if now[n].stamp < _epoch(seen[0]) if seen else not now[n].closed and set(now[n].labels) == set(old[n][1]):
                continue            # GitHub answered with an older state than the change
            if session.made(n, old[n], now[n], comments_since(slug, n, old[n][0], root)):
                own.add(n)
        return own
    except Exception as exc:  # noqa: BLE001 -- unsure is a wake, never a dead waiter; logged
        sys.stderr.write("stream-wait: own writes unreadable (%s: %s)\n" % (type(exc).__name__, exc))
        return set()
