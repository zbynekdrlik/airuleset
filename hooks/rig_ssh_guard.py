"""Classifier of hooks/block-rig-ssh-polling.sh (#1419, owner 30.11.2026).

Two shapes are refused for a Bash command, against the DECLARED rig boxes
(the union of every project's ``<measure root>/<account>/boxes.json``, read by
``cli_measure``; with no declaration anywhere nothing is a rig box):

  (a) ssh / scp / rsync / sftp / autossh to a rig box that POLLS it:
      inside a ``while`` / ``until`` / ``select`` loop; inside a ``for`` loop
      that sleeps, holds another loop, or reads the box over a generated word
      list (``$(…)``, ``{1..N}``, a variable, more than 10 words); under
      ``watch``, ``xargs`` or ``parallel``; a remote command that itself polls
      (the same rules, also a heredoc fed to ``ssh``); or an unrolled poll
      (the same call 3+ times with 2+ ``sleep``s);
  (b) ANY of them to a box that ANOTHER project holds an open measurement
      window on (``cli_measure.open_windows``, local files only);
  (c) #1490: a tuning WRITE (``tuning_cmd.tuning_in``: CPU / IRQ placement,
      priority, NIC rings and queues, kernel knobs) in a remote command or a
      heredoc fed to ssh, on a box with a declared tuning history, unless the
      command cites the history rows it builds on in a shell comment
      ``# tuning-history: <rows>`` (a date, ticket or number; logged). Reads
      (``taskset -p PID``, ``ethtool -g``) pass, and so does the same write to
      another host. The ``rig-ssh-ok`` bypass never clears (c).

A one-off read, a deploy chain (restart, sleep, status, logs), a ``for`` that
PUSHES files to the box, and one login running a finite loop on the box pass,
unless (b). The camera-box 1.11. / 30.11.2026 measurements were ruined by
exactly (a) (10 watchdogs reading a 78 MB log over ssh, 565 logins in 23 min).

Parsing is the shared shell layer: ``vault_guard_shell.split_segments`` and
``guard_shell_cmd`` (prefix strip, ``bash -c`` recursion, heredoc split); the
hosts of an ssh-family argv come from ``measure_ssh_argv`` (shared with
``measure preflight``). Accepted residuals: a shell function or alias wrapping
ssh, an ssh_config alias nobody declared, a script file or ``python -c`` that
runs ssh, a nested ``ssh hop 'ssh box …'``.

Bypass of (a) and (b) (logged with its reason): ``# airuleset:rig-ssh-ok <reason>``
as a shell comment (``shell_comments``: never inside quotes or a heredoc body). ``main()`` exits 2 with the
message on STDOUT (the bash wrapper routes it to stderr), 0 otherwise; ANY
internal error FAILS OPEN (exit 0) and is logged, so a bug never blocks every
Bash call.
"""
import json
import os
import re
import sys
import time
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
IMPORT_ERROR = None
try:   # a broken sibling must fail OPEN and be logged, never crash the hook unlogged
    from guard_shell_cmd import (
        SHELLS, shell_script, split_heredocs, strip_prefix, tokens)
    from vault_guard_shell import SUBST_PLACEHOLDER, split_segments
    from tuning_cmd import split_redirections, tuning_in
except Exception as exc:  # noqa: BLE001
    IMPORT_ERROR = exc

LOOP_HEADS = {"while", "until", "for", "select"}
LEAD_WORDS = {"{", "!", "then", "do", "else", "elif", "if", "time"}
FANOUT = {"xargs", "parallel"}
WATCH_VALUE_FLAGS = {"-n", "--interval"}
FOR_MAX_WORDS = 10
BRACE_RANGE = re.compile(r"\{[^{}]*\.\.[^{}]*\}")
BYPASS_RE = re.compile(r"[ \t]*airuleset:rig-ssh-ok(?:[ \t]+(\S.{2,}))?")
CITE_RE = re.compile(r"[ \t]*tuning-history:[ \t]*(.*)")
ROW_RE = re.compile(r"\d+\.\d+|#\d+|\b\d{3,}\b")       # a date, ticket or number
LOG_NAME = "airuleset-rig-ssh-%d.log"


class Scan:
    """What one command does to rig boxes."""

    def __init__(self):
        self.targets = []        # every rig box any ssh/scp/rsync names
        self.polled = []         # rig boxes hit by a polling shape
        self.remote = []         # (rig boxes, the text a call runs on them)


class _Frame:
    """One open loop: its kind, word list, sleeps and the rig calls in it."""

    def __init__(self, kind, generated):
        self.kind, self.generated = kind, generated
        self.sleeps, self.nested, self.hits, self.pulls = 0, False, [], 0

    def polls(self):
        if self.kind != "for":
            return True
        return self.sleeps > 0 or self.nested or (self.generated and self.pulls > 0)


def _head(raw):
    """The first word of a segment after leading keywords (``{``, ``then``…)."""
    i = 0
    while i < len(raw) and raw[i] in LEAD_WORDS:
        i += 1
    return raw[i] if i < len(raw) else ""


def _for_generated(raw):
    """A ``for`` whose word list is not a short literal list."""
    i = raw.index("for") if "for" in raw else 0
    words = raw[i + 2:]
    if not words or words[0] != "in":
        return True                      # `for x; do` (argv) or `for ((…))`
    words = words[1:]
    return (len(words) > FOR_MAX_WORDS or any(
        w == SUBST_PLACEHOLDER or "$" in w or BRACE_RANGE.search(w) for w in words))


def _watch_command(args):
    i = 0
    while i < len(args) and args[i].startswith("-"):
        i += 2 if args[i] in WATCH_VALUE_FLAGS else 1
    rest = args[i:]
    return rest[0] if len(rest) == 1 else " ".join(rest)


def _remote_polls(text, depth):
    """True when a remote command polls ON the box (a loop by the same rules,
    or ``watch``): ``scan`` with every word a hit of a pseudo box."""
    probe = scan(text, None, None, depth=depth + 1, remote=True)
    return bool(probe.polled)


def _hits(tk, boxes, measure, depth, remote):
    """``(names, pull, key, polls_remotely)`` of one stripped command."""
    if remote:                       # inside a remote command every command counts
        base = os.path.basename(tk[0])
        return (["*"], True, (base,), False) if base not in ("sleep", "true", ":") \
            else ([], False, None, False)
    hosts, rtext, push = measure.ssh_argv.call_hosts(tk)
    names = [n for n in (measure.box_for_host(h, boxes) for h in hosts if h) if n]
    if not names:
        return [], False, None, False
    key = (os.path.basename(tk[0]), tuple(sorted(set(names))), rtext)
    return names, not push, key, bool(rtext) and _remote_polls(rtext, depth)


def scan(script, boxes, measure, out=None, looped=False, depth=0, remote=False):
    """Fill a ``Scan`` for ``script``; ``looped`` = the caller is a loop;
    ``remote`` = the script runs ON the box (every command is a hit)."""
    out = out or Scan()
    if depth > 4:
        return out
    text, docs = split_heredocs(script)
    for opener, body in docs:
        head = split_segments(opener)[-1][0] if opener.strip() else ""
        tk = strip_prefix(tokens(head))
        if not tk:
            continue
        base = os.path.basename(tk[0])
        if base in SHELLS and shell_script(tk) is None:
            scan(body, boxes, measure, out, looped, depth + 1, remote)
        elif not remote and base in measure.ssh_argv.SSH_LIKE:
            names = _hits(tk, boxes, measure, depth, remote)[0]
            if names:
                out.remote.append((names, body))
            if names and _remote_polls(body, depth):
                out.polled += names
    frames, sleeps, calls = [], 0, []
    for seg, _term in split_segments(text):
        raw = tokens(seg)
        if not raw:
            continue
        head = _head(raw)
        if head in LOOP_HEADS:
            frames.append(_Frame(head, head == "for" and _for_generated(raw)))
        elif raw[0] == "done" and frames:
            frame = frames.pop()
            if frame.polls():          # a looped caller already polled each hit
                out.polled += frame.hits
            elif frames:
                frames[-1].hits += frame.hits
                frames[-1].pulls += frame.pulls
                frames[-1].nested = frames[-1].nested or bool(frame.hits)
            continue
        tk = strip_prefix(raw)
        if not tk:
            continue
        base = os.path.basename(tk[0])
        if base == "sleep":
            if frames:
                frames[-1].sleeps += 1
            else:
                sleeps += 1
            continue
        if base == "watch":
            scan(_watch_command(tk[1:]), boxes, measure, out, True, depth + 1, remote)
            continue
        if base in FANOUT and not remote:
            k = next((j for j, t in enumerate(tk) if os.path.basename(t)
                      in measure.ssh_argv.SSH_TOOLS), None)
            if k is not None:
                scan(" ".join(tk[k:]), boxes, measure, out, True, depth + 1, remote)
            continue
        inner = shell_script(tk)
        if inner is not None:
            sub = scan(inner, boxes, measure, Scan(), looped, depth + 1, remote)
            out.polled += sub.polled
            out.targets += sub.targets
            out.remote += sub.remote
            if frames:
                frames[-1].hits += sub.targets
                frames[-1].pulls += len(sub.targets)
            continue
        names, pull, key, polls_remotely = _hits(tk, boxes, measure, depth, remote)
        if not names:
            continue
        out.targets += names
        if not remote:      # a local redirection is no part of the remote command
            local = [tk[0]] + split_redirections(tk[1:], joined=False)[0]
            out.remote.append((names, measure.ssh_argv.call_hosts(local)[1]))
        if looped or polls_remotely:
            out.polled += names
        if frames:
            frames[-1].hits += names
            frames[-1].pulls += int(pull)
        else:
            calls.append((key, names))
    for frame in frames:                       # an unclosed loop is a loop
        out.polled += frame.hits
    if sleeps >= 2:                            # an unrolled poll: the same call 3+ times
        for key in {k for k, _n in calls}:
            same = [n for k, n in calls if k == key]
            if len(same) >= 3:
                out.polled += [x for n in same for x in n]
    return out


def _log_dir():
    d = os.environ.get("AIRULESET_RIG_SSH_LOG_DIR", "").rstrip("/")
    return d if d and os.path.isdir(d) and os.access(d, os.W_OK) else "/tmp"


def log(kind, detail):
    path = os.path.join(_log_dir(), LOG_NAME % os.geteuid())
    line = "%s\t%s\t%s\n" % (time.strftime("%Y-%m-%dT%H:%M:%S%z"), kind,
                             " ".join(str(detail).split())[:400])
    try:
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(line)
    except OSError as exc:
        sys.stderr.write("rig-ssh guard: cannot log to %s: %s\n" % (path, exc))


MESSAGE = """\
BLOCKED (#1419): {what}

Measurements against rig / broadcast boxes are gated by airuleset, because our
own polling ruined them (camera-box 1.11. + 30.11.2026: ~10 watchdogs reading
a 78 MB log over ssh; 565 logins in 23 min). Do it this way:
  python3 ~/devel/airuleset/airuleset.py measure preflight <box>    # what touches the box now
  python3 ~/devel/airuleset/airuleset.py measure window open <box> --until HH:MM \\
      --decision "<which decision the result changes>" --max-attempts N \\
      --stop-rules-checked "<…>" (--tool-memory <cap> | --no-box-tool)
  python3 ~/devel/airuleset/airuleset.py measure burned list <box>  # methods that already failed
Prefer a passive read on THIS host (ss, the product's own counters/logs) over a
login loop on the box. A one-off read or a deploy chain is not blocked.

Declared exception (logged): append  # airuleset:rig-ssh-ok <reason>
"""


TUNING_MESSAGE = """\
BLOCKED (#1490): a tuning change on shared box {box}, which keeps a tuning
history ({refs}).

CPU / IRQ placement, priority, buffers and kernel knobs on shared rig boxes went
back and forth for weeks because each session started from zero (owner
16.12.2026). Before you change it, read the history:
  python3 ~/devel/airuleset/airuleset.py measure history {box}
then cite the rows this change builds on, as a shell comment on the command:
  <command>  # tuning-history: <date / ticket of the rows> - <why it is no repeat>
A change that reverses or re-shuffles an earlier row needs the owner's go first.
It is accepted only on a read under production load, recorded as a new row in
that history (rules/shared-box-tuning.md).
"""


def shell_comments(text):
    """The shell comments of ``text`` (outside quotes, a ``#`` that starts a
    word), each without its ``#``."""
    out, i, n, quote = [], 0, len(text), None
    while i < n:
        c = text[i]
        if quote == "'":
            quote = None if c == "'" else quote
        elif c == "\\":
            i += 1                                   # an escaped char, also in "…"
        elif quote == '"':
            quote = None if c == '"' else quote
        elif c in "'\"":
            quote = c
        elif c == "#" and (i == 0 or text[i - 1] in " \t\n;&|()"):
            j = text.find("\n", i)
            j = n if j < 0 else j
            out.append(text[i + 1:j])
            i = j
            continue
        i += 1
    return out


def _marker(comments, rx):
    for comment in comments:
        m = rx.match(comment)
        if m:
            return (m.group(1) or "").strip()
    return None


def _tuning(result, boxes, comments):
    """#1490: ``(block message | '', citation | '')`` for a tuning write run on
    a declared box with a tuning history."""
    held = sorted({b for names, text in result.remote for b in names
                   if boxes.get(b, {}).get("histories") and tuning_in(text)})
    if not held:
        return "", ""
    cited = _marker(comments, CITE_RE) or ""
    if ROW_RE.search(cited):
        return "", cited
    refs = "; ".join("%s: %s" % (b, ", ".join(boxes[b]["histories"])) for b in held)
    return TUNING_MESSAGE.format(box=held[0], refs=refs), ""


def _declared(box, boxes):
    row = boxes.get(box, {})
    return "%s (declared by %s, owner %s)" % (
        box, ", ".join(row.get("declared_by", [])) or "?", ", ".join(row.get("owners", [])) or "?")


def verdict(cmd, measure):
    """``(block message | '', [(log kind, detail)])`` for one Bash command."""
    boxes = measure.load_boxes()
    if not boxes:
        return "", []
    result = scan(cmd, boxes, measure)
    if not result.targets and not result.polled:
        return "", []
    me = measure.caller_account()
    what = ""
    if result.polled:
        what = "ssh/scp/rsync polling of rig box %s: a loop, watch/xargs, a remote loop, " \
               "or the same call repeated with sleeps." % "; ".join(
                   _declared(b, boxes) for b in sorted(set(result.polled)))
    else:
        for box in sorted(set(result.targets)):
            held = [w for w in measure.open_windows(box) if w["account"] != me]
            if held:
                what = "%s. Box %s. Do not touch it until the window closes " \
                       "(measure check %s)." % (measure.describe(held[0]),
                                                _declared(box, boxes), box)
                break
    comments = shell_comments(split_heredocs(cmd)[0])
    notes = []
    if what:
        reason = _marker(comments, BYPASS_RE)
        if not reason:
            return MESSAGE.format(what=what), []
        notes.append(("bypass", reason))
    message, cited = _tuning(result, boxes, comments)
    if message:
        return message, []
    return "", notes + ([("tuning", "tuning-history: " + cited)] if cited else [])


def main(argv):
    """``argv`` = [script, repo_dir]; the PreToolUse payload is on stdin."""
    try:
        if IMPORT_ERROR is not None:
            raise IMPORT_ERROR
        sys.path.insert(0, argv[1])
        import cli_measure
        cmd = (json.load(sys.stdin).get("tool_input") or {}).get("command") or ""
        message, notes = verdict(cmd, cli_measure) if cmd else ("", [])
    except Exception as exc:   # noqa: BLE001 — a classifier malfunction fails OPEN, logged
        log("error", "%s: %s | %s" % (type(exc).__name__, exc,
                                     traceback.format_exc().splitlines()[-3:]))
        return 0
    for kind, detail in notes:
        log(kind, "%s | %s" % (detail, cmd))
    if not message:
        return 0
    log("block", cmd)
    sys.stdout.write(message)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
