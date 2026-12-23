"""Which session a scratch folder belongs to (#1506).

Claude Code names it `claude-<uid>/<cwd-key>/<session-uuid>/`, since December 2026
`claude-<uid>/s/<12 digits>/`: the first 8 bytes of sha256(session id), modulo 10^12.
A number is looked up among the account's own transcripts and session records. Whatever
else in `s/` holds a file is kept, so a new kind of name never costs a living session its
files; the empty folders Claude Code leaves behind go after a week.
One session can have both folders: its task output stays under the long name.
"""
import hashlib
import json
import os
import re
import stat
from pathlib import Path

from cli_scratch_use import scratch_use_stat

SHORT_DIR = "s"
UNKNOWN = ("", "")                 # in `s/`, but of no session this account knows: keep it
LEFTOVER_AGE_S = 7 * 86400
UUID_RE = re.compile(r"^[0-9a-fA-F]{8}-(?:[0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}$")
_ROOT_RE = re.compile(r"^claude-[0-9]+$")


def short_name(uuid):
    return "%012d" % (int.from_bytes(hashlib.sha256(uuid.encode()).digest()[:8], "big") % 10 ** 12)


def is_short_dir(path):
    """`path` is the folder that holds the short names: `claude-<uid>/s`."""
    p = Path(path)
    return p.name == SHORT_DIR and bool(_ROOT_RE.match(p.parent.name))


def is_session_dir(path):
    """`path` lies where a session's scratch folder does, whether or not anybody knows it."""
    p = Path(path)
    return bool(UUID_RE.match(p.name)) or is_short_dir(p.parent)


class Sessions:
    """The sessions `home` knows, read once, when somebody asks. Make one for a pass and a
    new one for the check before a delete."""

    def __init__(self, home=None):
        self._home = Path(home or os.path.expanduser("~"))
        self._by_name = None               # {short name: (cwd-key, uuid)}
        self._written = {}                 # {uuid: when its newest transcript was written}
        self._problem = ""

    def _load(self):
        if self._by_name is None:
            self._by_name = {}
            try:
                self._read(self._home)
            except Exception as e:         # half a reading is none: nothing is judged ended then
                self._by_name, self._written, self._problem = {}, {}, str(e) or repr(e)

    def _read(self, home):
        for name in _listed(home / ".claude/sessions"):
            if not name.endswith(".json"):
                continue
            try:
                with open(home / ".claude/sessions" / name, encoding="utf-8") as fh:
                    rec = json.load(fh)
            except FileNotFoundError:
                continue                   # it ended just now
            except (OSError, ValueError) as e:
                self._problem = "%s: %s" % (name, e)
                continue
            uuid = rec.get("sessionId") if isinstance(rec, dict) else None
            if isinstance(uuid, str) and UUID_RE.match(uuid):
                key = re.sub(r"[^A-Za-z0-9]", "-", str(rec.get("cwd") or ""))
                self._by_name[short_name(uuid)] = (key, uuid)
        for key in _listed(home / ".claude/projects"):
            folder = home / ".claude/projects" / key
            for name in _listed(folder) if folder.is_dir() else ():
                uuid = name.partition(".jsonl")[0]
                if uuid == name or not UUID_RE.match(uuid):
                    continue
                try:
                    written = os.stat(folder / name).st_mtime
                except FileNotFoundError:
                    continue
                if written >= self._written.get(uuid, written):
                    self._written[uuid], self._by_name[short_name(uuid)] = written, (key, uuid)

    @property
    def problem(self):
        """Why a session may be missing here, or "". Nothing is judged ended then."""
        self._load()
        return self._problem

    def written(self, uuid):
        """When the session's newest transcript was written, in whatever project folder, or 0."""
        self._load()
        return self._written.get(uuid, 0)

    def last_trace(self, path, cwd_key, uuid):
        """When the session of the folder `path` last wrote anything: its transcript, or a file
        in either of its folders (a detached job may outlive the session). Raises OSError."""
        folders = folders_of(path, cwd_key, uuid) if uuid else [path]
        return max([self.written(uuid)] + [scratch_use_stat(d)[1] for d in folders])

    def of(self, path):
        """`(cwd-key, uuid)` of a session's scratch folder, UNKNOWN for anything else in `s/`
        and for `s/` itself, None when `path` is no session's folder."""
        p = Path(path)
        if is_short_dir(p):
            return UNKNOWN
        if UUID_RE.match(p.name):
            return p.parent.name, p.name
        if not is_short_dir(p.parent):
            return None
        self._load()
        return self._by_name.get(p.name, UNKNOWN)

    def within(self, folder, entries):
        """`[(path, cwd-key, uuid)]` of the session folders among `entries`, the names in one
        `<cwd-key>` or `s` folder; UNKNOWN has an empty uuid."""
        rows = [(Path(folder) / n, self.of(Path(folder) / n)) for n in sorted(entries)]
        return [(p, s[0], s[1]) for p, s in rows if s is not None]


def _listed(d):
    try:
        return os.listdir(d)
    except FileNotFoundError:
        return []


def folders_of(path, cwd_key, uuid):
    """`path` and the session's other folder under the same root, when it exists."""
    root = Path(path).parent.parent
    pair = {Path(path), root / cwd_key / uuid, root / SHORT_DIR / short_name(uuid)}
    return [p for p in sorted(pair) if p == Path(path) or os.path.isdir(p)]


def is_leftover(path, now):
    """A folder in `s/` without a single file in it, untouched for a week."""
    def fail(e):
        raise e
    if not is_short_dir(Path(path).parent):
        return False
    try:
        for folder, dirs, files in os.walk(path, onerror=fail):
            if files or any(stat.S_ISLNK(os.lstat(os.path.join(folder, d)).st_mode) for d in dirs):
                return False
            if now - os.stat(folder).st_mtime < LEFTOVER_AGE_S:
                return False
        return os.path.isdir(path)
    except OSError:
        return False
