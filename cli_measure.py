"""Shared measurement gate for rig / broadcast boxes (#1419, owner 30.11.2026).

Projects kept measuring their rig boxes while their own standing watchdogs and
other projects' sessions logged in to the same box, then threw the results
away ("kazdy vymysli nejake meranie potom par hodin mera a potom povie ze
chyby sposobil sam"). This leaf keeps one small registry on dev1:

    <root>/<account>/boxes.json            the boxes this project declares
    <root>/<account>/histories.json        where their tuning history lives (#1490)
    <root>/<account>/jobs.json             its standing jobs that touch a box
    <root>/<account>/windows/<box>.json    its measurement / event window
    <root>/<account>/preflight/<box>.json  its last preflight result
    <root>/<account>/burned.jsonl          methods that disturbed a measurement

``<root>`` is ``/var/lib/airuleset/measure`` (root 0755, one account-owned
0755 subdir per project account, created by the root bootstrap step 3d-meas),
overridable with ``AIRULESET_MEASURE_ROOT`` for tests. A project WRITES only
its own dir (the caller's euid account); every reader takes the UNION of all
accounts. On a host of ``REGISTRY_AT`` every subcommand runs on dev1 over ssh, under the
project's own name (#1563). Reading is a local file read: zero load on any broadcast box. The
repository never carries box addresses (it is public): each project declares
its own with ``measure boxes declare``.

Trust model: the accounts are cooperating project sessions; the registry is a
coordination aid, not a security boundary. Any account may declare a box
(loopback / localhost refused) and only a declaring account opens a window
on it; every reader shows who declared and who wrote each line, and another
account's text is capped and stripped of control characters (``clean``).

``jobs.json`` is written by the project itself:
``{"jobs": [{"name": "...", "box": "<box>", "every": "60s",
"in_window": "skip" | "passive" | "keep: <what it protects>"}]}``.

Subcommands (``airuleset.py measure ...``): ``boxes declare|list``,
``history <box>`` (#1490: the box's tuning history, declared with
``boxes declare <box> --history owner/repo:path`` into its own file, so a
``boxes.json`` stays readable by older code), ``preflight <box> [--seconds N]``, ``window open|close|list``, ``check <box>``
(exit 3 while any account holds an open window; for standing jobs:
``airuleset.py measure check <box> || exit 0``) and ``burned add|list``.
Exit codes: 0 ok / free / clean, 2 refused or usage error, 3 background seen
or box held.
"""
import argparse
import ipaddress
import json
import math
import os
import pwd
import re
import shlex
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import measure_ssh_argv as ssh_argv

DEFAULT_ROOT = "/var/lib/airuleset/measure"
ROOT_ENV = "AIRULESET_MEASURE_ROOT"
AS_ENV = "AIRULESET_MEASURE_AS"
# hostname -> (where the rig's registry is, the name to write under there). presenter is the
# only project on dev2 that measures the rig (#1408); on dev1 each one has its own account.
REGISTRY_AT = {"dev2": ("newlevel@100.104.8.125", "presenter")}
PREFLIGHT_MAX_AGE_S = 15 * 60
WINDOW_MAX_S = 12 * 3600
SSH_PORT = 22
MAX_READ = 1 << 20                  # never read more than 1 MiB of a foreign file
NAME_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,62}$")
HOST_RE = re.compile(r"^(?=.{1,253}$)[A-Za-z0-9](?:[A-Za-z0-9-]{0,62}[A-Za-z0-9])?"
                     r"(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,62}[A-Za-z0-9])?)*$")
VERDICTS = ("clean", "self-disturbed", "external")
BOX_KEYS = {"addresses", "owner"}
# owner/repo:path of a GitHub file (fullmatch): no "." / ".." repo, no "..", no leading "/"
HISTORY_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]{0,38}/(?!\.\.?:)[A-Za-z0-9_.-]{1,100}"
                        r":(?!/)(?!.*\.\.)[A-Za-z0-9_./-]{1,200}")


def _now():
    return time.time()


def _sleep(seconds):
    time.sleep(seconds)


def measure_root():
    return Path(os.environ.get(ROOT_ENV) or DEFAULT_ROOT)


def caller_account():
    name = os.environ.get(AS_ENV, "")
    return name if NAME_RE.fullmatch(name) else pwd.getpwuid(os.geteuid()).pw_name


def own_dir():
    return measure_root() / caller_account()


def clean(text, limit=200):
    """Another account's text for display: printable, one line, capped."""
    text = re.sub(r"[\x00-\x1f\x7f-\x9f]", " ", str(text))
    text = re.sub(r"\x1b\[[0-9;]*[A-Za-z]", " ", text)
    return text[:limit] + ("…" if len(text) > limit else "")


def _warn(msg):
    sys.stderr.write("measure: %s\n" % msg)


# ---------------------------------------------------------------- file access

def _read_text(path):
    """The text of ``path`` or None (missing / unreadable / oversized / not a
    regular file). Another account controls these files: a FIFO would hang the
    hook and every standing ``check`` (review), a symlink would read another
    file with the reader's rights, so open non-blocking, never follow, and
    require S_ISREG."""
    try:
        fd = os.open(str(path), os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    except (FileNotFoundError, NotADirectoryError, IsADirectoryError):
        return None
    except OSError as exc:
        _warn("cannot read %s: %s" % (path, exc))
        return None
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            _warn("%s is not a regular file, ignored" % path)
            return None
        with os.fdopen(fd, "rb") as fh:
            fd = -1
            data = fh.read(MAX_READ + 1)
    except OSError as exc:
        _warn("cannot read %s: %s" % (path, exc))
        return None
    finally:
        if fd >= 0:
            os.close(fd)
    if len(data) > MAX_READ:
        _warn("%s is over %d bytes, ignored" % (path, MAX_READ))
        return None
    return data.decode("utf-8", "replace")


def _read_json(path):
    text = _read_text(path)
    if text is None:
        return None
    try:
        return json.loads(text)
    except (ValueError, RecursionError) as exc:   # review: deep nesting raises RecursionError
        _warn("%s is not valid JSON (%s), ignored" % (path, exc))
        return None


def _atomic_write(path, text):
    """Write ``text`` to ``path`` via a temp file in the same dir + rename."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".%s." % path.name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.chmod(tmp, 0o644)
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def _write_json(path, obj):
    _atomic_write(path, json.dumps(obj, indent=2, sort_keys=True) + "\n")


def _append_line(path, obj):
    """Append one JSON line (O_APPEND; a short line stays whole)."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(obj, sort_keys=True) + "\n"
    fd = os.open(str(path), os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o644)
    try:
        os.write(fd, line.encode("utf-8"))
    finally:
        os.close(fd)


def accounts():
    """Every account dir under the root (sorted); [] when there is no root."""
    root = measure_root()
    try:
        names = sorted(os.listdir(root))
    except (FileNotFoundError, NotADirectoryError):
        return []
    return [n for n in names if NAME_RE.match(n) and (root / n).is_dir()]


# ---------------------------------------------------------------- boxes

def _is_ip(addr):
    try:
        ipaddress.ip_address(addr)
    except ValueError:
        return False
    return True


def _norm(addr):
    """Lower-case; an IP literal in its canonical form."""
    addr = addr.strip("[]").lower()
    return str(ipaddress.ip_address(addr)) if _is_ip(addr) else addr.rstrip(".")


def _address_ok(addr):
    """An IP or hostname that can be a remote box: never this host itself
    (loopback, localhost), an unspecified, link-local or multicast address."""
    if not isinstance(addr, str):
        return False
    if _is_ip(addr):
        ip = ipaddress.ip_address(addr)
        return not (ip.is_loopback or ip.is_unspecified or ip.is_link_local
                    or ip.is_multicast)
    return bool(HOST_RE.match(addr)) and addr.lower().rstrip(".") not in (
        "localhost", "localhost.localdomain")


def validate_boxes(obj):
    """Errors of a ``boxes.json`` object ([] = valid)."""
    if not isinstance(obj, dict) or set(obj) != {"boxes"} or not isinstance(obj["boxes"], dict):
        return ['top level must be {"boxes": {...}}']
    errors = []
    for name, spec in obj["boxes"].items():
        if not isinstance(name, str) or not NAME_RE.match(name):
            errors.append("box name %r: lowercase letters, digits, . _ -" % (name,))
            continue
        if not isinstance(spec, dict) or set(spec) != BOX_KEYS:
            errors.append("box %s: exactly the keys addresses + owner" % name)
            continue
        addrs = spec["addresses"]
        if not isinstance(addrs, list) or not addrs:
            errors.append("box %s: addresses must be a non-empty list" % name)
        else:
            errors += ["box %s: bad address %r" % (name, a) for a in addrs if not _address_ok(a)]
        if not isinstance(spec["owner"], str) or not NAME_RE.match(spec["owner"]):
            errors.append("box %s: owner must be a project name" % name)
    return errors


def validate_histories(obj):
    """Errors of a ``histories.json`` object ``{"histories": {box: ref}}``."""
    if not isinstance(obj, dict) or set(obj) != {"histories"} \
            or not isinstance(obj["histories"], dict):
        return ['top level must be {"histories": {...}}']
    return ["box %r: history must be owner/repo:path" % (name,)
            for name, ref in obj["histories"].items()
            if not (isinstance(name, str) and NAME_RE.match(name) and isinstance(ref, str)
                    and HISTORY_RE.fullmatch(ref))]


def load_boxes():
    """Union of every account's valid ``boxes.json``:
    ``{name: {"addresses": [...], "owners": [...], "declared_by": [...]}}``."""
    union = {}
    for acct in accounts():
        obj = _read_json(measure_root() / acct / "boxes.json")
        if obj is None:
            continue
        errors = validate_boxes(obj)
        if errors:
            _warn("%s/boxes.json ignored: %s" % (acct, "; ".join(errors)))
            continue
        for name, spec in obj["boxes"].items():
            row = union.setdefault(name, {"addresses": set(), "owners": set(),
                                          "declared_by": set(), "histories": set()})
            row["addresses"].update(_norm(a) for a in spec["addresses"])
            row["owners"].add(spec["owner"])
            row["declared_by"].add(acct)
    for acct in accounts():
        obj = _read_json(measure_root() / acct / "histories.json")
        if obj is None:
            continue
        errors = validate_histories(obj)
        if errors:
            _warn("%s/histories.json ignored: %s" % (acct, "; ".join(errors)))
            continue
        for name, ref in obj["histories"].items():
            if name in union:                  # a history of an undeclared box is no box
                union[name]["histories"].add(ref)
    return {name: {k: sorted(v) for k, v in row.items()} for name, row in union.items()}


def box_for_host(host, boxes):
    """The declared box whose name or address is ``host`` (None otherwise)."""
    host = _norm(host)
    for name, row in boxes.items():
        if host == name or host in row["addresses"]:
            return name
    return None


# ---------------------------------------------------------------- windows

def _window_path(acct, box):
    return measure_root() / acct / "windows" / ("%s.json" % box)


def _is_open(win, now):
    return (isinstance(win, dict) and win.get("state") == "open"
            and isinstance(win.get("until"), (int, float)) and win["until"] > now)


def open_windows(box, now=None):
    """Every account's open, unexpired window on ``box``."""
    now = _now() if now is None else now
    out = []
    for acct in accounts():
        win = _read_json(_window_path(acct, box))
        if _is_open(win, now):
            out.append(dict(win, account=acct, box=box))
    return out


def all_open_windows(now=None):
    """Every open, unexpired window of every account (any box)."""
    now = _now() if now is None else now
    out = []
    for acct in accounts():
        wdir = measure_root() / acct / "windows"
        try:
            names = sorted(os.listdir(wdir))
        except (FileNotFoundError, NotADirectoryError):
            continue
        for fn in names:
            box = fn[:-5] if fn.endswith(".json") else ""
            if NAME_RE.match(box):
                win = _read_json(wdir / fn)
                if _is_open(win, now):
                    out.append(dict(win, account=acct, box=box))
    return out


def _hm(ts):
    return time.strftime("%H:%M", time.localtime(ts))


def describe(win):
    return "%s holds %s until %s — decision (written by %s): %s" % (
        win["account"], win.get("box", "?"), _hm(win["until"]), win["account"],
        clean(win.get("decision", "?")))


def _deadline(hhmm, now):
    """Epoch of the next local ``HH:MM`` after ``now`` (today or tomorrow)."""
    m = re.match(r"^([01]?\d|2[0-3]):([0-5]\d)$", hhmm or "")
    if not m:
        raise ValueError("--until must be HH:MM")
    for day in (0, 1):
        t = time.localtime(now + day * 86400)
        target = time.mktime((t.tm_year, t.tm_mon, t.tm_mday, int(m.group(1)),
                              int(m.group(2)), 0, 0, 0, -1))
        if target > now:
            return target
    return target


# ---------------------------------------------------------------- jobs / burned

IN_WINDOW_RE = re.compile(r"^(skip|passive|keep: \S.*)$")
JOB_KEYS = {"name", "box", "every", "in_window"}


def job_errors(job):
    """Errors of one ``jobs.json`` entry ([] = valid)."""
    if not isinstance(job, dict) or set(job) != JOB_KEYS:
        return ["a job has exactly the keys name, box, every, in_window"]
    errors = []
    if not all(isinstance(job[k], str) and job[k].strip() for k in JOB_KEYS):
        errors.append("every job field is a non-empty string")
    elif not NAME_RE.match(job["box"]):
        errors.append("job %s: bad box name" % job["name"])
    elif not IN_WINDOW_RE.match(job["in_window"]):
        errors.append("job %s: in_window is skip | passive | keep: <what it protects>"
                      % job["name"])
    return errors


def jobs_for(box):
    out = []
    for acct in accounts():
        obj = _read_json(measure_root() / acct / "jobs.json")
        jobs = obj.get("jobs") if isinstance(obj, dict) else None
        if not isinstance(jobs, list):
            continue
        out += [dict(job, account=acct, invalid="; ".join(job_errors(job)))
                for job in jobs if isinstance(job, dict) and job.get("box") == box]
    return out


def burned(box=None):
    out = []
    for acct in accounts():
        text = _read_text(measure_root() / acct / "burned.jsonl")
        for n, line in enumerate((text or "").splitlines(), 1):
            try:
                row = json.loads(line)
            except ValueError:
                _warn("%s/burned.jsonl line %d is not JSON, skipped" % (acct, n))
                continue
            if isinstance(row, dict) and (box is None or row.get("box") == box):
                out.append(dict(row, account=acct))
    return out


# ---------------------------------------------------------------- preflight

_SS_LINE = re.compile(r"^(\S+)\s+\d+\s+\d+\s+(\S+)\s+(\S+)")


def _split_hostport(field):
    host, _, port = field.rpartition(":")
    return host.strip("[]").split("%", 1)[0].lower(), port


def parse_ss(text, addresses):
    """Distinct connections to port 22 of ``addresses`` in one ``ss -tan``
    sample: a set of ``(local, peer)`` keys (a LISTEN socket is none)."""
    seen = set()
    for line in text.splitlines():
        m = _SS_LINE.match(line.strip())
        if not m or m.group(1) == "LISTEN":
            continue
        peer_host, peer_port = _split_hostport(m.group(3))
        if peer_port == str(SSH_PORT) and peer_host in addresses:
            seen.add((m.group(2), m.group(3)))
    return seen


def _resolve(addresses):
    """Literal IPs of the box. A hostname is resolved locally; a failure is
    reported and that name simply never matches an ``ss`` peer."""
    out = set()
    for addr in addresses:
        if _is_ip(addr):
            out.add(str(ipaddress.ip_address(addr)))
            continue
        try:
            infos = socket.getaddrinfo(addr, SSH_PORT, proto=socket.IPPROTO_TCP)
        except OSError as exc:
            _warn("cannot resolve %s: %s" % (addr, exc))
            continue
        out.update(info[4][0].lower() for info in infos)
    return out


def box_processes(names):
    """``{pid: "user: argv"}`` of local ssh-family processes naming ``names``
    (box names / addresses) -- passive, every account (``/proc`` cmdline)."""
    found = {}
    try:
        pids = [p for p in os.listdir("/proc") if p.isdigit()]
    except OSError as exc:
        _warn("cannot list /proc: %s" % exc)
        return found
    for pid in pids:
        try:
            with open("/proc/%s/cmdline" % pid, "rb") as fh:
                argv = fh.read(8192).decode("utf-8", "replace").split("\0")
            uid = os.stat("/proc/%s" % pid).st_uid
        except OSError:
            continue                           # the process ended meanwhile
        argv = [a for a in argv if a]
        if not argv or os.path.basename(argv[0]) not in ssh_argv.SSH_TOOLS:
            continue
        if any(_norm(h) in names for h in ssh_argv.call_hosts(argv)[0]):
            try:
                user = pwd.getpwuid(uid).pw_name
            except KeyError:
                user = str(uid)
            found[int(pid)] = "%s: %s" % (user, clean(ssh_argv.shown(argv)))
    return found


def proc_hidden():
    """True when /proc hides other users' processes (``hidepid``)."""
    text = _read_text("/proc/self/mountinfo") or ""
    return any(" /proc " in ln and "hidepid=" in ln and "hidepid=0" not in ln
               for ln in text.splitlines())


def sample_ss():
    ss = shutil.which("ss")
    if not ss:
        raise RuntimeError("ss not found (iproute2)")
    # -a: TIME-WAIT rows keep a sub-second login visible for ~60 s (review:
    # `-tn` saw 31 of 92 connections in 10 s)
    r = subprocess.run([ss, "-tan"], capture_output=True, text=True, timeout=10)
    if r.returncode != 0:
        raise RuntimeError("ss -tan failed: %s" % r.stderr.strip())
    return r.stdout


def _finite(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def mcp_calls(box, now=None):
    """remoteos-mcp#151: the gateway's per-box MCP call count, summed over every
    account's fresh ``mcp-calls.json``; None = unknown (no fresh file names the
    box, or a file is malformed). Stale = older than twice its period."""
    now = _now() if now is None else now
    total, known = 0, False
    for acct in accounts():
        obj = _read_json(measure_root() / acct / "mcp-calls.json")
        if not isinstance(obj, dict):
            continue
        upd, period, boxes = obj.get("updated"), obj.get("period_s"), obj.get("boxes")
        if (not _finite(upd) or not _finite(period) or period <= 0
                or not isinstance(boxes, dict) or not 0 <= now - upd <= 2 * period):
            continue                           # stale, future, NaN/inf, bool or malformed
        n = boxes.get(box)
        if isinstance(n, int) and not isinstance(n, bool) and n >= 0:
            total, known = total + n, True
    return total if known else None


def cmd_preflight(args):
    boxes = load_boxes()
    if args.box not in boxes:
        print("unknown box %r — declare it first: measure boxes declare" % args.box)
        return 2
    seconds = max(1, min(int(args.seconds), 600))
    addrs = _resolve(boxes[args.box]["addresses"])
    seen, procs = set(), {}
    names = set(addrs) | {_norm(a) for a in boxes[args.box]["addresses"]} | {args.box}
    if proc_hidden():
        print("WARNING: /proc is mounted hidepid: other accounts' processes are invisible")
    for i in range(seconds):
        if i:
            _sleep(1)
        try:
            seen |= parse_ss(sample_ss(), addrs)
        except (RuntimeError, OSError, subprocess.SubprocessError) as exc:
            print("REFUSED: the ss sample failed (%s) — no preflight recorded" % exc)
            return 2
        procs.update(box_processes(names))
    me = caller_account()
    others = [w for w in open_windows(args.box) if w["account"] != me]
    jobs, burns = jobs_for(args.box), burned(args.box)
    mcp = mcp_calls(args.box)
    is_clean = not seen and not others and not procs and mcp == 0   # unknown is not clean
    print("preflight %s: %d s, %d ssh connection(s) from %s" % (
        args.box, seconds, len(seen), socket.gethostname()))
    for local, peer in sorted(seen):
        print("  ssh %s -> %s" % (local, peer))
    print("%d local ssh/scp/rsync process(es) naming %s" % (len(procs), args.box))
    for pid, desc in sorted(procs.items()):
        print("  process %d %s" % (pid, desc))
    print("MCP calls: unknown (no fresh gateway counter for %s) -- not clean, "
          "a window needs --accept" % args.box if mcp is None
          else "%d MCP call(s) to %s through the gateway" % (mcp, args.box))
    print("declared jobs touching %s: %d" % (args.box, len(jobs)))
    for job in jobs:
        print("  %s: %s every %s, in window: %s" % (
            job["account"], clean(job.get("name", "?"), 80), clean(job.get("every", "?"), 40),
            clean(job.get("in_window", "UNDECLARED"))))
        if job["invalid"]:
            print("    INVALID: %s" % job["invalid"])
    for win in others:
        print("open window: " + describe(win))
    print("burned methods for %s: %d" % (args.box, len(burns)))
    for row in burns:
        print("  (written by %s) %s — found: %s — instead: %s" % (
            row["account"], clean(row.get("method")), clean(row.get("found")),
            clean(row.get("instead"))))
    _write_json(own_dir() / "preflight" / ("%s.json" % args.box), {
        "at": _now(), "box": args.box, "seconds": seconds,
        "connections": len(seen), "processes": len(procs),
        "other_windows": len(others), "mcp_calls": mcp, "clean": is_clean})
    if is_clean:
        print("CLEAN")
        return 0
    print("BACKGROUND SEEN — a window opens only with --accept \"<why>\"")
    return 3


# ---------------------------------------------------------------- window

def _open_refusal(args, now):
    """The reason ``window open`` refuses ('' = allowed)."""
    if args.box not in load_boxes():
        return "unknown box %r — declare it first: measure boxes declare" % args.box
    mine = _read_json(own_dir() / "boxes.json")
    if not isinstance(mine, dict) or validate_boxes(mine) or args.box not in mine["boxes"]:
        return ("only a project that declares %s opens a window on it — "
                "measure boxes declare %s --address … --owner …" % (args.box, args.box))
    if not args.tool_memory and not args.no_box_tool:
        return ("a measuring tool on the box needs a memory bound: --tool-memory <cap>, "
                "or --no-box-tool when nothing runs on the box")
    if _deadline(args.until, now) - now > WINDOW_MAX_S:
        return "--until is more than 12 h away; split the measurement"
    me = caller_account()
    for win in open_windows(args.box, now):
        return ("your window is already open" if win["account"] == me
                else "box held: " + describe(win))
    prev = _read_json(_window_path(me, args.box))
    if isinstance(prev, dict) and prev.get("state") == "open":
        return ("your last window on %s expired without a verdict — first: measure window "
                "close %s --verdict clean|self-disturbed|external --compared \"<with the tool / without it>\""
                % (args.box, args.box))
    att = _read_json(own_dir() / "attempts" / ("%s.json" % args.box))
    if isinstance(att, dict) and isinstance(att.get("count"), int) \
            and isinstance(att.get("max"), int):
        if att.get("decision") != args.decision.strip():
            if not args.new_decision.strip():
                return ("your last measurement on %s served another decision — record why "
                        "this one is new: --new-decision \"<why>\"" % args.box)
        elif att["count"] >= att["max"]:
            return ("attempt %d of %d for this decision — fix and prove the method, or "
                    "record a new decision: --new-decision \"<why>\" with another --decision"
                    % (att["count"] + 1, att["max"]))
    pre = _read_json(own_dir() / "preflight" / ("%s.json" % args.box))
    if not isinstance(pre, dict) or not isinstance(pre.get("at"), (int, float)):
        return "no preflight — run: measure preflight %s" % args.box
    if now - pre["at"] > PREFLIGHT_MAX_AGE_S:
        return "preflight older than 15 min — run it again"
    if not pre.get("clean") and not args.accept.strip():
        return "preflight saw background — fix it, or record why with --accept \"<why>\""
    if (isinstance(prev, dict) and prev.get("verdict") == "self-disturbed"
            and not args.method_fixed.strip()):
        return ("your last window on %s was self-disturbed — prove the fixed method first: "
                "--method-fixed \"<evidence>\"" % args.box)
    return ""


def _window_open(args, now, me):
    try:
        reason = _open_refusal(args, now)
    except ValueError as exc:
        reason = str(exc)
    if reason:
        print("REFUSED: " + reason)
        return 2
    win = {"box": args.box, "account": me, "state": "open", "opened_at": now,
           "until": _deadline(args.until, now), "decision": args.decision.strip(),
           "max_attempts": args.max_attempts,
           "stop_rules_checked": args.stop_rules_checked.strip(),
           "accept": args.accept.strip(), "tool_memory": args.tool_memory,
           "no_box_tool": bool(args.no_box_tool), "method_fixed": args.method_fixed.strip(),
           "new_decision": args.new_decision.strip()}
    _write_json(_window_path(me, args.box), win)
    rivals = [w for w in open_windows(args.box, now) if w["account"] != me]
    if rivals:          # another account opened in the same instant: it keeps the box
        win.update(state="closed", verdict="race-lost", closed_at=now)
        _write_json(_window_path(me, args.box), win)
        print("REFUSED: box held: " + describe(rivals[0]))
        return 2
    att_path = own_dir() / "attempts" / ("%s.json" % args.box)
    att = _read_json(att_path)
    same = isinstance(att, dict) and att.get("decision") == win["decision"]
    _write_json(att_path, {"decision": win["decision"],
                           "count": (att.get("count", 0) if same else 0) + 1,
                           "max": att.get("max", args.max_attempts) if same else args.max_attempts})
    print("window open: %s until %s" % (args.box, _hm(win["until"])))
    return 0


def _window_close(args, now, me):
    win = _read_json(_window_path(me, args.box))
    if not isinstance(win, dict) or win.get("state") != "open":
        print("REFUSED: you have no open window on %s" % args.box)
        return 2
    if args.verdict == "self-disturbed":
        if not all(f.strip() for f in (args.burned_method, args.found, args.instead)):
            print("REFUSED: self-disturbed needs --burned-method, --found and --instead")
            return 2
        _append_line(own_dir() / "burned.jsonl", {
            "at": now, "box": args.box, "account": me, "method": args.burned_method.strip(),
            "found": args.found.strip(), "instead": args.instead.strip()})
    elif not args.compared.strip():     # #1510: without it nobody knows whether the tool caused the effect
        print("REFUSED: %s needs --compared \"<the effect with the measuring tool / without it>\"; "
              "nothing measured = say so there" % args.verdict)
        return 2
    win.update(state="closed", verdict=args.verdict, compared=args.compared.strip(), closed_at=now)
    _write_json(_window_path(me, args.box), win)
    print("window closed: %s (%s)" % (args.box, args.verdict))
    if args.verdict == "external":      # #1541: the method was not the reason, so the attempt is given back
        path = own_dir() / "attempts" / ("%s.json" % args.box)
        att = _read_json(path)
        if isinstance(att, dict) and att.get("decision") == win.get("decision") \
                and isinstance(att.get("count"), int):
            _write_json(path, dict(att, count=max(0, att["count"] - 1)))
            print("ended from outside: this attempt does not count")
    return 0


def cmd_window(args):
    now, me = _now(), caller_account()
    if args.w_action == "list":
        rows = all_open_windows(now)
        for win in rows:
            print(describe(win))
        if not rows:
            print("no open window")
        return 0
    if not args.box:
        print("REFUSED: window %s needs a box" % args.w_action)
        return 2
    if args.w_action == "open":
        missing = [f for f, v in (("--until", args.until), ("--decision", args.decision),
                                  ("--stop-rules-checked", args.stop_rules_checked))
                   if not v.strip()]
        if args.max_attempts < 1:
            missing.append("--max-attempts (at least 1)")
        if missing:
            print("REFUSED: window open needs %s" % ", ".join(missing))
            return 2
        return _window_open(args, now, me)
    if not args.verdict:
        print("REFUSED: window close needs --verdict clean|self-disturbed|external, and --compared "
              "\"<with the tool / without it>\" (self-disturbed: --burned-method, --found, --instead)")
        return 2
    return _window_close(args, now, me)


# ---------------------------------------------------------------- check / boxes / burned

def cmd_check(args):
    boxes, host = load_boxes(), _norm(args.box)
    names = {n for n, row in boxes.items() if host == n or host in row["addresses"]}
    if not names:
        print("unknown box %r: no project declared it, see measure boxes list" % args.box)
    held = [win for name in sorted(names | {args.box}) for win in open_windows(name)]
    for win in held:
        print("HELD: " + describe(win))
    return 3 if held else 0


def cmd_boxes(args):
    if args.b_action == "list":
        boxes = load_boxes()
        for name, row in sorted(boxes.items()):
            print("%s  %s  owner: %s  declared by: %s%s" % (
                name, " ".join(row["addresses"]), ", ".join(row["owners"]),
                ", ".join(row["declared_by"]),
                "".join("  history: " + h for h in row["histories"])))
        if not boxes:
            print("no box declared")
        return 0
    if args.history and not HISTORY_RE.fullmatch(args.history):
        print("REFUSED: --history must be owner/repo:path of the history file on GitHub")
        return 2
    path = own_dir() / "boxes.json"
    current = _read_json(path)
    if current is None or validate_boxes(current):
        current = {"boxes": {}}
    old = current["boxes"].get(args.name)
    if args.name and args.address and args.owner:
        old = old or {"addresses": [], "owner": args.owner}
        keep = set() if args.replace else set(old["addresses"])  # --replace: exactly these
        spec = {"addresses": sorted(keep | set(args.address)), "owner": args.owner}
        candidate = {"boxes": dict(current["boxes"], **{args.name: spec})}
        errors = validate_boxes(candidate)
        if errors:
            print("REFUSED: " + "; ".join(errors))
            return 2
        _write_json(path, candidate)
        print("declared %s: %s (owner %s)" % (args.name, " ".join(spec["addresses"]),
                                              args.owner))
    elif not (old and args.history):
        print("REFUSED: boxes declare <name> --address A [--address B] --owner <project>"
              " [--history owner/repo:path]  (--history alone: a box you declared)")
        return 2
    if args.history:
        hpath = own_dir() / "histories.json"
        hist = _read_json(hpath)
        hist = hist if hist is not None and not validate_histories(hist) else {"histories": {}}
        hist["histories"][args.name] = args.history
        _write_json(hpath, hist)
        print("history of %s: %s" % (args.name, args.history))
    return 0


def cmd_history(args):
    """#1490: print the tuning history file of a box (a ``gh api`` read)."""
    row = load_boxes().get(args.box)
    if row is None:
        print("unknown box %r — declare it first: measure boxes declare" % args.box)
        return 2
    if not row["histories"]:
        print("%s has no declared tuning history. The project that keeps it declares it: "
              "measure boxes declare %s --history owner/repo:path" % (args.box, args.box))
        return 0
    rc = 0
    for ref in row["histories"]:
        repo, path = ref.split(":", 1)
        print("== %s history: %s" % (args.box, ref))
        try:
            r = subprocess.run(["gh", "api", "repos/%s/contents/%s" % (repo, path),
                                "-H", "Accept: application/vnd.github.raw"],
                               capture_output=True, text=True, timeout=30)
            ok, text = r.returncode == 0, r.stdout if r.returncode == 0 else r.stderr
        except (OSError, subprocess.SubprocessError) as exc:
            ok, text = False, str(exc)
        if ok:
            print(text[:MAX_READ])
            continue
        rc = 2
        print("could not read it (%s): open https://github.com/%s/blob/HEAD/%s"
              % (clean(text.strip(), 200), repo, path))
    return rc


def cmd_jobs(args):
    if args.j_action == "list":
        rows = [j for acct in accounts() for j in _own_jobs(acct)
                if args.name is None or j.get("box") == args.name]
        for job in rows:
            print("%s  %s: %s every %s, in window: %s%s" % (
                job.get("box"), job["account"], job.get("name"), job.get("every"),
                job.get("in_window"), "  INVALID" if job_errors(_plain(job)) else ""))
        if not rows:
            print("no job declared")
        return 0
    job = {"name": args.name or "", "box": args.box, "every": args.every,
           "in_window": args.in_window}
    errors = job_errors(job)
    if errors:
        print("REFUSED: " + "; ".join(errors))
        return 2
    path = own_dir() / "jobs.json"
    current = _read_json(path)
    jobs = current.get("jobs") if isinstance(current, dict) else None
    jobs = [j for j in (jobs if isinstance(jobs, list) else [])
            if isinstance(j, dict) and not (
                j.get("name") == job["name"] and j.get("box") in (job["box"], None))]
    _write_json(path, {"jobs": jobs + [job]})
    print("job %s on %s: %s" % (job["name"], job["box"], job["in_window"]))
    return 0


def _own_jobs(acct):
    obj = _read_json(measure_root() / acct / "jobs.json")
    jobs = obj.get("jobs") if isinstance(obj, dict) else None
    return [dict(j, account=acct) for j in (jobs if isinstance(jobs, list) else [])
            if isinstance(j, dict)]


def _plain(job):
    return {k: v for k, v in job.items() if k in JOB_KEYS}


def cmd_burned(args):
    if args.u_action == "list":
        rows = burned(args.box)
        for row in rows:
            print("%s  (written by %s) %s — found: %s — instead: %s" % (
                clean(row.get("box"), 64), row["account"], clean(row.get("method")),
                clean(row.get("found")), clean(row.get("instead"))))
        if not rows:
            print("no burned method")
        return 0
    if not args.box or not all(f.strip() for f in (args.method, args.found, args.instead)):
        print("REFUSED: burned add <box> --method ... --found ... --instead ...")
        return 2
    _append_line(own_dir() / "burned.jsonl", {
        "at": _now(), "box": args.box, "account": caller_account(),
        "method": args.method.strip(), "found": args.found.strip(),
        "instead": args.instead.strip()})
    print("burned: %s on %s" % (args.method.strip(), args.box))
    return 0


# ---------------------------------------------------------------- argparse

def _box_arg(value):
    if not NAME_RE.match(value):
        raise argparse.ArgumentTypeError("box name: lowercase letters, digits, . _ -")
    return value


def _add_arguments(p):
    sp = p.add_subparsers(dest="m_action", required=True)
    b = sp.add_parser("boxes", help="declare / list rig boxes (union of every project)")
    b.add_argument("b_action", choices=["declare", "list"])
    b.add_argument("name", nargs="?", type=_box_arg)
    b.add_argument("--address", action="append", default=[])
    b.add_argument("--owner", default="")
    b.add_argument("--replace", action="store_true",
                   help="set the address list to exactly the given --address values")
    b.add_argument("--history", default="", help="owner/repo:path of the box's tuning history")
    h = sp.add_parser("history", help="print the box's tuning history (#1490)")
    h.add_argument("box", type=_box_arg)
    pf = sp.add_parser("preflight", help="passive ssh count from dev1 + jobs, "
                                         "windows and burned methods of the box")
    pf.add_argument("box", type=_box_arg)
    pf.add_argument("--seconds", type=int, default=60)
    w = sp.add_parser("window", help="open / close / list a measurement window")
    w.add_argument("w_action", choices=["open", "close", "list"])
    w.add_argument("box", nargs="?", type=_box_arg)
    for flag in ("--until", "--decision", "--stop-rules-checked", "--tool-memory",
                 "--accept", "--method-fixed", "--burned-method", "--found", "--instead", "--compared"):
        w.add_argument(flag, default="")
    w.add_argument("--max-attempts", type=int, default=0)
    w.add_argument("--new-decision", default="", help="why this window serves a new decision")
    w.add_argument("--no-box-tool", action="store_true")
    w.add_argument("--verdict", choices=VERDICTS)
    j = sp.add_parser("jobs", help="declare / list standing jobs that touch a box")
    j.add_argument("j_action", choices=["declare", "list"])
    j.add_argument("name", nargs="?")
    j.add_argument("--box", default="")
    j.add_argument("--every", default="")
    j.add_argument("--in-window", default="", help="skip | passive | keep: <what it protects>")
    c = sp.add_parser("check", help="exit 3 while any project holds a window on the box")
    c.add_argument("box", type=_box_arg)
    u = sp.add_parser("burned", help="add / list burned methods")
    u.add_argument("u_action", choices=["add", "list"])
    u.add_argument("box", nargs="?", type=_box_arg)
    for flag in ("--method", "--found", "--instead"):
        u.add_argument(flag, default="")


def _run_at_registry(dest, name, argv):
    """The same command on the registry's host: its output and its exit code. No
    answer is a refusal: a box nobody could ask about is not free."""
    rc = subprocess.run(
        ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", "-o", "ServerAliveInterval=15",
         dest, "%s=%s python3 ~/devel/airuleset/airuleset.py measure %s" % (
             AS_ENV, name, shlex.join(argv))],
        stdin=subprocess.DEVNULL).returncode
    if rc == 255:
        print("REFUSED: the registry at %s did not answer" % dest)
        return 2
    return rc


def cmd_measure(args, argv=None):
    there = None if os.environ.get(ROOT_ENV) else REGISTRY_AT.get(socket.gethostname())
    if there:
        return _run_at_registry(
            *there, sys.argv[sys.argv.index("measure") + 1:] if argv is None else argv)
    handler = {"boxes": cmd_boxes, "history": cmd_history, "preflight": cmd_preflight,
               "window": cmd_window,
               "check": cmd_check, "burned": cmd_burned, "jobs": cmd_jobs}[args.m_action]
    try:
        return handler(args)
    except PermissionError as exc:
        print("REFUSED: cannot write %s (%s) — the root bootstrap (account-bootstrap "
              "step 3d-meas) creates %s" % (exc.filename, exc.strerror, own_dir()))
        return 2


def register_parser(sub):
    p = sub.add_parser("measure", help="#1419: shared gate for measurements on rig boxes "
                                       "(boxes|preflight|window|check|burned)")
    _add_arguments(p)


def main(argv=None):
    p = argparse.ArgumentParser(prog="airuleset.py measure")
    _add_arguments(p)
    argv = sys.argv[1:] if argv is None else argv
    try:
        args = p.parse_args(argv)
    except SystemExit as exc:
        return exc.code if isinstance(exc.code, int) else 2
    return cmd_measure(args, argv)


if __name__ == "__main__":
    sys.exit(main())
