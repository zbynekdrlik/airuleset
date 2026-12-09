"""#1451 — a worktree's last git activity, read from its reflog's NEWEST ENTRY.

A repo-wide ``git gc`` / ``git reflog expire`` / ``git pack-refs`` rewrites every
worktree's ``logs/HEAD`` without any activity in it (david3@subdev: odoo-erp's nightly
03:13 run gave all ~80 worktrees a 17 h old ``logs/HEAD`` mtime while their newest
entry was up to 470 h old), so a recency read of that file's mtime kept every worktree
of the repo "too recent" forever. The newest entry's own committer timestamp is the
time of the last checkout, commit, reset or merge. It is the committer date, so a
``GIT_COMMITTER_DATE`` set in the past backdates it; the admin ``index``/``HEAD`` mtimes
(rewritten by the same commit or checkout) still count beside it. Stdlib only; never
raises.
"""
import os
import re

_TAIL_BYTES = 8192
_STAMP = re.compile(r"(\d{9,11}) [+-]\d{4}$")


def last_entry_ts(path):
    """The epoch of the newest reflog entry in ``path``, else None (absent, unreadable,
    empty, or a last line with no ``<epoch> <tz>`` before its tab)."""
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            f.seek(max(0, size - _TAIL_BYTES))
            tail = f.read().decode("utf-8", "replace")
    except OSError:
        return None
    lines = [ln for ln in tail.splitlines() if ln.strip()]
    if not lines:
        return None
    m = _STAMP.search(lines[-1].split("\t", 1)[0].rstrip())
    return float(m.group(1)) if m else None


def reflog_activity(path):
    """The time of the last activity a reflog file shows: its newest entry's stamp, or
    the file's mtime when no stamp parses (the younger, safe side); None if absent."""
    ts = last_entry_ts(path)
    if ts is not None:
        return ts
    try:
        return os.lstat(path).st_mtime
    except OSError:
        return None
