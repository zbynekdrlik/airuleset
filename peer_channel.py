#!/usr/bin/env python3
"""peer channel — cross-account Claude session messaging over Claude Code Channels (#1266).

One copy per Claude Code session, started by the ``peer@airuleset`` plugin as an MCP stdio
server: it declares ``claude/channel`` (an inbound message lands as ``<channel
source="plugin:peer:peer" from="<project>">``, never typed into the prompt), exposes
``peers`` and ``peer_send(to, text)``, and listens on
``/run/claude-peers/<account>/<project>.<pid>.sock`` ONLY when launched with ``--channels
plugin:peer@airuleset`` (else Claude Code drops the event and a sender would read
"delivered") AND its project has a link. The root leg (``cli_peer_channel``) makes that dir
a 1 MiB tmpfs, ``root:root 0750``, one ``r-x`` ACL and one owned subdir per linked account.

Trust (the account is the boundary): the RECEIVER checks ``SO_PEERCRED`` right after
``accept`` (an unlinked uid is closed unread), the claimed sender must be a project of this
host (registry row, bridge far end or #1320 ``streams`` member) owned by that uid, the
target this session's project, the pair a link; the SENDER only uses sockets the target
account owns in its subdir and re-checks ``SO_PEERCRED``; another box is a bridge (#1266:
``ssh <box> peer_channel.py bridge``, an ordinary ``Peer`` there); bounded connections,
deadlines, line size and a per-sender rate limit. #1330: the receiver marks a ``streams``
sender ``trust="untrusted"`` from its OWN config. Events are JSON lines in
``~/.claude/logs/peer-channel.log``. Stdlib only; ``python3 -I`` plus the sibling ``peer_policy.py`` (#1415).
"""
import argparse
import json
import os
import pwd
import re
import signal
import socket
import stat
import struct
import sys
import threading
import time
from collections import deque

sys.path.append(os.path.dirname(os.path.abspath(__file__)))  # #1415: the sibling policy, never ahead of stdlib
from peer_policy import INSTRUCTIONS, RATE_MAX, RATE_WINDOW_S, SEND_RULE, TOOLS, UNTRUSTED, send_refusal  # noqa: E402,F401

SOCK_DIR = "/run/claude-peers"
CONFIG_DIR = os.path.dirname(os.path.abspath(__file__))
SNAPSHOT_DIR = "/etc/airuleset/peer"    # #1270: root-owned, written by the root leg
REGISTRY_FILE = "projects-registry.json"
LINKS_FILE = "peer-links.json"
CHANNEL_ARG = "plugin:peer@airuleset"
NOT_ARMED = "session was not launched with --channels " + CHANNEL_ARG
PROGRAM_PREFIX = "Automatic report from a program of %s, not from its Claude session. "  # #1498
NO_SESSION = ("{p} has no live session: only the owner starts sessions. If a ticket waits on {p}, make it an owner action now (a ❓ asking the owner to start {p}'s session + label needs-owner-action = U), never an ops-wait/W park (#1374).")
LOG_MAX_BYTES = 5 * 1024 * 1024
MAX_TEXT = 100_000                  # #1269: one long reply stays one message (was 4000)
MAX_WIRE = 6 * MAX_TEXT + 1024      # a JSON \uXXXX escape is 6 bytes per char
IO_TIMEOUT_S = 5.0                  # one OVERALL deadline per connection
SEND_BUDGET_S = 12.0                # all sockets of one peer_send / peers call
BRIDGE_RETRY_S = 15.0               # #1266: first ssh reconnect pause, doubles up to the max
BRIDGE_RETRY_MAX_S = 300.0          # a refused key must not trip fail2ban on the box
BRIDGE_STABLE_S = 60.0              # a bridge that lived this long resets the pause
BRIDGE_BEAT_S = 30.0                # sshd sees a dead client only after hours
BRIDGE_ACK_S = 3.0                  # #1406: the far end waits this long for the home's verdict
BRIDGE_HELLO_S = 1.0                # #1406: a message this early waits for the home's hello
BRIDGE_SILENCE_S = 90.0             # the far end exits after this much stdin silence
LATE_LINK_S = 60.0                  # #1548: how often a session without a listener looks again
MAX_CONNS = 8
PENDING_MAX = 50                    # #1269: messages held before the MCP handshake ends
FLEET_HOST = {"odoo-gatekeeper": "gatekeeper"}   # #1365: a socket hostname -> its fleet name
PROJECT_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
SOCK_NAME_RE = re.compile(r"^([A-Za-z0-9][A-Za-z0-9_-]{0,63})\.(\d{1,10})\.sock$")
PROTOCOLS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
DEFAULT_PROTOCOL = "2025-06-18"
_CTRL_RE = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")


# -- Logging (per account, JSON lines, size-capped one-step rotation) --
class Log:
    def __init__(self, path):
        self.path = path
        self.lock = threading.Lock()

    def __call__(self, event, **fields):
        rec = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "event": event,
               "pid": os.getpid()}
        rec.update(fields)
        line = json.dumps(rec) + "\n"     # ASCII: a lone surrogate never raises
        with self.lock:
            try:
                os.makedirs(os.path.dirname(self.path), exist_ok=True)
                if os.path.exists(self.path) and os.path.getsize(self.path) > LOG_MAX_BYTES:
                    os.replace(self.path, self.path + ".1")
                with open(self.path, "a", encoding="utf-8") as f:
                    f.write(line)
            except OSError as e:
                sys.stderr.write("peer-channel: log write failed: %s\n" % e)


# -- Config: registry (project -> host/account/path) + links (allowlist) --
def active_config_dir(snapshot=SNAPSHOT_DIR):
    """The root leg's snapshot (a link goes live without a checkout update), else the checkout."""
    if all(os.path.isfile(os.path.join(snapshot, f)) for f in (LINKS_FILE, REGISTRY_FILE)):
        return snapshot
    return CONFIG_DIR


def load_json(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def _bridges(links_doc):
    return (links_doc.get("bridges") or {}) if isinstance(links_doc, dict) else {}


def bridge_rows(links_doc, host):
    """#1266: {project: entry} of the bridged projects with a far end on ``host``."""
    out = {}
    for name, spec in _bridges(links_doc).items():
        far = (spec.get("hosts") or {}).get(host) if isinstance(spec, dict) else None
        if isinstance(far, dict) and far.get("account"):
            out[name] = {"name": name, "host": host, "account": far["account"],
                         "path": spec.get("path"), "overrides": ["no-git"]}
    return out


def bridge_home(links_doc, user, cwd, home, host=None):
    """#1266: (project, spec) of the bridge homed in this account + dir; #1293: on ``host``."""
    for name, spec in _bridges(links_doc).items():
        if isinstance(spec, dict) and spec.get("home") == host is not None \
                and resolve_project({name: spec}, user, cwd, home):
            return name, spec
    return None


def stream_rows(links_doc, host, key="streams"):
    """#1320: ``hosts.<host>.streams`` (a stream account); #1365: ``locals`` (trusted); never malformed."""
    hosts = links_doc.get("hosts") if isinstance(links_doc, dict) else None
    entry = hosts.get(host) if isinstance(hosts, dict) else None
    raw = entry.get(key) if isinstance(entry, dict) else None
    return {n: {"name": n, "host": host, "account": s["account"], "path": s["path"],
                "overrides": ["no-git"]} for n, s in (raw.items() if isinstance(raw, dict) else ())
            if isinstance(s, dict) and isinstance(s.get("path"), str) and PROJECT_RE.match(n)
            and isinstance(s.get("account"), str) and PROJECT_RE.match(s["account"])}


def inbound_meta(links_doc, host, sender):
    """#1330: the receiver's own verdict: a ``streams`` member (an external developer) is untrusted."""
    return dict({"from": sender}, **({"trust": "untrusted"} if sender in stream_rows(links_doc, host) else {}))


def host_projects(registry, host, links_doc=None):
    """{project: entry}: valid registry rows on ``host``, bridge far ends, streams and locals."""
    out = dict(stream_rows(links_doc, host, "locals"), **stream_rows(links_doc, host))
    out.update(bridge_rows(links_doc, host))
    for p in registry if isinstance(registry, list) else []:
        if not isinstance(p, dict) or p.get("host") != host:
            continue
        name, acct = p.get("name"), p.get("account")
        if (isinstance(name, str) and PROJECT_RE.match(name) and isinstance(acct, str)
                and PROJECT_RE.match(acct)):
            out[name] = p
    return out


def host_links(links_doc, host):
    """Set of frozenset({a, b}) project pairs linked on ``host``."""
    hosts = links_doc.get("hosts") if isinstance(links_doc, dict) else None
    entry = hosts.get(host) if isinstance(hosts, dict) else None
    raw = entry.get("links") if isinstance(entry, dict) else None
    pairs = set()
    for pair in raw if isinstance(raw, list) else []:
        if (isinstance(pair, list) and len(pair) == 2 and all(isinstance(x, str) for x in pair)
                and pair[0] != pair[1]):
            pairs.add(frozenset(pair))
    return pairs


def today(links_doc, host, name):
    """The name a renamed project has now (``hosts.<host>.former``: old to new, #1623)."""
    hosts = links_doc.get("hosts") if isinstance(links_doc, dict) else None
    entry = hosts.get(host) if isinstance(hosts, dict) else None
    former = entry.get("former") if isinstance(entry, dict) else None
    now = former.get(name) if isinstance(former, dict) and isinstance(name, str) else None
    return now if isinstance(now, str) else name


def topic_key(pair):
    return "|".join(sorted(pair))


def host_link_topics(links_doc, host):
    """#1270: {pair: topic}, a sibling of ``links`` (old code reads ``links`` as bare pairs)."""
    hosts = links_doc.get("hosts") if isinstance(links_doc, dict) else None
    entry = hosts.get(host) if isinstance(hosts, dict) else None
    raw = entry.get("topics") if isinstance(entry, dict) else None
    out = {}
    for pair in host_links(links_doc, host):
        topic = raw.get(topic_key(pair)) if isinstance(raw, dict) else None
        if isinstance(topic, str) and topic.strip():
            out[pair] = topic.strip()
    return out


def linked_to(pairs, project):
    return sorted(next(iter(p - {project})) for p in pairs if project in p)


def resolve_project(projects, user, cwd, home):
    """The project of THIS session: of ``user``'s projects, the longest path (``~`` = the
    account's home) that equals or contains ``cwd``; None when there is none."""
    best, best_len = None, -1
    real = os.path.realpath(cwd)
    for name, p in projects.items():
        if p.get("account") != user or not isinstance(p.get("path"), str):
            continue
        path = p["path"]
        if path.startswith("~"):
            path = home + path[1:]
        path = os.path.realpath(path)
        if (real == path or real.startswith(path + os.sep)) and len(path) > best_len:
            best, best_len = name, len(path)
    return best


def channel_armed(pid=None):
    """True when the parent claude (``sh -c 'exec python3 …'`` keeps it the parent) runs with
    ``--channels ... plugin:peer@airuleset``: only then are notifications channel events."""
    try:
        with open("/proc/%d/cmdline" % (pid or os.getppid()), "rb") as f:
            argv = f.read().decode("utf-8", "replace").split("\0")
    except OSError:
        return False
    after_flag = False
    for tok in argv:
        if tok.startswith("--channels="):
            after_flag, tok = True, tok.split("=", 1)[1]
        elif tok == "--channels":
            after_flag = True
            continue
        elif tok.startswith("-"):
            after_flag = False
        if after_flag and CHANNEL_ARG in tok.split(","):
            return True
    return False


# -- Socket helpers --
def peer_uid(sock):
    """uid of the process on the other end (Linux SO_PEERCRED: pid, uid, gid)."""
    raw = sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i"))
    return struct.unpack("3i", raw)[1]


def read_line(sock, deadline):
    """One line, bounded by ``MAX_WIRE`` bytes and ONE ``deadline`` (no slow-drip hold)."""
    buf = b""
    while b"\n" not in buf:
        left = deadline - time.monotonic()
        if left <= 0:
            raise TimeoutError("deadline")
        sock.settimeout(left)
        chunk = sock.recv(4096)
        if not chunk:
            break
        buf += chunk
        if len(buf) > MAX_WIRE:
            raise ValueError("message too large")
    return buf.split(b"\n", 1)[0].decode("utf-8")


def socket_name(project, pid):
    return "%s.%d.sock" % (project, pid)


def parse_socket_name(fname):
    """(project, pid) from ``<project>.<pid>.sock``, else None."""
    m = SOCK_NAME_RE.match(fname)
    return (m.group(1), int(m.group(2))) if m else None


def clean_text(text):
    return _CTRL_RE.sub("", text)


# #1330 review: the reasons a listener may report; its own words never reach this session
_REASONS = ("no project", "unsupported request", "unknown uid", "bad sender name", "sender",
            "wrong target", "no link", "unknown op", "empty text", "text over", "rate limit",
            "bad request", "refused by home", "home did not confirm, outcome unknown")


def remote_reason(err):
    """A remote listener's error as one fixed reason (a stream controls its own listener)."""
    return next((r for r in _REASONS if isinstance(err, str) and err.startswith(r)), "refused")


def _lstat(path):
    try:
        return os.lstat(path)
    except OSError:
        return None


def _user_uid(user):
    try:
        return pwd.getpwnam(user).pw_uid
    except KeyError:
        return None


# -- The peer node: config, listener, sender --
class Peer:
    def __init__(self, host, user, uid, cwd, home, project_arg=None,
                 sock_dir=SOCK_DIR, config_dir=None, log=None,
                 notify=None, clock=time.monotonic, armed=True):
        self.host, self.user, self.uid = host, user, uid
        self.sock_dir, self.config_dir = sock_dir, config_dir or active_config_dir()
        self.own_dir = os.path.join(sock_dir, user)
        self.log = log or Log(os.path.join(home, ".claude", "logs", "peer-channel.log"))
        self.notify = notify or (lambda text, meta: None)
        self.clock, self.armed, self.rate, self.rate_lock = clock, armed, {}, threading.Lock()
        self.slots, self.listen_lock = threading.BoundedSemaphore(MAX_CONNS), threading.Lock()
        self.home_of = None if project_arg else (user, cwd, home)     # where to look for the project again
        self.closed, self.said, self.unreadable = False, None, {}
        self.listener = self.sock_path = self.project = self.problem = None
        projects = self._projects()
        project_arg = today(self._links(), host, project_arg)
        if project_arg:
            p = projects.get(project_arg)
            if p is None or p.get("account") != user:
                self.problem = ("project %r is not a %s project of account %s"
                                % (project_arg, host, user))
            else:
                self.project = project_arg
        else:
            self.project = resolve_project(projects, user, cwd, home)
            if self.project is None:
                self.problem = "this session's directory is no registered %s project" % host
        self.log("start", project=self.project, user=user, cwd=cwd, host=host,
                 armed=armed, problem=self.problem)

    # -- config (re-read on every use, so a push applies without a restart) --
    def _projects(self):
        registry, links = self._read(REGISTRY_FILE), self._read(LINKS_FILE)
        return host_projects(registry, self.host, links) if registry and links else {}

    def _read(self, name):
        try:
            value = load_json(os.path.join(self.config_dir, name))
        except (OSError, ValueError) as e:
            if self.unreadable.get(name) != str(e):     # read again and again: the same trouble once
                self.unreadable[name] = str(e)
                self.log("config-error", file=name, error=str(e))
            return {}
        self.unreadable.pop(name, None)
        return value

    def _links(self):
        return self._read(LINKS_FILE)

    def _topics(self):
        return host_link_topics(self._links(), self.host)

    def instructions(self):
        """#1270: the fixed safety text + who this project may talk to and about what, told at
        every start; no declared link = the fixed text only. #1330: + the stream mark."""
        topics, links = self._topics(), self._links()
        others = linked_to(host_links(links, self.host), self.project) if self.project else []
        lines = ["%s: %s" % (o, topics[frozenset((self.project, o))]) for o in others
                 if frozenset((self.project, o)) in topics]
        if not lines:
            return INSTRUCTIONS
        streams = set(others) & set(stream_rows(links, self.host))
        return (INSTRUCTIONS + " " + SEND_RULE + " Message a linked project only about its topic:\n"
                + "\n".join(lines) + "\nMessage no other project, and do not send one "
                "project's work to another." + ("\n" + UNTRUSTED if streams else ""))

    def _pairs(self):
        return host_links(self._links(), self.host)

    def _account_of(self, project):
        return (self._projects().get(project) or {}).get("account")

    def _linked_uids(self):
        """uids of the accounts owning a project linked to this session's project, and this
        account's own (#1498: its program; ``handle_request`` still checks the project)."""
        projects = self._projects()
        return {_user_uid(projects[o]["account"]) for o in linked_to(self._pairs(), self.project)
                if o in projects} - {None} | {self.uid}

    # -- listener --------------------------------------------------------- #
    def _look_for_project(self):
        if self.project is None and self.home_of:
            self.project = resolve_project(self._projects(), *self.home_of)
            if self.project:
                self.problem = None
        return self.project

    def wait_for_link(self, done, every_s=LATE_LINK_S):
        """#1548: a project, or its first link, may be registered while its session runs."""
        while self.armed and self.listener is None and not done.wait(every_s):
            if (os.path.isdir(self.own_dir) and self._look_for_project()
                    and linked_to(self._pairs(), self.project)):
                self.start_listener()

    def _log_new(self, event, reason):
        """The looks of ``wait_for_link`` repeat: the same trouble is logged once."""
        if (event, reason) != self.said:
            self.said = (event, reason)
            self.log(event, project=self.project, reason=reason)

    def start_listener(self):
        with self.listen_lock:
            return not self.closed and self._start_listener()

    def _start_listener(self):
        if self._look_for_project() is None or self.listener is not None:
            return self.listener is not None
        if not self.armed:
            self.problem = ("session was not launched with --channels %s: inbound "
                            "messages could not be shown, so it does not listen" % CHANNEL_ARG)
            self._log_new("listen-skipped", "not armed")
            return False
        if not linked_to(self._pairs(), self.project):
            self._log_new("listen-skipped", "no link")
            return False
        st = _lstat(self.own_dir)
        if not (st and stat.S_ISDIR(st.st_mode) and st.st_uid == self.uid):
            self.problem = "own dir %s is missing (root leg not applied)" % self.own_dir
            self._log_new("listen-failed", self.problem)
            return False
        self._sweep_own_stale()
        path = os.path.join(self.own_dir, socket_name(self.project, os.getpid()))
        srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            if os.path.lexists(path):
                os.unlink(path)
            srv.bind(path)
            os.chmod(path, 0o666)
            srv.listen(16)
        except OSError as e:
            srv.close()
            self.problem = "cannot listen on %s: %s" % (path, e)
            self._log_new("listen-failed", self.problem)
            return False
        self.problem = None
        self.listener, self.sock_path = srv, path
        threading.Thread(target=self._accept_loop, args=(srv,), daemon=True).start()
        self.log("register", project=self.project, socket=path)
        return True

    def _sweep_own_stale(self):
        """Remove this account's sockets whose pid is gone (a crashed session)."""
        try:
            names = os.listdir(self.own_dir)
        except OSError as e:
            self.log("sweep-failed", error=str(e))
            return
        for fname in (f for f in names if parse_socket_name(f)):
            try:
                os.kill(parse_socket_name(fname)[1], 0)
            except ProcessLookupError:
                self._unlink(os.path.join(self.own_dir, fname), "stale-removed")
            except OSError:
                continue

    def _unlink(self, path, event):
        try:
            os.unlink(path)
            self.log(event, socket=path)
        except OSError as e:
            self.log(event + "-failed", socket=path, error=str(e))

    def close(self):
        with self.listen_lock:
            self.closed = True
            listener, self.listener = self.listener, None
        if listener is None:
            return
        listener.close()
        if self.sock_path:
            self._unlink(self.sock_path, "unregister")

    def _accept_loop(self, srv):
        while self.listener is srv:
            try:
                conn, _ = srv.accept()
            except OSError:
                return
            try:
                uid = peer_uid(conn)
            except OSError:
                conn.close()
                continue
            if uid not in self._linked_uids():
                self.log("refuse", project=self.project, uid=uid, reason="uid not linked")
                conn.close()
                continue
            if not self.slots.acquire(blocking=False):
                self.log("refuse", project=self.project, uid=uid, reason="too many connections")
                conn.close()
                continue
            threading.Thread(target=self._serve_conn, args=(conn, uid), daemon=True).start()

    def _serve_conn(self, conn, uid):
        try:
            with conn:
                deadline = time.monotonic() + IO_TIMEOUT_S
                try:
                    reply = self.handle_request(json.loads(read_line(conn, deadline)), uid)
                except (OSError, ValueError, UnicodeDecodeError, RecursionError) as e:
                    self.log("refuse", project=self.project, uid=uid,
                             reason="bad request: %s" % e.__class__.__name__)
                    reply = {"ok": False, "error": "bad request"}
                try:
                    conn.settimeout(max(0.1, deadline - time.monotonic()))
                    conn.sendall((json.dumps(reply) + "\n").encode("utf-8"))
                except OSError as e:
                    self.log("reply-failed", project=self.project, error=str(e))
        finally:
            self.slots.release()

    def handle_request(self, req, uid):
        """Authenticate + authorise one inbound request from kernel-verified ``uid``.
        Returns the reply dict; delivers a ``msg`` as a channel event."""
        def refuse(reason, **extra):
            self.log("refuse", project=self.project, uid=uid, reason=reason, **extra)
            return {"ok": False, "error": reason}

        if self.project is None:
            return refuse("no project")
        if not isinstance(req, dict) or req.get("v") != 1:
            return refuse("unsupported request")
        op, sender = req.get("op"), req.get("from")
        try:
            sender_user = pwd.getpwuid(uid).pw_name
        except KeyError:
            return refuse("unknown uid")
        if not isinstance(sender, str) or not PROJECT_RE.match(sender):
            return refuse("bad sender name", sender_user=sender_user)
        if self._account_of(sender) != sender_user:
            return refuse("sender %s is not a %s project of %s" % (sender, self.host, sender_user),
                          sender=sender, sender_user=sender_user)
        if req.get("to") != self.project:
            return refuse("wrong target", sender=sender, target=str(req.get("to"))[:80])
        links = self._links()     # one read: the link check and the trust verdict agree
        own = sender == self.project and uid == self.uid      # #1498: this project's program
        if not own and frozenset((sender, self.project)) not in host_links(links, self.host):
            return refuse("no link %s<->%s" % (sender, self.project), sender=sender)
        if op == "ping":
            return {"ok": True, "project": self.project}
        if op != "msg":
            return refuse("unknown op", sender=sender)
        text = req.get("text")
        if not isinstance(text, str) or not text.strip():
            return refuse("empty text", sender=sender)
        if len(text) > MAX_TEXT:
            return refuse("text over %d chars" % MAX_TEXT, sender=sender)
        with self.rate_lock:
            now = self.clock()
            q = self.rate.setdefault(sender, deque())
            while q and now - q[0] > RATE_WINDOW_S:
                q.popleft()
            limited = len(q) >= RATE_MAX
            if not limited:
                q.append(now)
        if limited:
            return refuse("rate limit (%d per %ds)" % (RATE_MAX, RATE_WINDOW_S), sender=sender)
        text, meta = clean_text(text), inbound_meta(links, self.host, sender)
        verdict = self.notify(text, meta)     # a bridge far end answers the home's verdict (#1406)
        if verdict not in (None, True):
            return refuse(verdict if isinstance(verdict, str) else "refused by home", sender=sender)
        self.log("deliver", project=self.project, sender=sender, sender_user=sender_user,
                 chars=len(text), trust=meta.get("trust", "linked"), preview=text[:200])
        return {"ok": True}

    # -- sender ----------------------------------------------------------- #
    def _target_sockets(self, project, want_uid, account):
        """Sockets of ``project`` in the TARGET account's own subdir that it owns (a symlink
        or a planted file is skipped before any connect)."""
        tdir = os.path.join(self.sock_dir, account)
        try:
            st = os.lstat(tdir)
            if not stat.S_ISDIR(st.st_mode) or st.st_uid != want_uid:
                self.log("refuse", project=self.project, dir=tdir, reason="target dir not owned")
                return []
            names = sorted(os.listdir(tdir))
        except OSError as e:
            self.log("list-failed", dir=tdir, error=str(e))
            return []
        paths = [os.path.join(tdir, f) for f in names if (parse_socket_name(f) or ("",))[0] == project]
        return [p for p in paths if (st := _lstat(p)) and stat.S_ISSOCK(st.st_mode) and st.st_uid == want_uid]

    def _call(self, path, want_uid, req, deadline):
        """One request to one listener; a listener uid other than the target's is refused first."""
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            s.settimeout(max(0.1, min(IO_TIMEOUT_S, deadline - time.monotonic())))
            s.connect(path)
            got = peer_uid(s)
            if got != want_uid:
                self.log("refuse", project=self.project, socket=path,
                         reason="listener uid %d is not the target account %d" % (got, want_uid))
                return {"ok": False, "error": "impostor socket"}
            s.sendall((json.dumps(req) + "\n").encode("utf-8"))
            reply = json.loads(read_line(s, min(deadline, time.monotonic() + IO_TIMEOUT_S))
                               or "{}")
            if not isinstance(reply, dict):
                return {"ok": False, "error": "bad reply"}
            return {"ok": reply.get("ok") is True, "error": remote_reason(reply.get("error"))}
        except (OSError, ValueError, UnicodeDecodeError, RecursionError) as e:
            return {"ok": False, "error": "unreachable (%s)" % e.__class__.__name__}
        finally:
            s.close()

    def _calls(self, project, req):
        """``req`` to every live session of ``project``, under ONE overall budget."""
        account = self._account_of(project)
        want = _user_uid(account) if account else None
        if want is None:
            return []
        deadline = time.monotonic() + SEND_BUDGET_S
        results = []
        for path in self._target_sockets(project, want, account):
            if time.monotonic() >= deadline:
                results.append({"ok": False, "error": "budget exhausted"})
                break
            results.append(self._call(path, want, req, deadline))
        return results

    def _check_target(self, to, own=False):
        if self.project is None:
            return self.problem or "no project"
        if not isinstance(to, str) or not PROJECT_RE.match(to):
            return "bad project name"
        if not (own and to == self.project) and frozenset((self.project, to)) not in self._pairs():
            return "%s is not linked with %s (peer-links.json)" % (to, self.project)
        account = self._account_of(to)
        if account is None or _user_uid(account) is None:
            return "%s has no account on %s" % (to, self.host)
        return None

    def send(self, to, text, own=False):
        """``own`` (#1498, programs only) lets ``to`` be this very project."""
        self.start_listener()  # lazy retry: a transient root-leg re-apply at start
        asked, to = to, today(self._links(), self.host, to)
        ok, said = self._send(to, text, own)
        return ok, said if to == asked else "%s is called %s now: %s" % (asked, to, said)

    def _send(self, to, text, own):
        err = self._check_target(to, own)
        if err is None and (not isinstance(text, str) or not text.strip()):
            err = "empty text"
        if err is None and len(text) > MAX_TEXT:
            err = "text over %d chars" % MAX_TEXT
        if err:
            self.log("send-refused", project=self.project, target=str(to)[:80], reason=err)
            return False, err
        results = self._calls(to, {"v": 1, "op": "msg", "from": self.project, "to": to,
                                   "text": text})
        ok = sum(1 for r in results if r.get("ok"))
        errors = sorted({str(r.get("error", "?"))[:120] for r in results if not r.get("ok")})
        self.log("send", project=self.project, target=to, delivered=ok,
                 attempted=len(results), errors=errors, chars=len(text), preview=text[:200])
        if ok:
            return True, "delivered to %d %s session(s)" % (ok, to)
        return False, NO_SESSION.format(p=to) if not results else "not delivered: " + "; ".join(errors)

    def list_peers(self):
        self.start_listener()
        if self.project is None:
            return False, self.problem or "no project"
        lines = []
        topics = self._topics()
        for other in linked_to(self._pairs(), self.project):
            if self._check_target(other):
                lines.append("%s: no account on %s" % (other, self.host))
                continue
            live = sum(1 for r in self._calls(other, {"v": 1, "op": "ping",
                                                      "from": self.project, "to": other})
                       if r.get("ok"))
            topic = topics.get(frozenset((self.project, other)))
            lines.append("%s: %s%s" % (other, "live (%d)" % live if live else "offline",
                                       " — " + topic if topic else ""))
        if self.problem:
            lines.append("note: %s" % self.problem)
        self.log("peers", project=self.project, result=lines)
        return True, ("\n".join(lines) if lines
                      else "no related projects linked to %s" % self.project)


# -- Bridge (#1266): a session on one box <-> an ordinary Peer on another, over ssh --
def run_bridge(peer, inp=None, out=None, silence_s=BRIDGE_SILENCE_S, abort=None, ack_s=BRIDGE_ACK_S,
               hello_s=BRIDGE_HELLO_S):
    """The far end: ``msg``/``reply`` lines out, ``send``/``peers``/``hb`` lines in. Stdin EOF
    (session ended) or silence (home or network died, no EOF) closes the socket, or a
    sender would read "delivered" for a lost message. Rc 1 = cannot listen, home retries.
    #1406: after the home's ``hello`` a ``msg`` is delivered only once its ``ack`` says so."""
    out, lock, alock = out or sys.stdout, threading.Lock(), threading.Lock()
    seen, done, acks, state = [time.monotonic()], threading.Event(), {}, {"n": 0}
    hello = threading.Event()     # the listener runs before stdin is read: early msgs wait for it

    def stop_on_silence():
        while not done.wait(min(silence_s / 4, 5.0)):
            if time.monotonic() - seen[0] > silence_s:
                peer.log("bridge-silent", project=peer.project)
                peer.close()
                (abort or (lambda: os._exit(1)))()
                return

    def emit(obj):
        with lock:
            out.write(json.dumps(obj) + "\n")
            out.flush()

    def notify(text, meta):
        hello.wait(max(0.0, seen[1] + hello_s - time.monotonic()))
        with alock:
            state["n"] += 1
            n, slot = state["n"], ([threading.Event(), None] if hello.is_set() else None)
            if slot:
                acks[n] = slot
        emit({"t": "msg", "id": n, "text": text, "meta": meta})
        if slot is None:      # an old home sends no ack: today's behaviour
            return None
        try:
            ok = slot[0].wait(ack_s) and slot[1] is not None
            return slot[1] if ok else "home did not confirm, outcome unknown"
        finally:
            acks.pop(n, None)

    peer.notify = notify
    seen.append(time.monotonic())     # seen[1]: when the listener opened
    if not peer.start_listener():
        peer.log("bridge-refused", project=peer.project, reason=peer.problem)
        return 1
    threading.Thread(target=stop_on_silence, daemon=True).start()
    try:
        for line in inp or sys.stdin:
            seen[0] = time.monotonic()
            try:
                req = json.loads(line)
            except (ValueError, RecursionError):
                peer.log("bad-bridge-line", chars=len(line))
                continue
            if not isinstance(req, dict) or req.get("op") == "hb":
                continue
            if req.get("op") == "hello":
                if req.get("ack") == 1:
                    hello.set()
                continue
            if req.get("op") == "ack":
                slot = acks.get(req.get("id")) if isinstance(req.get("id"), int) else None
                if slot:
                    slot[1] = req.get("ok") is True
                    slot[0].set()
                continue
            ok, text = (peer.send(req.get("to"), req.get("text")) if req.get("op") == "send"
                        else peer.list_peers())
            emit({"t": "reply", "id": req.get("id"), "ok": ok, "text": text})
    finally:
        done.set()
    return 0


class McpServer:
    def __init__(self, peer, out=None):
        self.peer = peer
        self.out = out or sys.stdout
        self.lock = threading.Lock()
        self.ready = False
        self.pending = []
        peer.notify = self.channel_event

    def _write_locked(self, obj):
        self.out.write(json.dumps(obj) + "\n")
        self.out.flush()

    def write(self, obj):
        with self.lock:
            self._write_locked(obj)

    def channel_event(self, text, meta):
        # #1503: the transcript shows only the content, so it names who writes to whom; the
        # receiver builds the line from its own verified sender, never from the text
        sender = (meta or {}).get("from")
        if sender:
            mark = (" (untrusted)" if meta.get("trust") == "untrusted"
                    else " (program)" if sender == self.peer.project else "")     # #1498
            # a later line is indented, so it can never pose as another sender's line
            text = "%s%s → %s: %s" % (sender, mark, self.peer.project, text.replace("\n", "\n  "))
        msg = {"jsonrpc": "2.0", "method": "notifications/claude/channel",
               "params": {"content": text, "meta": meta}}
        with self.lock:
            if self.ready:
                self._write_locked(msg)
            else:
                self.pending = (self.pending + [msg])[-PENDING_MAX:]

    def handle(self, msg):
        if not isinstance(msg, dict):
            return
        mid, method = msg.get("id"), msg.get("method")
        if method == "notifications/initialized":
            with self.lock:
                self.ready = True
                for m in self.pending:
                    self._write_locked(m)
                self.pending = []
            return
        if mid is None:
            return
        if method == "initialize":
            asked = (msg.get("params") or {}).get("protocolVersion")
            self.write({"jsonrpc": "2.0", "id": mid, "result": {
                "protocolVersion": asked if asked in PROTOCOLS else DEFAULT_PROTOCOL,
                "capabilities": {"tools": {}, "experimental": {"claude/channel": {}}},
                "serverInfo": {"name": "peer", "version": "1"},
                "instructions": self.peer.instructions()}})
        elif method == "ping":
            self.write({"jsonrpc": "2.0", "id": mid, "result": {}})
        elif method == "tools/list":
            self.write({"jsonrpc": "2.0", "id": mid, "result": {"tools": TOOLS}})
        elif method == "tools/call":
            params = msg.get("params") or {}
            args = params.get("arguments") or {}
            if params.get("name") == "peers":
                ok, text = self.peer.list_peers()
            elif params.get("name") == "peer_send" and isinstance(args, dict):
                text = send_refusal(args.get("text"))  # #1415: an ack or FYI never leaves
                if text:
                    ok = False
                    self.peer.log("send-refused", target=str(args.get("to"))[:80], reason=text)
                else:
                    ok, text = self.peer.send(args.get("to"), args.get("text"))
            else:
                ok, text = False, "unknown tool"
            self.write({"jsonrpc": "2.0", "id": mid, "result": {
                "content": [{"type": "text", "text": text}], "isError": not ok}})
        else:
            # server/discover (the "modern" era probe) lands here: a legacy answer
            # keeps the connection on the era that carries unsolicited notifications.
            self.write({"jsonrpc": "2.0", "id": mid,
                        "error": {"code": -32601, "message": "method not found"}})

    def run(self, inp=None):
        for line in inp or sys.stdin:
            try:
                msg = json.loads(line)
            except (ValueError, RecursionError):
                self.peer.log("bad-jsonrpc", chars=len(line))
                continue
            self.handle(msg)


def _exit_on_signal(signum, _frame):
    raise SystemExit(128 + signum)


def stdin_text():
    """The report of a ``send``: one broken byte or a closed stdin must not lose it to a traceback."""
    return sys.stdin.buffer.read().decode("utf-8", "replace").strip() if sys.stdin else ""


def program_send(peer, to, text):
    """#1498: a timer or script of this account reports to the session that can act, the own
    project's included. Rc 0 only when a live session took it, so the caller can go on to
    the next receiver. The chat filter of ``peer_send`` (#1415) is for sessions only."""
    ok, out = peer.send(to, text and PROGRAM_PREFIX % peer.project + text, own=True)
    home = (_bridges(peer._links()).get(peer.project) or {}).get("home")
    if not ok and home and FLEET_HOST.get(home, home) == peer.host:
        out = ("not delivered: send reaches only sessions on this box, and %s joins the channel over a "
               "bridge, so %s may still have a live session" % (peer.project, to))
    try:
        print(out, file=sys.stderr, flush=True)     # never stdout: its failed flush at exit is rc 120
    except OSError as e:
        peer.log("outcome-unprinted", project=peer.project, error=str(e))
    return 0 if ok else 1


def main(argv=None):
    ap = argparse.ArgumentParser(description="peer channel MCP server (#1266)")
    ap.add_argument("mode", nargs="?", default="serve", choices=["serve", "bridge", "send"])
    ap.add_argument("--project", help="claim a project of this account instead of the cwd's")
    ap.add_argument("--to", help="send: the project whose live session gets the text on stdin")
    a = ap.parse_args(argv)
    if a.mode == "send" and not (a.project and a.to):
        ap.error("send needs --project and --to, the text on stdin")
    signal.signal(signal.SIGTERM, _exit_on_signal)   # so `finally` unlinks the socket
    signal.signal(signal.SIGHUP, _exit_on_signal)
    pw, host = pwd.getpwuid(os.getuid()), socket.gethostname().split(".")[0]
    home_end = None
    if a.mode == "serve":
        try:
            links = load_json(os.path.join(active_config_dir(), LINKS_FILE))
            home_end = bridge_home(links, pw.pw_name, os.getcwd(), pw.pw_dir, host)
        except (OSError, ValueError) as e:
            sys.stderr.write("peer-channel: links unreadable: %s\n" % e)
    if home_end:
        from peer_home import home_peer     # home sessions only; the far end has no such file
        peer = home_peer(home_end, Peer(FLEET_HOST.get(host, host), pw.pw_name, os.getuid(), os.getcwd(), pw.pw_dir,
                                        armed=channel_armed()), channel_armed(), pw.pw_dir)
    else:
        peer = Peer(FLEET_HOST.get(host, host), pw.pw_name, os.getuid(), os.getcwd(), pw.pw_dir, project_arg=a.project,
                    armed=a.mode == "bridge" or (a.mode == "serve" and channel_armed()))
    if a.mode == "send":
        return program_send(peer, a.to, stdin_text())
    if a.mode == "bridge":
        try:
            return run_bridge(peer)
        finally:
            peer.close()
            peer.log("stop", project=peer.project)
    server, done = McpServer(peer), threading.Event()
    peer.start_listener()
    if isinstance(peer, Peer):
        threading.Thread(target=peer.wait_for_link, args=(done,), daemon=True).start()
    try:
        server.run()
    finally:
        done.set()
        peer.close()
        peer.log("stop", project=peer.project)
    return 0


if __name__ == "__main__":
    sys.exit(main())
