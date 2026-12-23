"""Which session a scratch folder belongs to (#1506).

Claude Code names it `claude-<uid>/<cwd-key>/<session-uuid>/`, since December 2026
`claude-<uid>/s/<12 digits>/`: the first 8 bytes of sha256(session id), modulo 10^12.
A number is looked up among the account's own transcripts and session records. Whatever
else lies in `s/` is kept, so a new kind of name never costs a living session its files.
One session can have both folders: its task output stays under the long name.
"""
import hashlib
import json
import os
import re
from pathlib import Path

SHORT_DIR = "s"
UNKNOWN = ("", "")                 # in `s/`, but of no session this account knows: keep it
UUID_RE = re.compile(r"^[0-9a-fA-F]{8}-(?:[0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}$")
_ROOT_RE = re.compile(r"^claude-[0-9]+$")


def short_name(uuid):
    return "%012d" % (int.from_bytes(hashlib.sha256(uuid.encode()).digest()[:8], "big") % 10 ** 12)


def is_short_dir(path):
    """`path` is the folder that holds the short names: `claude-<uid>/s`."""
    p = Path(path)
    return p.name == SHORT_DIR and bool(_ROOT_RE.match(p.parent.name))


def known_sessions(home=None):
    """`{short name: (cwd-key, uuid)}` of the sessions `home` knows; of two projects with
    the same session the one written last. Raises OSError when its projects or session
    records cannot be listed."""
    claude, found, newest = Path(home or os.path.expanduser("~")) / ".claude", {}, {}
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
                if uuid == name or not UUID_RE.match(uuid):
                    continue
                try:
                    written = os.stat(claude / "projects" / key / name).st_mtime
                except OSError:
                    continue
                if written >= newest.get(uuid, written):
                    newest[uuid], found[short_name(uuid)] = written, (key, uuid)
    return found


def _listed(d):
    try:
        return os.listdir(d)
    except FileNotFoundError:
        return []


def session_of(path, home=None, known=None):
    """`(cwd-key, uuid)` of a session's scratch folder, UNKNOWN for anything else in `s/`
    and for `s/` itself, None when `path` is no session's folder."""
    p = Path(path)
    if is_short_dir(p):
        return UNKNOWN
    if UUID_RE.match(p.name):
        return p.parent.name, p.name
    if not is_short_dir(p.parent):
        return None
    try:
        return (known_sessions(home) if known is None else known).get(p.name, UNKNOWN)
    except OSError:
        return UNKNOWN


def folders_of(path, cwd_key, uuid):
    """`path` and the session's other folder under the same root, when it exists."""
    root = Path(path).parent.parent
    pair = {Path(path), root / cwd_key / uuid, root / SHORT_DIR / short_name(uuid)}
    return [p for p in sorted(pair) if p == Path(path) or p.is_dir()]


def sessions_in(folder, names, home=None):
    """`[(path, cwd-key, uuid)]` of the session folders among `names`, the entries of one
    `<cwd-key>` or `s` folder; UNKNOWN has an empty uuid."""
    known = None
    if is_short_dir(folder):
        try:
            known = known_sessions(home)
        except OSError:
            known = {}
    rows = [(Path(folder) / n, session_of(Path(folder) / n, home, known)) for n in sorted(names)]
    return [(p, s[0], s[1]) for p, s in rows if s is not None]
