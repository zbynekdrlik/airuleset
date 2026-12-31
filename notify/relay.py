#!/usr/bin/env python3
"""#1621 -- a page (`page:<check>`) from an account that has no bot token.

One account of a computer holds the token of the Discord bot (ACCOUNT), the project
accounts do not (#1446). `send()` hands a page of theirs over here: `ask()` connects to a
socket of ACCOUNT, systemd starts this file for the connection, `serve()` posts the page
with the ordinary `send()` and gives its status back.

- The socket has an abstract name, because a project account can open neither the home of
  ACCOUNT nor a folder made without root. Any account could take that name, so `ask()`
  lets the kernel name the owner of the listening socket and gives the page to nobody else.
- `serve()` takes only the class `page:` and only from an account with the marker of a
  project account; the kernel names that one too.
- The page goes to the owner the caller found, because a service of ACCOUNT knows none.
- What is a repetition is decided per account and check (`own_key`): two projects that
  both call a check `disk` must not silence each other.
"""
import hashlib
import json
import os
import pwd
import re
import socket
import struct
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
if __name__ == "__main__":
    sys.path[:0] = [str(REPO)]             # python3 -I leaves it out

import notify  # noqa: E402

ACCOUNT = notify.RELAY_ACCOUNT
UNIT = "airuleset-page"
NAME = "\0" + UNIT
MAX = 16_384                               # bytes of one request
WAIT = 45                                  # seconds; dev1 needs some to start Python under load
READ = 10                                  # seconds for a whole request, however slowly it comes
_KEY = re.compile(r"page:[a-z0-9][a-z0-9.-]{0,63}:[0-9]+")

SOCKET_UNIT = """[Unit]
Description=airuleset: takes the pages of accounts without the bot token (#1621)

[Socket]
ListenStream=@%s
Accept=yes
MaxConnections=32

[Install]
WantedBy=sockets.target
""" % UNIT
SERVICE_UNIT = """[Unit]
Description=airuleset: posts one page for an account without the bot token (#1621)
CollectMode=inactive-or-failed

[Service]
ExecStart=/usr/bin/python3 -I %s/notify/relay.py
StandardInput=socket
StandardOutput=journal
StandardError=journal
RuntimeMaxSec=120
""" % REPO


def _uid(conn):
    """The account at the other end, as the kernel knows it."""
    size = struct.calcsize("3i")
    return struct.unpack("3i", conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, size))[1]


def _read(conn, limit, seconds):
    data, end = b"", time.monotonic() + seconds
    while len(data) <= limit:
        left = end - time.monotonic()
        if left <= 0:
            raise TimeoutError("not whole after %s s" % seconds)
        conn.settimeout(left)
        part = conn.recv(65_536)
        if not part:
            break
        data += part
    return data


def _own_env():
    return notify._read_env()


def _able(env, owner):
    """'' when this account can post to `owner`, else what it lacks."""
    if not env.get("DISCORD_BOT_TOKEN"):
        return "no bot token"
    return "" if notify.notification_channel(env, owner) else "no channel for %s" % (owner or "nobody")


def own_key(account, key):
    """The page key of one account's check; the name keeps to the 64 characters of the class."""
    _page, check, bucket = key.split(":")
    name = "%s.%s" % (re.sub(r"[^a-z0-9]", "-", account.lower()), check)
    if len(name) > 64:
        name = "%s.%s" % (name[:51], hashlib.sha1(name.encode()).hexdigest()[:12])
    return "page:%s:%s" % (name, bucket)


def ask(request):
    """(status, why) of ACCOUNT for `request`: {owner, key, body} is a page, {owner, check: true} a question.

    `no-config` when nobody is there to take it, `error` when it was handed over and no
    answer came: then the page may have gone out."""
    status = "no-config"
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
            conn.settimeout(WAIT)
            conn.connect(NAME)
            if _uid(conn) != pwd.getpwnam(ACCOUNT).pw_uid:
                return status, "the socket belongs to another account"
            status = "error"
            conn.sendall(json.dumps(request, ensure_ascii=False).encode("utf-8", "replace"))
            conn.shutdown(socket.SHUT_WR)
            answer = json.loads(_read(conn, MAX, WAIT))
            return str(answer["status"]), str(answer.get("why") or "")
    except (OSError, KeyError, TypeError, ValueError) as exc:
        what = "no answer from %s" if status == "error" else "no bot token here and nobody answers for %s"
        return status, "%s (%s)" % (what % ACCOUNT, type(exc).__name__)


def _answer(conn):
    account = pwd.getpwuid(_uid(conn)).pw_name
    raw = _read(conn, MAX, READ)           # before any refusal: an unread request resets the connection
    if not os.path.isfile(os.path.join(notify.PROJECT_ACCOUNT_MARKER_DIR, account)):
        return account, "", "refused", "%s is no project account" % account
    try:
        request = json.loads(raw) if len(raw) <= MAX else None
    except ValueError:
        request = None
    if not isinstance(request, dict):
        return account, "", "refused", "no readable request"
    owner = request.get("owner")
    if not (isinstance(owner, str) and re.fullmatch(r"[a-z0-9]{0,32}", owner)):
        return account, "", "refused", "no readable owner"
    lacks = _able(_own_env(), owner)
    if request.get("check"):
        return account, "check", "no-config" if lacks else "ready", lacks
    key, body = notify.page_dedup_key(request.get("key")), request.get("body")
    if not (isinstance(key, str) and _KEY.fullmatch(key)):
        return account, "", "refused", "only a page: key is taken"
    if not (isinstance(body, str) and body.strip()):
        return account, key, "refused", "no text"
    if lacks:                              # send() would ask this program again
        return account, key, "no-config", "%s has %s" % (ACCOUNT, lacks)
    key = own_key(account, key)
    return account, key, notify.send(body, owner=owner, dedup_key=key), ""


def serve(conn):
    """Answers one connection and closes it."""
    with conn:
        try:
            account, key, status, why = _answer(conn)
        except Exception as exc:  # noqa: BLE001 -- the caller has to get an answer
            account, key, status, why = "?", "", "error", repr(exc)
        print("page relay: %s %s -> %s %s" % (account, key, status, why), flush=True)
        try:
            conn.sendall(json.dumps({"status": status, "why": why}).encode())
        except OSError as exc:
            print("page relay: the caller is gone: %r" % exc, flush=True)


def route(owner):
    """(can a page to `owner` go out, how) for this account; sends nothing."""
    env = _own_env()
    if env.get("DISCORD_BOT_TOKEN"):
        lacks = _able(env, owner)
        return not lacks, "NOWHERE: %s" % lacks if lacks else "directly"
    status, why = ask({"check": True, "owner": owner})
    return status == "ready", "through %s" % ACCOUNT if status == "ready" else "NOWHERE: %s" % (why or status)


def page_exit(args, status, owner=None):
    """The exit code of `notify` for a page, and a line on stderr: 1 when nobody was told, or
    after a dry run when nobody would be. 0 for everything that is no page."""
    if not str(args.dedup_key or "").lower().startswith("page:"):
        return 0
    if status == "suppressed":
        ok, how = False, ("NOWHERE: only the gatekeeper's page:prod-<instance> and dcontroller's page:lost-<venue> ring (#1646); "
                         "for the footer: notify --body ... --owner-notice <slug> --cwd <project>")
    elif args.dry_run:
        ok, how = route(notify.resolve_owner() if owner is None else owner)
    else:
        ok, how = status in ("sent", "dedup"), "NOWHERE: %s, see %s" % (status, notify.delivery_log_path())
    if args.dry_run or not ok:
        print("delivery: %s" % how, file=sys.stderr)
    return 0 if ok else 1


def _systemctl(args):
    from cli_filedrop_watchdog import _run_systemctl
    return _run_systemctl(args)


def install_step(user=None, systemctl=_systemctl):
    """The socket, on the account that can post for the project accounts of its computer.
    False when it did not start."""
    if ((user or notify._current_user()) != ACCOUNT or not os.path.isdir(notify.PROJECT_ACCOUNT_MARKER_DIR)
            or not _own_env().get("DISCORD_BOT_TOKEN")):
        return True
    units, changed = Path.home() / ".config/systemd/user", {}
    try:
        units.mkdir(parents=True, exist_ok=True)
        for name, text in ((UNIT + ".socket", SOCKET_UNIT), (UNIT + "@.service", SERVICE_UNIT)):
            path = units / name
            old = path.read_text() if path.exists() else None
            if old != text:
                changed[path] = old
                path.write_text(text)
        todo = [["daemon-reload"], ["enable", "--now", UNIT + ".socket"]]
        for args in todo + ([["restart", UNIT + ".socket"]] if changed else []):
            rc, _out, err = systemctl(args)
            if rc:
                raise OSError("systemctl %s: %s" % (" ".join(args), err.strip()))
    except OSError as exc:
        for path, old in changed.items():  # what worked goes on, and the next install tries again
            path.unlink(missing_ok=True) if old is None else path.write_text(old)
        print("  page relay: not started: %s" % exc, file=sys.stderr)
        return False
    print("  page relay: %s takes the pages of the project accounts" % ACCOUNT)
    return True


if __name__ == "__main__":
    serve(socket.socket(fileno=os.dup(0)))
