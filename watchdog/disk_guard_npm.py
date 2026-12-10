"""#1471: keep an account's npm caches while npm is in use.

The npm-uv-cache rung (#920/#965) deleted ``~/.npm/_cacache`` and ``~/.npm/_npx`` on
every drain AND prevention pass. dev1 (10.12.2026) sat above 70 %, so each account lost
both caches several times a day, and the next ``npx -y playwright@<pin>`` (the push
post-check, the Playwright MCP) downloaded them back: ~20 MB per account over a line
shared with a live stream. Measured: keeping ``_npx`` alone still refetches the 8 MB
playwright packument into ``_cacache``, so the two caches are kept or dropped together.

Last use = the newest of: an mtime under ``_cacache/index-v5`` (a cache-hit npm run
rewrites its index entry), the mtime of each ``_npx/<hash>`` entry, and the mtime/atime
of its ``package.json`` (a cache-hit npx run only reads it; relatime moves atime at most
once a day). Never a directory's atime: listing a directory (this walk, ``du``) moves
it. Below the ``critical`` level a cache used within ``NPM_KEEP_DAYS`` is a KEPT row;
at ``critical`` the old reclaim stays. Stdlib only.
"""
import os

NPM_KEEP_DAYS = 7
GATED = ("_cacache", "_npx")


def _newest_mtime_under(root):
    newest = 0.0
    for dirpath, dirnames, filenames in os.walk(root):
        for name in filenames + dirnames:
            try:
                st = os.lstat(os.path.join(dirpath, name))
            except OSError:
                continue
            newest = max(newest, st.st_mtime)
    return newest


def last_npm_use(home):
    """Newest npm/npx use time for ``home`` (0.0 when there is no signal)."""
    npm = os.path.join(home, ".npm")
    newest = _newest_mtime_under(os.path.join(npm, "_cacache", "index-v5"))
    npx = os.path.join(npm, "_npx")
    try:
        entries = [e.path for e in os.scandir(npx)]
    except OSError:
        entries = []
    for entry in entries:
        try:
            newest = max(newest, os.lstat(entry).st_mtime)
            st = os.lstat(os.path.join(entry, "package.json"))
        except OSError:
            continue
        # atime of the FILE only: listing a directory (this walk, du) moves its atime.
        newest = max(newest, st.st_mtime, st.st_atime)
    return newest


def gate(rows, home, now, level=None):
    """Turn the ``_cacache``/``_npx`` delete rows into KEPT rows while npm is in use."""
    if level == "critical":
        return rows
    gated = [r for r in rows if r.get("reason") is None
             and os.path.basename(str(r.get("path") or "")) in GATED]
    if not gated:
        return rows
    age = now - last_npm_use(home)
    if age >= NPM_KEEP_DAYS * 86400:
        return rows
    reason = "npm used %.0f h ago, kept %d d below critical (#1471)" % (
        max(age, 0) / 3600, NPM_KEEP_DAYS)
    return [dict(r, reason=reason) if r in gated else r for r in rows]
