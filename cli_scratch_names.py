"""Which session a scratch folder belongs to (#1506).

Claude Code names it `claude-<uid>/<cwd-key>/<session-uuid>/`, since December 2026
`claude-<uid>/s/<12 digits>/`: the first 8 bytes of sha256(session id), modulo 10^12.
A number is looked up among the account's own transcripts and session records.
"""
import hashlib
import json
import os
import re
from pathlib import Path

SHORT_DIR = "s"
UNKNOWN = ("", "")                 # a short name no session of this account has: keep it
UUID_RE = re.compile(r"^[0-9a-fA-F]{8}-(?:[0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}$")
_SHORT_RE = re.compile(r"^[0-9]{12}$")
_ROOT_RE = re.compile(r"^claude-[0-9]+$")


def short_name(uuid):
    return "%012d" % (int.from_bytes(hashlib.sha256(uuid.encode()).digest()[:8], "big") % 10 ** 12)


def is_short_dir(path):
    """`path` is the folder that holds the short names: `claude-<uid>/s`."""
    p = Path(path)
    return p.name == SHORT_DIR and bool(_ROOT_RE.match(p.parent.name))


def known_sessions(home=None):
    """`{short name: (cwd-key, uuid)}` of the sessions `home` knows. Raises OSError
    when its projects or session records cannot be listed."""
    claude, found = Path(home or os.path.expanduser("~")) / ".claude", {}
    for name in _listed(claude / "sessions"):
        try:
            with open(claude / "sessions" / name, encoding="utf-8") as fh:
                rec = json.load(fh)
        except (OSError, ValueError):
            continue                       # its session is unknown then, and kept
        uuid = rec.get("sessionId") if isinstance(rec, dict) else None
        if name.endswith(".json") and isinstance(uuid, str) and UUID_RE.match(uuid):
            found[short_name(uuid)] = (re.sub(r"[^A-Za-z0-9]", "-", str(rec.get("cwd") or "")), uuid)
    for key in _listed(claude / "projects"):
        if (claude / "projects" / key).is_dir():
            for name in _listed(claude / "projects" / key):
                uuid = name.partition(".jsonl")[0]
                if uuid != name and UUID_RE.match(uuid):
                    found[short_name(uuid)] = (key, uuid)
    return found


def _listed(d):
    try:
        return os.listdir(d)
    except FileNotFoundError:
        return []


def session_of(path, home=None, known=None):
    """`(cwd-key, uuid)` of a session's scratch folder, UNKNOWN for a short name nobody
    knows, None when `path` is no session's folder."""
    p = Path(path)
    if UUID_RE.match(p.name):
        return p.parent.name, p.name
    if not (is_short_dir(p.parent) and _SHORT_RE.match(p.name)):
        return None
    try:
        return (known_sessions(home) if known is None else known).get(p.name, UNKNOWN)
    except OSError:
        return UNKNOWN


def sessions_in(folder, home=None):
    """`[(path, cwd-key, uuid)]` of the session folders in one `<cwd-key>` or `s` folder,
    in name order; a short name nobody knows has an empty uuid."""
    known = None
    if is_short_dir(folder):
        try:
            known = known_sessions(home)
        except OSError:
            known = {}
    rows = [(Path(folder) / n, session_of(Path(folder) / n, home, known)) for n in sorted(os.listdir(folder))]
    return [(p, s[0], s[1]) for p, s in rows if s is not None]
