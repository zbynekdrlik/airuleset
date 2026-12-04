#!/usr/bin/python3 -I
"""Forced command of a declared remote config writer (#1348).

A project account may let ONE outside key read and write ONE declared file
and run nothing else (``SERVICE_ACCOUNTS[acct]["remote_writers"]``, owner
4.12.2026: remoteos-mcp may sync pz-server's MCP config). What the file holds
is the key holder's: an MCP config can name a stdio server the account's
Claude then starts, so a write is as strong as the key holder's say over that
config, and a read returns every token in it (#1348 review round 1). The root bootstrap installs
this file root-owned at ``/usr/local/lib/airuleset/remote-config-writer`` and
renders the key as ``restrict,command="<this> <account>"``; the allowed paths
are in the root-owned ``/etc/airuleset/remote-writers/<account>``.

The client sends ``python3 -c <fileops source> read <path>`` or
``... write <path> <YYYY-MM-DD> <length>`` (remoteos ``targets.py``, quoted
with ``shlex.join``). Only those two shapes pass, with the path exactly as
declared; the source sent over ssh is never run: this execs the PINNED
root-owned copy of remoteos ``fileops.py`` (``python3 -I``) with the op words
and passes stdin through. Anything else exits 2 with one stderr line.
Every decision goes to syslog (``airuleset-remote-writer``).

Stdlib only; installed as a standalone file, so it imports nothing of ours.
"""
import os
import pwd
import re
import resource
import shlex
import stat
import sys
import syslog

CONF_DIR = "/etc/airuleset/remote-writers"
FILEOPS = "/usr/local/lib/airuleset/remoteos-fileops.py"
PYTHON = "/usr/bin/python3"
EXIT_REFUSED = 2

_DATE_RE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
_LENGTH_RE = re.compile(r"[0-9]{1,7}")
MAX_LENGTH = 1 << 20   # an MCP config is a few KiB; fileops keeps a backup per write
# fileops reads ALL of stdin before it compares it with the declared length, so
# the declared cap alone bounds nothing: these limits do (review round 2). A
# stream past them ends fileops (MemoryError / SIGXFSZ) before anything is written.
MAX_MEMORY = 256 << 20


class Refused(Exception):
    """One plain reason; never a traceback to the client."""


def _log(level, text):
    syslog.openlog("airuleset-remote-writer", syslog.LOG_PID, syslog.LOG_AUTH)
    syslog.syslog(level, text)


def home_of_current_user():
    return pwd.getpwuid(os.getuid()).pw_dir


def current_user():
    return pwd.getpwuid(os.getuid()).pw_name


def allowed_paths(account, conf_dir=CONF_DIR):
    """The declared paths of ``account``: a regular, root-owned file nobody
    else can write. Missing or loose = Refused (a retired declaration)."""
    conf = os.path.join(conf_dir, account)
    try:
        st = os.lstat(conf)
    except FileNotFoundError:
        raise Refused("no remote writer is declared for %s" % account) from None
    if not stat.S_ISREG(st.st_mode) or st.st_uid != 0 or st.st_mode & 0o022:
        raise Refused("%s is not a root-owned file only root can write" % conf)
    with open(conf, encoding="utf-8") as handle:
        return [ln.strip() for ln in handle if ln.strip()]


def parse(command):
    """The fileops op words for an allowed ``command``, else Refused."""
    if command is None:
        raise Refused("no command: an interactive login is never allowed")
    try:
        words = shlex.split(command)
    except ValueError as exc:
        raise Refused("unparseable command (%s)" % exc) from None
    if len(words) >= 4 and words[:2] == ["python3", "-c"]:
        op = words[3:]
        if len(op) == 2 and op[0] == "read":
            return op
        if (len(op) == 4 and op[0] == "write" and _DATE_RE.fullmatch(op[2])
                and _LENGTH_RE.fullmatch(op[3]) and int(op[3]) <= MAX_LENGTH):
            return op
    raise Refused("only `read <path>` and `write <path> <YYYY-MM-DD> <length <= %d>` "
                  "of the declared file are allowed" % MAX_LENGTH)


def check_path(path, allowed, home):
    """``path`` must be one declared string exactly, and no symlink may sit
    on its way inside the home (fileops writes THROUGH a symlink)."""
    if path not in allowed:
        raise Refused("path %r is not the declared one" % path)
    real = os.path.normpath(home + path[1:])
    if os.path.realpath(real) != real:
        raise Refused("a symlink is on the way to %s" % path)


def main(argv, env):
    try:
        if len(argv) != 2:
            raise Refused("usage: remote-config-writer <account>")
        account = argv[1]
        if current_user() != account:
            raise Refused("runs as %s, declared for %s" % (current_user(), account))
        op = parse(env.get("SSH_ORIGINAL_COMMAND"))
        check_path(op[1], allowed_paths(account), home_of_current_user())
        _log(syslog.LOG_INFO, "allowed: %s" % " ".join(op))
        resource.setrlimit(resource.RLIMIT_AS, (MAX_MEMORY, MAX_MEMORY))
        resource.setrlimit(resource.RLIMIT_FSIZE, (MAX_LENGTH, MAX_LENGTH))
        os.execv(PYTHON, [PYTHON, "-I", FILEOPS, *op])
    except (Refused, OSError, ValueError, KeyError) as exc:
        # Refused is the contract; the others (an unreadable conf, a missing
        # passwd entry, a missing fileops) fail the same way, never a traceback
        why = str(exc) if isinstance(exc, Refused) else "%s: %s" % (type(exc).__name__, exc)
        _log(syslog.LOG_WARNING, "refused: %s" % why)
        sys.stderr.write("remote-config-writer: refused: %s\n" % why)
        return EXIT_REFUSED
    return EXIT_REFUSED   # not reached: execv replaces the process or raises


if __name__ == "__main__":
    sys.exit(main(sys.argv, os.environ))
