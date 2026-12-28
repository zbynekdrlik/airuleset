"""File-drop HTTP server — serves FILEDROP_DIR/<token>/<name> over the LAN.

Read-only (GET/HEAD). No directory listing. The per-file unguessable token in
the path IS the authorization. Path-traversal safe. stdlib only.

The matching client is share.py (copies files in + returns URLs). The server only
READS, so its systemd unit runs with ProtectHome=read-only and no write paths.
"""
import hashlib
import mimetypes
import os
import re
import sys
import time
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlparse

from . import FILEDROP_DIR, PORT, PRUNE_AGE_S, PUBLIC_DIR, host_ip
from .one_request import OneRequest

# token = secrets.token_urlsafe(>=16) -> url-safe base64 alphabet only.
_TOKEN_RE = re.compile(r"\A[A-Za-z0-9_-]{16,128}\Z")
# Name alphabet deliberately matches share.safe_name's OUTPUT exactly — including
# an all-symbol name that sanitizes to "_" (e.g. "!!!" -> "_"). Do NOT tighten to
# require an alphanumeric: that would 404 a legitimately shared file. "." and ".."
# can never reach this regex as a valid name anyway — safe_resolve filters "."/""
# segments (so a "." name fails the 2-segment count) and rejects any "../.." first.
_NAME_RE = re.compile(r"\A[A-Za-z0-9._-]{1,128}\Z")

# #825: mimetypes.guess_type() never includes a charset, so a browser
# receiving e.g. "text/markdown" with no charset falls back to Windows-1252
# and UTF-8 Slovak diacritics (žčšťýáíéúäô) render as mojibake — the file
# on disk is correct, only the header lies about its encoding. Every
# text/* MIME type gets "; charset=utf-8" appended, plus the two common
# non-"text/"-prefixed textual types the ticket names explicitly (JSON is
# never text/*; JS is application/javascript on some mimetypes DBs, though
# this repo's runtime already resolves .js to text/javascript). A BINARY
# type (image/*, audio/*, application/pdf, application/zip, ...) is left
# untouched — a charset on a binary payload is meaningless and would be an
# unforced, unrequested behavior change outside this bug's scope.
_EXTRA_TEXTLIKE_TYPES = ("application/json", "application/javascript")

# #1238: the token-free proof that a public `/s/` route reaches THIS server (the
# ingress routes it to the `/s/` origin, under the lane's `/healthz` Access
# bypass); `share` requires 204 + this header carrying its own instance id.
SHARE_ROUTE_PROBE_PATH = "/healthz/s"
FILEDROP_ID_HEADER = "X-Airuleset-Filedrop-Id"


def instance_id(port):
    """This account's filedrop on this box, as an opaque id (the port alone
    collides across boxes: 8788 serves on several). `share` computes the same
    value in-process and compares it with the route probe's answer."""
    who = "%s/%d/%d" % (os.uname().nodename, os.getuid(), int(port))
    return hashlib.sha256(who.encode()).hexdigest()[:16]


def _with_charset_if_textual(ctype):
    """Append '; charset=utf-8' to a text/* (or JSON/JS) MIME type. Passes
    a binary type, or a falsy ctype, through unchanged."""
    if not ctype:
        return ctype
    if ctype.startswith("text/") or ctype in _EXTRA_TEXTLIKE_TYPES:
        return ctype + "; charset=utf-8"
    return ctype


def safe_resolve(raw_path, base_dir):
    """Map a request path to a real file under base_dir, or None if unsafe.

    Pure function (no I/O beyond the final containment/exists check) so it is
    unit-testable in isolation. Accepts ONLY '/<token>/<name>' where token and
    name match the strict alphabets above; rejects anything with '..', the wrong
    segment count, bad characters, or a resolved path that escapes base_dir."""
    decoded = unquote(urlparse(raw_path).path)
    raw_segments = decoded.split("/")
    if ".." in raw_segments:
        return None
    parts = [p for p in raw_segments if p not in ("", ".")]
    # #1114: the account's PUBLIC drop lane fronts this SAME filedrop service under
    # a `/s/` path prefix (cloudflared passes the full request path through, split
    # by an ingress `path: ^/s/` rule). Strip a leading `s` segment so
    # `/s/<token>/<name>` resolves identically to `/<token>/<name>` — everything
    # below (strict token/name alphabets, containment, is_file) is unchanged, so
    # `/s/` alone and any traversal still 404.
    if len(parts) > 2 and parts[0] == "s":
        parts = parts[1:]
    base = Path(base_dir).resolve()
    if len(parts) == 3 and parts[0] == PUBLIC_DIR:      # #1617: no login in front of it, so only its own folder
        parts, base = parts[1:], base / PUBLIC_DIR
    if len(parts) != 2:
        return None
    token, name = parts
    if not _TOKEN_RE.match(token) or not _NAME_RE.match(name):
        return None
    candidate = (base / token / name).resolve()
    try:
        candidate.relative_to(base)          # containment: must stay under base
    except ValueError:
        return None
    if not candidate.is_file():
        return None
    if base.name == PUBLIC_DIR and time.time() - candidate.parent.stat().st_mtime > PRUNE_AGE_S:
        return None                         # `prune` runs only when something else is shared
    return candidate


def byte_range(header, size):
    """`(first, last)` of a `Range` header for one part of a file of `size` bytes, None for the
    whole file (no header, several parts, nothing readable), False when no such part exists."""
    m = re.fullmatch(r"bytes=(\d{0,18})-(\d{0,18})", (header or "").strip())
    if not m or not any(m.groups()):
        return None
    first, last = m.groups()
    if not first:                                       # the last N bytes
        return (max(0, size - int(last)), size - 1) if int(last) and size else False
    if last and int(last) < int(first):
        return None
    return (int(first), min(int(last or size), size - 1)) if int(first) < size else False


class Handler(OneRequest):
    server_version = "filedrop/0.1"
    timeout = 30                              # slow-loris guard (socket read timeout)

    def log_message(self, fmt, *args):
        sys.stderr.write("filedrop %s - %s\n" %
                         (self.address_string(), fmt % args))

    @property
    def _base_dir(self):
        return getattr(self.server, "base_dir", FILEDROP_DIR)

    def _deny(self, code, msg):
        body = msg.encode()
        self.send_response(code)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _serve(self, head):
        path = urlparse(self.path).path
        if path == "/favicon.ico":
            # Browsers auto-request this on every page open; answer 204 so the
            # user's console stays clean (browser-console-zero-errors) instead of
            # logging a 404 every time they open a shared file.
            self.send_response(204)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if path == SHARE_ROUTE_PROBE_PATH:          # #1238 /s/ route proof
            self.send_response(204)
            self.send_header(FILEDROP_ID_HEADER, instance_id(self.server.server_address[1]))
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if path in ("/", ""):
            return self._deny(404, "file-drop: provide a file link (/<token>/<name>)")
        target = safe_resolve(self.path, self._base_dir)
        if target is None:
            return self._deny(404, "not found")
        try:
            size = target.stat().st_size
            f = target.open("rb")
        except OSError:
            return self._deny(404, "not found")
        try:
            ctype, _enc = mimetypes.guess_type(str(target))
            ctype = _with_charset_if_textual(ctype) or "application/octet-stream"
            # A video player asks for parts and may refuse a file it gets only whole (#1617).
            # Nothing here has a validator, so `If-Range` can only mean the whole file.
            part = None if self.headers.get("If-Range") else byte_range(self.headers.get("Range"), size)
            first, last = part or (0, size - 1)
            left = 0 if part is False else last + 1 - first
            self.send_response(416 if part is False else 206 if part else 200)
            if part is not None:
                self.send_header("Content-Range", f"bytes {f'{first}-{last}' if part else '*'}/{size}")
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(left))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Disposition",
                             f'inline; filename="{target.name}"')
            self.send_header("Cache-Control", "private, max-age=3600")
            self.end_headers()
            if not head:
                try:
                    f.seek(first)
                    while left > 0 and (chunk := f.read(min(left, 1 << 16))):   # never the whole file in RAM
                        self.wfile.write(chunk)
                        left -= len(chunk)
                    if left > 0:                        # the file got shorter meanwhile
                        self.close_connection = True
                except (BrokenPipeError, ConnectionResetError):
                    # Client aborted the download (closed the tab / stopped playback).
                    # Not an error — swallow it so journald isn't spammed with a
                    # stack trace on every interrupted fetch.
                    pass
        finally:
            f.close()

    def do_GET(self):
        self._serve(head=False)

    def do_HEAD(self):
        self._serve(head=True)

    def do_POST(self):
        self._deny(405, "method not allowed")

    do_PUT = do_DELETE = do_PATCH = do_POST


def make_server(host=None, port=None, base_dir=None):
    """Build (but do not start) the ThreadingHTTPServer. host/port/base_dir
    default to the LAN IP, PORT, and FILEDROP_DIR respectively."""
    host = host_ip() if host is None else host
    port = PORT if port is None else port
    # One thread per connection; a slow body-reader holds its thread for the whole
    # download (Handler.timeout only guards a slow REQUEST). Concurrent readers are
    # bounded at the cgroup level by the unit's TasksMax=64 — fine for the
    # LAN-internal trust model. daemon_threads so shutdown never blocks on them.
    httpd = ThreadingHTTPServer((host, port), Handler)
    httpd.daemon_threads = True
    httpd.base_dir = Path(base_dir) if base_dir is not None else FILEDROP_DIR
    return httpd


def make_servers(hosts, port=None, base_dir=None):
    """Build one ThreadingHTTPServer per host (the private IPs from bind_ips()),
    so the file-drop answers on tailscale AND the LAN — whichever the user is on.

    A host that fails to bind is SKIPPED with a warning, never fatal: a baked LAN
    IP can go stale after the user switches the underlying network (machine-
    identities), and the tailscale address stays stable — so skipping the dead one
    keeps the server up on the interfaces that DO bind instead of crash-looping the
    whole unit. Raises only when NONE of the hosts can bind."""
    port = PORT if port is None else port
    bd = Path(base_dir) if base_dir is not None else FILEDROP_DIR
    servers = []
    for h in hosts:
        try:
            httpd = ThreadingHTTPServer((h, port), Handler)
        except OSError as e:
            sys.stderr.write(f"filedrop: skip bind {h}:{port} ({e})\n")
            continue
        httpd.daemon_threads = True
        httpd.base_dir = bd
        servers.append(httpd)
    if not servers:
        raise OSError(f"filedrop: no host in {list(hosts)} could bind :{port}")
    return servers


def run_server(host=None, port=None, base_dir=None, hosts=None):
    """Serve forever (systemd ExecStart target). Read-only: never creates or
    writes the drop dir (the client/setup does), so it runs cleanly under a
    read-only-home sandbox even before the first file is shared.

    Binds every host in `hosts` (private IPs baked into FILEDROP_HOSTS at install)
    so the box is reachable on all its private interfaces; `hosts=None` falls back
    to the single `host` (or the resolved primary) for backward compatibility."""
    import threading
    if hosts is None:
        hosts = [host] if host else [host_ip()]
    servers = make_servers(hosts, port=port, base_dir=base_dir)
    for s in servers:
        h, p = s.server_address[0], s.server_address[1]
        sys.stderr.write(f"filedrop: serving {s.base_dir} on http://{h}:{p}/\n")
    # Serve all but the last in daemon threads; block on the last in the main
    # thread (so the process stays alive and systemd sees it as running).
    for s in servers[:-1]:
        threading.Thread(target=s.serve_forever, daemon=True).start()
    servers[-1].serve_forever()
