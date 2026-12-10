"""#1471: keep an account's npm caches while npm is in use.

The npm-uv-cache rung (#920/#965) deleted ``~/.npm/_cacache`` and ``~/.npm/_npx`` on
every drain AND prevention pass. dev1 (10.12.2026) sat above 70 %, so each account lost
both caches several times a day, and the next ``npx -y playwright@<pin>`` (the push
post-check, the Playwright MCP) downloaded them back: ~20 MB per account over a line
shared with a live stream. Measured: keeping ``_npx`` alone still refetches the 8 MB
playwright packument into ``_cacache``, so the two caches are kept or dropped together.

Last use = the newest of: a file under ``~/.npm/_logs`` (npm writes a debug log on
every command, npx included; no atime needed), an mtime under ``_cacache/index-v5``
(a cache-hit run rewrites its index entry), the mtime of each ``_npx/<hash>`` entry,
and the mtime/atime of its ``package.json`` (relatime moves atime at most once a day).
Never a directory's atime: listing a directory (this walk, ``du``) moves it. A time
in the future (clock step, restored backup) is no signal. The scan stops at the first
fresh time, so a busy cache costs a few stats. Below the ``critical`` level a cache
used within ``NPM_KEEP_DAYS`` is a KEPT row; at ``critical`` the old reclaim stays.
Accepted trade-off: an account that runs npx every week keeps its ~70 MB below
critical. Stdlib only.
"""
import os
import shutil
from pathlib import Path

NPM_KEEP_DAYS = 7
# #920 — npm _cacache + uv cache (regenerated on demand)
NPM_CACACHE_SUBDIR = os.path.join(".npm", "_cacache")
# #965 — npx cache (a SEPARATE cache from _cacache, discovered alongside it)
NPM_NPX_SUBDIR = os.path.join(".npm", "_npx")
LEVEL_GATED_RUNGS = ("npm-uv-cache",)
GATED = ("_cacache", "_npx")


FUTURE_SLACK_S = 300


def _times(home):
    """Yield candidate use times, cheapest sources first."""
    npm = os.path.join(home, ".npm")
    for d in (os.path.join(npm, "_logs"),):
        try:
            with os.scandir(d) as it:
                for e in it:
                    try:
                        yield e.stat(follow_symlinks=False).st_mtime
                    except OSError:
                        continue
        except OSError:
            pass
    try:
        with os.scandir(os.path.join(npm, "_npx")) as it:
            entries = [e.path for e in it]
    except OSError:
        entries = []
    for entry in entries:
        try:
            yield os.lstat(entry).st_mtime
            st = os.lstat(os.path.join(entry, "package.json"))
        except OSError:
            continue
        # atime of the FILE only: listing a directory (this walk, du) moves its atime.
        yield st.st_mtime
        yield st.st_atime
    for dirpath, dirnames, filenames in os.walk(os.path.join(npm, "_cacache", "index-v5")):
        for name in filenames + dirnames:
            try:
                yield os.lstat(os.path.join(dirpath, name)).st_mtime
            except OSError:
                continue


def last_npm_use(home, now, keep_s=None):
    """Newest npm use time not in the future (0.0 = no signal). With ``keep_s`` the
    scan stops at the first time younger than ``keep_s``."""
    newest = 0.0
    for t in _times(home):
        if t > now + FUTURE_SLACK_S:
            continue
        newest = max(newest, t)
        if keep_s is not None and now - newest < keep_s:
            break
    return newest


def gate(rows, home, now, level=None):
    """Turn the ``_cacache``/``_npx`` delete rows into KEPT rows while npm is in use."""
    if level == "critical":
        return rows
    gated = [r for r in rows if r.get("reason") is None
             and os.path.basename(str(r.get("path") or "")) in GATED]
    if not gated:
        return rows
    keep_s = NPM_KEEP_DAYS * 86400
    age = now - last_npm_use(home, now, keep_s)
    if age >= keep_s:
        return rows
    reason = "npm used %.0f h ago, kept %d d below critical (#1471)" % (
        max(age, 0) / 3600, NPM_KEEP_DAYS)
    return [dict(r, reason=reason) if r in gated else r for r in rows]


def lifted_at_critical(rung, status):
    """True for a rung whose keep lifts at critical (it must run there)."""
    return rung in LEVEL_GATED_RUNGS and (status or {}).get("level") == "critical"


def discover_npm_uv_cache(home=None, dir_stats_fn=None):
    """#920: npm ``~/.npm/_cacache`` (pure download cache, regenerated on demand)
    and the ``uv`` tool cache (pruned via ``uv cache prune``). Returns rows
    ``{cls:"npm-uv-cache", path, bytes, kind, reason}``. The npm _cacache is
    a ``delete`` (rm -rf); the uv cache is a ``uv-cache-prune`` action kind
    executed in ``_perform_action``."""
    from watchdog.disk_guard import _safe_dir_size
    home = home or os.path.expanduser("~")
    out = []
    cacache = Path(home) / NPM_CACACHE_SUBDIR
    if cacache.is_dir() and not cacache.is_symlink():
        size = _safe_dir_size(str(cacache), dir_stats_fn)
        if size > 0:
            out.append({"cls": "npm-uv-cache", "path": str(cacache),
                        "bytes": size, "kind": "delete", "reason": None})
    # #965 — npx cache (separate from _cacache, regenerated on demand)
    npx = Path(home) / NPM_NPX_SUBDIR
    if npx.is_dir() and not npx.is_symlink():
        size = _safe_dir_size(str(npx), dir_stats_fn)
        if size > 0:
            out.append({"cls": "npm-uv-cache", "path": str(npx),
                        "bytes": size, "kind": "delete", "reason": None})
    # uv cache prune — only when uv is installed
    if shutil.which("uv"):
        out.append({"cls": "npm-uv-cache", "path": "uv cache prune",
                    "bytes": 0, "kind": "uv-cache-prune", "reason": None})
    return out
