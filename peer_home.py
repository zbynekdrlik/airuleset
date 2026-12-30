"""The bridge HOME end (#1266/#1293/#1320, split out of peer_channel.py for #1406).

Only a session whose project is a bridge home imports this module (``peer_channel.main``,
serve mode). The far end of a bridge runs the root-owned copy of ``peer_channel.py`` +
``peer_policy.py`` alone, so nothing there may import this file.
"""
import contextlib
import json
import os
import subprocess
import threading
import time

import peer_channel as pc


class BridgeHome:
    """The home end: ``Peer``'s surface for ``McpServer``, one ssh child per box; unarmed, no
    bridge (Claude Code would drop the events, a sender would read "delivered"). #1320: a
    home that is also a local project keeps its local ``Peer`` in ``local``."""

    def __init__(self, project, spec, home, armed, log=None, spawn=subprocess.Popen,
                 retry_s=pc.BRIDGE_RETRY_S, beat_s=pc.BRIDGE_BEAT_S, local=None):
        self.project, self.armed, self.hosts = project, armed, spec.get("hosts") or {}
        self.log = log or pc.Log(os.path.join(home, ".claude", "logs", "peer-channel.log"))
        self.notify, self.local = (lambda text, meta: None), local
        if local is not None:
            local.notify = lambda text, meta: self.notify(text, meta)
        self.spawn, self.retry_s, self.beat_s = spawn, retry_s, beat_s
        self.lock, self.write_lock, self.stop = threading.Lock(), threading.Lock(), threading.Event()
        self.children, self.waiting, self.next_id, self.closed = {}, {}, 0, False
        self.log("start", project=project, armed=armed, bridge=sorted(self.hosts))

    def instructions(self):
        """Who may write here, per box, so the session starts knowing its links."""
        try:
            links = pc.load_json(os.path.join(pc.active_config_dir(), pc.LINKS_FILE))
        except (OSError, ValueError):
            return pc.INSTRUCTIONS
        lines = []
        if self.local is not None:
            topics = self.local._topics()
            lines += ["%s (%s): %s" % (o, self.local.host, topics.get(frozenset((self.project, o)), "-"))
                      for o in pc.linked_to(self.local._pairs(), self.project)]
        streams = self.local is not None and bool(set(pc.linked_to(self.local._pairs(), self.project))
                                                   & set(pc.stream_rows(self.local._links(), self.local.host)))
        for host in sorted(self.hosts):
            topics, others = pc.host_link_topics(links, host), pc.linked_to(pc.host_links(links, host), self.project)
            lines += ["%s (%s): %s" % (o, host, topics.get(frozenset((self.project, o)), "-")) for o in others]
            streams = streams or bool(set(others) & set(pc.stream_rows(links, host)))
        return pc.INSTRUCTIONS + (" " + pc.SEND_RULE if lines else "") + ("\nLinked projects at session start; call peers for the current list:\n" + "\n".join(lines) + "\nDo not send "
                               "one project's work to another." if lines else "") + ("\n" + pc.UNTRUSTED if streams else "")

    def start_listener(self):
        if self.local is not None:
            self.local.start_listener()
        if not self.armed:
            self.log("listen-skipped", project=self.project, reason="not armed")
            return False
        for host in self.hosts:
            threading.Thread(target=self._run, args=(host,), daemon=True).start()
        threading.Thread(target=self._beat, daemon=True).start()
        return True

    def _beat(self):
        while not self.stop.wait(self.beat_s):
            with self.lock:
                children = list(self.children.values())
            for child in children:
                self._write(child, {"op": "hb"})

    def _write(self, child, obj):
        try:
            with self.write_lock:
                child.stdin.write(json.dumps(obj) + "\n")
                child.stdin.flush()
            return True
        except (OSError, ValueError):
            return False

    def _argv(self, far):
        script = "%s/peer_channel.py" % far["path"].replace("~", "$HOME", 1)
        return ["ssh", "-i", os.path.expanduser(far["identity"]), "-T",
                "-o", "BatchMode=yes", "-o", "ConnectTimeout=15",
                "-o", "ServerAliveInterval=30", "-o", "ServerAliveCountMax=3",
                far["ssh"], 'exec python3 -I "%s" bridge --project %s' % (script, self.project)]

    def _run(self, host):
        pause = self.retry_s
        while not self.closed:
            began = time.monotonic()
            try:
                self._session(host)
            except Exception as e:     # noqa: BLE001 -- a bad line never ends the reconnects
                self.log("bridge-failed", host=host, error=repr(e))
            self._drop_waiters()
            if time.monotonic() - began >= pc.BRIDGE_STABLE_S:
                pause = self.retry_s
            if self.stop.wait(pause):
                return
            pause = min(pause * 2, pc.BRIDGE_RETRY_MAX_S)

    def _session(self, host):
        child = self.spawn(self._argv(self.hosts[host]), stdin=subprocess.PIPE,
                           stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                           text=True, encoding="utf-8", errors="replace", bufsize=1)
        with self.lock:
            self.children[host] = child
        self._write(child, {"op": "hello", "ack": 1})     # #1406: this home answers each msg
        self.log("bridge-up", host=host)
        try:
            self._read(child, host)
        finally:
            with self.lock:
                self.children.pop(host, None)
            child.terminate()
            child.wait()
            for pipe in (child.stdin, child.stdout):
                with contextlib.suppress(OSError):          # what was not written is lost with the bridge
                    pipe.close()
            self.log("bridge-down", host=host, rc=child.returncode)

    def _drop_waiters(self):
        for slot in list(self.waiting.values()):
            slot[1] = {"ok": False, "text": "bridge dropped, outcome unknown"}
            slot[0].set()

    def _deliver(self, host, msg):
        """The far end is a root-owned copy, still only ``from`` of a linked project
        and a capped text reach the session that holds fleet authority."""
        sender = (msg.get("meta") or {}).get("from") if isinstance(msg.get("meta"), dict) else None
        text, links = msg.get("text"), pc.load_json(os.path.join(pc.active_config_dir(), pc.LINKS_FILE))
        linked = pc.linked_to(pc.host_links(links, host), self.project)
        if sender not in linked or not isinstance(text, str) or len(text) > pc.MAX_TEXT:
            self.log("refuse", project=self.project, host=host, reason="bad bridge message")
            return False
        meta = pc.inbound_meta(links, host, sender)     # #1330: never the far end's own meta
        self.notify(pc.clean_text(text), meta)
        self.log("deliver", project=self.project, host=host, sender=sender, chars=len(text),
                 trust=meta.get("trust", "linked"))
        return True

    def _read(self, child, host):
        for line in child.stdout:
            try:
                msg = json.loads(line)
            except (ValueError, RecursionError):
                self.log("bad-bridge-line", chars=len(line))
                continue
            if not isinstance(msg, dict):
                continue
            if msg.get("t") == "msg":
                try:
                    ok = self._deliver(host, msg)
                except Exception as e:     # noqa: BLE001 -- one bad message never ends the bridge
                    self.log("deliver-failed", project=self.project, host=host, error=repr(e))
                    ok = False
                if isinstance(msg.get("id"), int):    # a writer thread: the reader never blocks
                    threading.Thread(target=self._write, daemon=True,
                                     args=(child, {"op": "ack", "id": msg["id"], "ok": ok})).start()
            elif msg.get("t") == "reply":
                slot = self.waiting.get(msg.get("id")) if isinstance(msg.get("id"), int) else None
                if slot:
                    slot[1] = msg
                    slot[0].set()

    def _call(self, host, req):
        with self.lock:
            child = self.children.get(host)
            self.next_id += 1
            req = dict(req, id=self.next_id)
        if child is None:
            return False, "bridge to %s is down" % host
        slot = [threading.Event(), None]
        self.waiting[req["id"]] = slot
        try:
            if not self._write(child, req):
                return False, "bridge to %s failed" % host
            if not slot[0].wait(pc.SEND_BUDGET_S + pc.IO_TIMEOUT_S):
                return False, "no answer from %s, outcome unknown" % host
            return bool(slot[1].get("ok")), str(slot[1].get("text"))
        finally:
            self.waiting.pop(req["id"], None)

    def _hosts_of(self, to):
        """#1501: the boxes where ``to`` is linked, so the answer is that box's own and
        never another's "not linked"; every box when no link is known here."""
        try:
            links = pc.load_json(os.path.join(pc.active_config_dir(), pc.LINKS_FILE))
        except (OSError, ValueError):
            links = {}
        return [h for h in sorted(self.hosts)
                if pc.today(links, h, to) in pc.linked_to(pc.host_links(links, h), self.project)] or sorted(self.hosts)

    def send(self, to, text):
        mine = self.local
        if mine is not None and pc.today(mine._links(), mine.host, to) in pc.linked_to(mine._pairs(), self.project):
            return mine.send(to, text)
        if not self.armed:
            return False, pc.NOT_ARMED
        results = [self._call(h, {"op": "send", "to": to, "text": text}) for h in self._hosts_of(to)]
        return next((r for r in results if r[0]), results[-1] if results else (False, "no bridge"))

    def list_peers(self):
        mine = [(self.local.host, self.local.list_peers())] if self.local is not None else []
        if not self.armed:
            return mine[0][1] if mine else (False, pc.NOT_ARMED)
        results = mine + [(h, self._call(h, {"op": "peers"})) for h in sorted(self.hosts)]
        return (any(r[0] for _, r in results), "\n".join("%s:\n%s" % (h, r[1]) for h, r in results))

    def close(self):
        if self.local is not None:
            self.local.close()
        self.closed = True
        self.stop.set()
        with self.lock:
            children = list(self.children.values())
        for child in children:
            child.terminate()


def home_peer(home_end, local, armed, home, **kw):
    """#1320: the bridge home end, keeping the session's own linked local ``Peer`` (devbridge)."""
    keep = local.project == home_end[0] and pc.linked_to(local._pairs(), local.project)
    return BridgeHome(home_end[0], home_end[1], home, armed, local=local if keep else None, **kw)


# -- MCP stdio server (JSON-RPC 2.0, one message per line) --
