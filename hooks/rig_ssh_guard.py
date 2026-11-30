"""Classifier of hooks/block-rig-ssh-polling.sh (#1419, owner 30.11.2026).

Two shapes are refused for a Bash command, against the DECLARED rig boxes
(the union of every project's ``<measure root>/<account>/boxes.json``, read by
``cli_measure``; with no declaration anywhere nothing is a rig box):

  (a) ssh / scp / rsync / sftp / autossh to a rig box that POLLS it:
      inside a ``while`` / ``until`` / ``select`` loop; inside a ``for`` loop
      whose body sleeps or whose word list is generated (``$(…)``, ``{1..N}``,
      a variable, more than 10 words); under ``watch``; a remote command that
      itself loops (a loop head or ``watch`` on the box, also a heredoc fed to
      ``ssh``); or an unrolled poll (3+ calls to rig boxes with 2+ ``sleep``s);
  (b) ANY of them to a box that ANOTHER project holds an open measurement
      window on (``cli_measure.open_windows``, local files only).

A one-off read and a deploy chain (``scp … && ssh 'restart; sleep 5; status'
&& sleep 3 && ssh … is-active``, a ``for`` over two config files) pass, unless
(b). The camera-box 1.11. / 30.11.2026 measurements were ruined by exactly (a)
(10 watchdogs reading a 78 MB log over ssh, 565 logins in 23 min).

Parsing is the shared shell layer: ``vault_guard_shell.split_segments`` and
``guard_shell_cmd`` (prefix strip, ``bash -c`` recursion, heredoc split). A
heredoc body is documentation unless the opener feeds it to a shell or ssh.

Bypass (logged with its reason): ``# airuleset:rig-ssh-ok <reason>`` in the
command, outside a heredoc body. ``main()`` exits 2 with the message on
STDOUT (the bash wrapper routes it to stderr), 0 otherwise; ANY internal error
FAILS OPEN (exit 0) and is logged, so a bug never blocks every Bash call.
"""
import ipaddress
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
except Exception as exc:  # noqa: BLE001
    IMPORT_ERROR = exc

LOOP_HEADS = {"while", "until", "for", "select"}
LEAD_WORDS = {"{", "!", "then", "do", "else", "elif", "if", "time"}
SSH_LIKE = {"ssh", "autossh"}
SSH_VALUE_FLAGS = set("bcDEeFIiJLlmOopQRSWwBM")
SCP_VALUE_FLAGS = set("cDFiJloPSX")
SFTP_VALUE_FLAGS = set("BbcDFiJloPRSs")
RSYNC_VALUE_OPTS = {"-e", "--rsh", "--exclude", "--include", "--filter", "-f",
                    "--files-from", "--password-file", "--log-file", "--port", "-T",
                    "--temp-dir", "--partial-dir", "--chmod", "--chown", "-M",
                    "--remote-option", "--backup-dir", "--suffix", "--compare-dest",
                    "--copy-dest", "--link-dest", "--exclude-from", "--include-from"}
SSHPASS_VALUE_FLAGS = {"-p", "-f", "-d", "-P"}
WATCH_VALUE_FLAGS = {"-n", "--interval"}
FOR_MAX_WORDS = 10
BRACE_RANGE = re.compile(r"\{[^{}]*\.\.[^{}]*\}")
BYPASS_RE = re.compile(r"#[ \t]*airuleset:rig-ssh-ok(?:[ \t]+(\S[^\n]{2,}))?")
LOG_NAME = "airuleset-rig-ssh-%d.log"


class Scan:
    """What one command does to rig boxes."""

    def __init__(self):
        self.targets = []        # every rig box any ssh/scp/rsync names
        self.polled = []         # rig boxes hit by a polling shape


def _flag_args(args, value_flags):
    """Index of the first positional of an ssh/scp-style argv whose
    single-letter flags in ``value_flags`` take a value."""
    i = 0
    while i < len(args):
        t = args[i]
        if t == "--":
            return i + 1
        if not t.startswith("-") or t == "-":
            return i
        letters = t[1:]
        for k, ch in enumerate(letters):
            if ch in value_flags:
                if k == len(letters) - 1:
                    i += 1                     # the value is the next token
                break
        i += 1
    return i


def _is_ip(text):
    try:
        ipaddress.ip_address(text)
    except ValueError:
        return False
    return True


def _host_of(spec):
    """``user@host`` / ``ssh://user@host:port`` / ``[v6]`` / bare v6 -> host."""
    spec = re.sub(r"^[a-z]+://", "", spec).rsplit("@", 1)[-1]
    if spec.startswith("["):
        return spec[1:spec.find("]")] if "]" in spec else spec
    if _is_ip(spec):
        return spec
    return spec.split("/", 1)[0].split(":", 1)[0]


def _remote_spec_host(tok):
    """The host of an scp/rsync/sftp operand naming a remote (``host:path``,
    ``user@host::mod``, ``rsync://host/``, ``[v6]:path``), else None."""
    if re.match(r"^(rsync|scp|sftp)://", tok):
        return _host_of(tok)
    if tok.startswith(("/", "./", "../", "~")):
        return None
    if "[" in tok and "]:" in tok:
        return tok[tok.index("[") + 1:tok.index("]")]
    if ":" not in tok:
        return None
    return tok.split(":", 1)[0].rsplit("@", 1)[-1]


def _ssh_parts(args):
    """``(host, remote command text)`` of an ssh argv (after ``ssh``)."""
    i = _flag_args(args, SSH_VALUE_FLAGS)
    if i >= len(args):
        return None, ""
    return _host_of(args[i]), " ".join(args[i + 1:])


def _rsync_hosts(args):
    hosts, i = [], 0
    while i < len(args):
        t = args[i]
        if t in RSYNC_VALUE_OPTS:
            i += 2
            continue
        if not t.startswith("-"):
            h = _remote_spec_host(t)
            if h:
                hosts.append(h)
        i += 1
    return hosts


def _sftp_hosts(args):
    i = _flag_args(args, SFTP_VALUE_FLAGS)
    if i >= len(args):
        return []
    return [_remote_spec_host(args[i]) or _host_of(args[i])]


def _strip_sshpass(tk):
    i = 1
    while i < len(tk) and tk[i].startswith("-"):
        i += 2 if tk[i] in SSHPASS_VALUE_FLAGS else 1
    return tk[i:]


def _watch_command(args):
    i = 0
    while i < len(args) and args[i].startswith("-"):
        i += 2 if args[i] in WATCH_VALUE_FLAGS else 1
    rest = args[i:]
    return rest[0] if len(rest) == 1 else " ".join(rest)


def _head(raw):
    """The first word of a segment after leading keywords (``{``, ``then``…)."""
    i = 0
    while i < len(raw) and raw[i] in LEAD_WORDS:
        i += 1
    return raw[i] if i < len(raw) else ""


def _loops(text):
    """True when ``text`` (a remote command) itself polls: a loop head or a
    ``watch`` anywhere in it. A lone ``sleep`` (restart; sleep; status) is no
    poll: it runs once in one login."""
    for seg, _term in split_segments(text):
        raw = tokens(seg)
        if _head(raw) in LOOP_HEADS:
            return True
        tk = strip_prefix(raw)
        if tk and os.path.basename(tk[0]) == "watch":
            return True
    return False


def _for_generated(raw):
    """A ``for`` whose word list is not a short literal list."""
    i = raw.index("for") if "for" in raw else 0
    words = raw[i + 2:]
    if not words or words[0] != "in":
        return True                      # `for x; do` (argv) or `for ((…))`
    words = words[1:]
    return (len(words) > FOR_MAX_WORDS or any(
        w == SUBST_PLACEHOLDER or "$" in w or BRACE_RANGE.search(w) for w in words))


def _call_boxes(tk, boxes, box_for_host):
    """``(box names hit, remote command text)`` of one stripped command."""
    base = os.path.basename(tk[0])
    if base in SSH_LIKE:
        host, remote = _ssh_parts(tk[1:])
        names, text = [box_for_host(host, boxes) if host else None], remote
    elif base == "scp":
        i = _flag_args(tk[1:], SCP_VALUE_FLAGS)
        names = [box_for_host(h, boxes) for h in
                 filter(None, map(_remote_spec_host, tk[1 + i:]))]
        text = ""
    elif base == "rsync":
        names, text = [box_for_host(h, boxes) for h in _rsync_hosts(tk[1:])], ""
    elif base == "sftp":
        names, text = [box_for_host(h, boxes) for h in _sftp_hosts(tk[1:]) if h], ""
    else:
        return [], ""
    return [n for n in names if n], text


class _Frame:
    def __init__(self, kind, generated):
        self.kind, self.generated, self.sleeps, self.hits = kind, generated, 0, []

    def polls(self):
        return self.kind != "for" or self.generated or self.sleeps > 0


def scan(script, boxes, box_for_host, out=None, looped=False, depth=0):
    """Fill a ``Scan`` for ``script``; ``looped`` = the caller is a loop."""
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
            scan(body, boxes, box_for_host, out, looped, depth + 1)
        elif base in SSH_LIKE:
            names, _ = _call_boxes(tk, boxes, box_for_host)
            if names and _loops(body):
                out.polled += names
    frames, sleeps, top_hits = [], 0, []
    for seg, _term in split_segments(text):
        raw = tokens(seg)
        if not raw:
            continue
        head = _head(raw)
        if head in LOOP_HEADS:
            frames.append(_Frame(head, head == "for" and _for_generated(raw)))
        elif raw[0] == "done" and frames:
            frame = frames.pop()
            if looped or frame.polls():
                out.polled += frame.hits
            elif frames:
                frames[-1].hits += frame.hits
            continue
        tk = strip_prefix(raw)
        if not tk:
            continue
        if os.path.basename(tk[0]) == "sshpass":
            tk = _strip_sshpass(tk)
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
            scan(_watch_command(tk[1:]), boxes, box_for_host, out, True, depth + 1)
            continue
        inner = shell_script(tk)
        if inner is not None:
            sub = scan(inner, boxes, box_for_host, Scan(), looped, depth + 1)
            out.polled += sub.polled
            out.targets += sub.targets
            (frames[-1].hits if frames else top_hits).extend(sub.targets)
            continue
        names, remote = _call_boxes(tk, boxes, box_for_host)
        if not names:
            continue
        out.targets += names
        if looped or (remote and _loops(remote)):
            out.polled += names
        (frames[-1].hits if frames else top_hits).extend(names)
    for frame in frames:                       # an unclosed loop is a loop
        out.polled += frame.hits
    if len(top_hits) >= 3 and sleeps >= 2:     # an unrolled poll
        out.polled += top_hits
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


def _declared(box, boxes):
    row = boxes.get(box, {})
    return "%s (declared by %s, owner %s)" % (
        box, ", ".join(row.get("declared_by", [])) or "?", ", ".join(row.get("owners", [])) or "?")


def verdict(cmd, measure):
    """``(block message | '', bypass reason | '')`` for one Bash command."""
    boxes = measure.load_boxes()
    if not boxes:
        return "", ""
    result = scan(cmd, boxes, measure.box_for_host)
    if not result.targets and not result.polled:
        return "", ""
    me = measure.caller_account()
    what = ""
    if result.polled:
        what = "ssh/scp/rsync polling of rig box %s: a loop, watch, a remote loop, " \
               "or repeated calls with sleep." % "; ".join(
                   _declared(b, boxes) for b in sorted(set(result.polled)))
    else:
        for box in sorted(set(result.targets)):
            held = [w for w in measure.open_windows(box) if w["account"] != me]
            if held:
                w = held[0]
                what = "%s holds a measurement window on %s until %s — decision: %s. " \
                       "Do not touch the box until it closes (measure check %s)." % (
                           w["account"], _declared(box, boxes), time.strftime(
                               "%H:%M", time.localtime(w["until"])),
                           w.get("decision", "?"), box)
                break
    if not what:
        return "", ""
    m = BYPASS_RE.search(split_heredocs(cmd)[0])
    if m and m.group(1):
        return "", m.group(1).strip()
    return MESSAGE.format(what=what), ""


def main(argv):
    """``argv`` = [script, repo_dir]; the PreToolUse payload is on stdin."""
    try:
        if IMPORT_ERROR is not None:
            raise IMPORT_ERROR
        sys.path.insert(0, argv[1])
        import cli_measure
        cmd = (json.load(sys.stdin).get("tool_input") or {}).get("command") or ""
        message, bypass = verdict(cmd, cli_measure) if cmd else ("", "")
    except Exception as exc:   # noqa: BLE001 — a classifier malfunction fails OPEN, logged
        log("error", "%s: %s | %s" % (type(exc).__name__, exc,
                                     traceback.format_exc().splitlines()[-3:]))
        return 0
    if bypass:
        log("bypass", "%s | %s" % (bypass, cmd))
        return 0
    if not message:
        return 0
    log("block", cmd)
    sys.stdout.write(message)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
