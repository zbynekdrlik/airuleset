"""#1611: since 29.12.2026 the shared build machines build foreign libraries without debug
information (``/.cargo/config.toml``, `cli_host_memory_guard.render_cargo_config`). Cargo gives
each of them a new hash and leaves the old copy, which nothing would ever count as old: its
settings differ, so it has no newer copy of its own. The size cap
(``watchdog/disk_guard_target_cap.py``) asks here which copies that concerns. Stdlib only.
"""
import json
import os

REREAD_S = 25 * 3600              # relatime writes a read down once a day: a read this long after the last one shows


def settings_since(home=None, path=None):
    """When the box began to build libraries with other settings (`CARGO_LIBS`), or None. Noted once:
    a later edit of the file (another number of jobs) changes no build."""
    from cli_host_memory_guard import CARGO_CONFIG_PATH, CARGO_LIBS
    note = os.path.join(home or os.path.expanduser("~"), ".claude", "disk-guard", "cargo-settings.json")
    try:
        with open(path or CARGO_CONFIG_PATH, encoding="utf-8") as f:
            since = os.fstat(f.fileno()).st_mtime if CARGO_LIBS in f.read() else None
    except OSError:                    # airuleset:script-ok most boxes have no such file
        return None
    if since is None:
        return None
    try:
        with open(note, encoding="utf-8") as f:
            return min(since, float(json.load(f)["since"]))
    except (OSError, ValueError, KeyError, TypeError):    # airuleset:script-ok the first look
        try:
            os.makedirs(os.path.dirname(note), exist_ok=True)
            with open(note, "w", encoding="utf-8") as f:
                json.dump({"since": since}, f)
        except OSError as e:           # a full disk is when this pass is needed
            print("cargo-settings: not noted: %s" % e)
        return since


def _linkable(unit):
    """True for a library a build links, False for what ``cargo check`` leaves (``.rmeta`` alone)."""
    for p in unit.entries:
        try:
            names = os.listdir(os.path.join(p, "out"))
        except OSError:                # airuleset:script-ok a file of the old layout, or gone since the walk
            names = [p]
        if any(n.endswith((".rlib", ".so", ".a")) for n in names):
            return True
    return False


def other_settings(units, since, at):
    """The libraries of a ``debug`` profile that Cargo cannot use since the change: built before
    ``since`` with a ``profile`` hash the same library no longer gets, while it was built again in
    the same form and read REREAD_S after this one. A build reads all it uses, so a copy still in
    use would carry that date. Programs are left to the rule that counts copies: a script may start
    one. ``at`` = where the hash stands in ``Unit.program``. Oldest first."""
    if since is None:
        return []
    libs = [u for u in units if u.program is not None and u.built is not None
            and os.path.basename(u.profile) == "debug" and all(k.startswith("lib-") for k in u.group[4])]
    again = {}
    for u in libs:
        if u.built >= since:
            again.setdefault(u.group, []).append(u)
    out = []
    for u in libs:
        new = again.get(u.group, ()) if u.built < since else ()
        if (new and u.program[at] not in {n.program[at] for n in new}
                and max(n.last for n in new) >= u.last + REREAD_S):
            form = _linkable(u)
            if any(n.last >= u.last + REREAD_S and _linkable(n) == form for n in new):
                out.append(u)
    return sorted(out, key=lambda u: u.built)
