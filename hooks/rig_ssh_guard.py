"""Classifier of hooks/block-rig-ssh-polling.sh (#1419, owner 30.11.2026).

Two shapes are refused for a Bash command, against the DECLARED rig boxes
(the union of every project's ``<measure root>/<account>/boxes.json``, read by
``cli_measure``; with no declaration anywhere nothing is a rig box):

  (a) ssh / scp / rsync to a rig box that POLLS it: inside a ``while`` /
      ``until`` / ``for`` / ``select`` loop, under ``watch``, a remote command
      that itself loops (``ssh box 'while …'``, ``watch``, ``sleep``), or two
      or more calls to rig boxes with a ``sleep`` between (an unrolled poll);
  (b) ANY ssh / scp / rsync to a box that ANOTHER project holds an open
      measurement window on (``cli_measure.open_windows``, local files only).

The camera-box 1.11. / 30.11.2026 measurements were ruined by exactly (a)
(10 watchdogs reading a 78 MB log over ssh, 565 logins in 23 min). A one-off
read (one command, no loop) passes, unless (b).

Parsing reuses the shared shell layer (``vault_guard_shell.split_segments``)
and the prefix strip / ``bash -c`` recursion / heredoc split of
``project_account_install_guard``: one parser shape for every Bash guard. A
heredoc body is documentation unless the opener feeds it to a shell.

Bypass (logged with its reason): ``# airuleset:rig-ssh-ok <reason>`` in the
command, outside a heredoc body. ``main()`` exits 2 with the message on
STDOUT (the bash wrapper routes it to stderr), 0 otherwise; ANY internal error
FAILS OPEN (exit 0) and is logged, so a bug never blocks every Bash call.
"""
import json
import os
import re
import sys
import time
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from project_account_install_guard import (  # noqa: E402
    _shell_script, _strip_prefix, _tokens, split_heredocs)
from vault_guard_shell import split_segments  # noqa: E402

LOOP_HEADS = {"while", "until", "for", "select"}
SSH_VALUE_FLAGS = set("bcDEeFIiJLlmOopQRSWwB")
SCP_VALUE_FLAGS = set("cDFiJloPSX")
RSYNC_VALUE_OPTS = {"-e", "--rsh", "--exclude", "--include", "--filter", "-f",
                    "--files-from", "--password-file", "--log-file", "--port", "-T",
                    "--temp-dir", "--partial-dir", "--chmod", "--chown", "-M",
                    "--remote-option", "--backup-dir", "--suffix", "--compare-dest",
                    "--copy-dest", "--link-dest", "--exclude-from", "--include-from"}
SSHPASS_VALUE_FLAGS = {"-p", "-f", "-d", "-P"}
WATCH_VALUE_FLAGS = {"-n", "--interval", "-d", "--differences", "-q", "--equexit"}
BYPASS_RE = re.compile(r"#[ \t]*airuleset:rig-ssh-ok(?:[ \t]+(\S[^\n]{2,}))?")
LOG_NAME = "airuleset-rig-ssh-%d.log"


class Scan:
    """What one command does to rig boxes."""

    def __init__(self):
        self.targets = []        # every rig box any ssh/scp/rsync names
        self.polled = []         # rig boxes hit by a polling shape


def _flag_args(tokens, value_flags):
    """Index of the first positional of an ssh/scp-style argv whose
    single-letter flags in ``value_flags`` take a value."""
    i = 0
    while i < len(tokens):
        t = tokens[i]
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


def _host_of(spec):
    """``user@host`` / ``ssh://user@host:port`` / ``[v6]`` -> host."""
    spec = re.sub(r"^[a-z]+://", "", spec)
    spec = spec.rsplit("@", 1)[-1]
    if spec.startswith("["):
        return spec[1:spec.find("]")] if "]" in spec else spec
    return spec.split("/", 1)[0].split(":", 1)[0]


def _remote_spec_host(tok):
    """The host of an scp/rsync operand naming a remote (``host:path``,
    ``user@host::mod``, ``rsync://host/``, ``[v6]:path``), else None."""
    if re.match(r"^(rsync|scp|sftp)://", tok):
        return _host_of(tok)
    if tok.startswith(("/", "./", "../", "~")):
        return None
    if tok.startswith("[") and "]:" in tok:
        return tok[1:tok.index("]")]
    if ":" not in tok:
        return None
    return tok.split(":", 1)[0].rsplit("@", 1)[-1]


def _ssh_parts(args):
    """``(host, remote command text)`` of an ssh argv (after ``ssh``)."""
    i = _flag_args(args, SSH_VALUE_FLAGS)
    if i >= len(args):
        return None, ""
    return _host_of(args[i]), " ".join(args[i + 1:])


def _scp_hosts(args):
    i = _flag_args(args, SCP_VALUE_FLAGS)
    return [h for h in (_remote_spec_host(t) for t in args[i:]) if h]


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


def _strip_sshpass(tk):
    i = 1
    while i < len(tk) and tk[i].startswith("-"):
        i += 2 if tk[i] in SSHPASS_VALUE_FLAGS else 1
    return tk[i:]


def _watch_command(args):
    i = 0
    while i < len(args) and args[i].startswith("-"):
        t = args[i]
        i += 2 if t in WATCH_VALUE_FLAGS and "=" not in t and len(t) == 2 else 1
    rest = args[i:]
    return rest[0] if len(rest) == 1 else " ".join(rest)


def _loops(text):
    """True when ``text`` (a remote command) itself polls: a loop head,
    ``watch`` or ``sleep`` anywhere in it."""
    for seg, _term in split_segments(text):
        raw = _tokens(seg)
        if raw and raw[0] in LOOP_HEADS:
            return True
        tk = _strip_prefix(raw)
        if tk and os.path.basename(tk[0]) in ("watch", "sleep"):
            return True
    return False


def _box(host, boxes, box_for_host):
    return box_for_host(host, boxes) if host else None


def scan(script, boxes, box_for_host, out=None, looped=False, depth=0):
    """Fill a ``Scan`` for ``script``; ``looped`` = the caller is a loop."""
    out = out or Scan()
    if depth > 4:
        return out
    text, docs = split_heredocs(script)
    for opener, body in docs:
        head = split_segments(opener)[-1][0] if opener.strip() else ""
        tk = _strip_prefix(_tokens(head))
        if tk and os.path.basename(tk[0]) in ("bash", "sh", "zsh", "dash") \
                and _shell_script(tk) is None:
            scan(body, boxes, box_for_host, out, looped, depth + 1)
    loop_depth, rig_calls, sleeps, hit = 0, 0, 0, []
    for seg, _term in split_segments(text):
        raw = _tokens(seg)
        if not raw:
            continue
        if raw[0] in LOOP_HEADS:
            loop_depth += 1
        elif raw[0] == "done":
            loop_depth = max(0, loop_depth - 1)
        tk = _strip_prefix(raw)
        if not tk:
            continue
        base = os.path.basename(tk[0])
        in_loop = looped or loop_depth > 0
        if base == "sshpass":
            tk = _strip_sshpass(tk)
            base = os.path.basename(tk[0]) if tk else ""
        if base == "sleep":
            sleeps += 1
            continue
        if base == "watch":
            scan(_watch_command(tk[1:]), boxes, box_for_host, out, True, depth + 1)
            continue
        inner = _shell_script(tk)
        if inner is not None:
            scan(inner, boxes, box_for_host, out, in_loop, depth + 1)
            continue
        if base == "ssh":
            host, remote = _ssh_parts(tk[1:])
            names = [_box(host, boxes, box_for_host)]
            in_loop = in_loop or (bool(remote) and _loops(remote))
        elif base == "scp":
            names = [_box(h, boxes, box_for_host) for h in _scp_hosts(tk[1:])]
        elif base == "rsync":
            names = [_box(h, boxes, box_for_host) for h in _rsync_hosts(tk[1:])]
        else:
            continue
        names = [n for n in names if n]
        if not names:
            continue
        rig_calls += 1
        out.targets += names
        hit += names
        if in_loop:
            out.polled += names
    if rig_calls >= 2 and sleeps:
        out.polled += hit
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
login loop on the box. A one-off read (one command, no loop) is not blocked.

Declared exception (logged): append  # airuleset:rig-ssh-ok <reason>
"""


def verdict(cmd, measure):
    """``(block message | '', bypass reason | '')`` for one Bash command."""
    boxes = measure.load_boxes()
    if not boxes:
        return "", ""
    result = scan(cmd, boxes, measure.box_for_host)
    if not result.targets:
        return "", ""
    me = measure.caller_account()
    what = ""
    if result.polled:
        what = "ssh/scp/rsync polling of rig box %s (a loop, watch, or repeated calls " \
               "with sleep)." % ", ".join(sorted(set(result.polled)))
    else:
        for box in sorted(set(result.targets)):
            held = [w for w in measure.open_windows(box) if w["account"] != me]
            if held:
                w = held[0]
                what = "%s holds a measurement window on %s until %s — decision: %s. " \
                       "Do not touch the box until it closes (measure check %s)." % (
                           w["account"], box, time.strftime("%H:%M", time.localtime(
                               w["until"])), w.get("decision", "?"), box)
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
