"""airuleset disk-hygiene sweeps (part 2/2) — Claude scratch/tmp sweep
(#355) + transcript gzip-at-rest retention (#410) — cluster L sub-split #2
(#433).

Extracted VERBATIM from airuleset.py (#404 point 3 module split; #433
continuation — same verbatim-move + facade-re-export pattern as the sibling
`cli_target_purge.py` and the earlier H/K/J/I/L1 leaves). airuleset.py keeps
`from cli_scratch_sweep import (...)` re-exports at the old definition
sites, so cmd_install's non-fatal sweep steps,
SUBCOMMANDS["sweep-claude-scratch"]/["sweep-transcripts"] and tests'
`airuleset.sweep_old_transcripts(...)`-style direct references all keep
working unchanged.

This is the SIBLING half of the disk-hygiene sweep region. Its sweeps reuse
the four shared disk-stat helpers that live in the BASE half — imported
directly below (`from cli_target_purge import ...`). The dependency is
strictly one-directional (this module -> cli_target_purge), never back — no
import cycle.

Deliberately SELF-CONTAINED beyond that one sibling import: stdlib only at
module level, no top-level `import airuleset` (internals note 1483) — this
half has ZERO airuleset.py-resident outbound couplings of its own (all of
them are in the base half). `CLAUDE_DIR` below is this file's own copy of
the canonical one-line expression (`Path.home() / ".claude"`), identical
value, established repo idiom.
"""

import gzip
import json
import os
import re
import shutil
import sys
import zlib
from pathlib import Path

# Test-seam note (#433): these four helpers re-bind into THIS module's own
# globals at import, so a File-B sweep resolves them HERE. A test patching a
# shared helper while driving a File-B function must target
# `cli_scratch_sweep.<helper>` (e.g. gzip.open, _target_in_live_use), NOT
# `cli_target_purge.<helper>`/`airuleset.<helper>` — both halves call
# `_target_in_live_use` (transcript DISCOVERY uses `cli_live_snapshot`, #1216).
from cli_target_purge import (
    _human_size,
    _target_in_live_use,
    _dir_stats,
    _min_age_days_env,
)
from cli_scratch_children import expand_live_children, refused_at_act  # #1355
from cli_scratch_use import child_in_use, scratch_use_stat
import cli_scratch_names  # #1506: which session a scratch folder belongs to
import cli_volume_session  # #1393: every per-uid scratch root (legacy /tmp + the data volume)

CLAUDE_DIR = Path.home() / ".claude"


# --- Claude scratch/tmp sweep (#355) ----------------------------------------
# Every session writes `<base>/claude-<uid>/<encoded-cwd>/<session-id>/scratchpad/`
# (base /tmp, or CLAUDE_CODE_TMPDIR on a data volume, #1393) plus loose files at the
# per-uid root; the worktree sweep (#345/#348) never touches it. #355 STEP 0: 42
# entries, 1.4G under /tmp/claude-1000, next to a same-owner, DIFFERENTLY-NAMED
# sibling (`/tmp/claude-286`): name alone is no safe anchor (see the docstring).

CLAUDE_SCRATCH_LOG_PATH = CLAUDE_DIR / "claude-scratch-sweep.log"
CLAUDE_SCRATCH_STATE_PATH = CLAUDE_DIR / "claude-scratch-sweep-state.json"
CLAUDE_SCRATCH_MIN_INTERVAL_S = 24 * 3600   # env AIRULESET_CLAUDE_SCRATCH_SWEEP_INTERVAL_S
CLAUDE_SCRATCH_MIN_AGE_DAYS_DEFAULT = 7      # env AIRULESET_CLAUDE_SCRATCH_MIN_AGE_DAYS
CLAUDE_SCRATCH_MIN_AGE_HOURS_SHARED_STREAM = 3  # #925 owner ruling: 3h on shared-stream


def _claude_scratch_root(tmp_dir=None, uid=None) -> Path:
    """`<tmp_dir>/claude-<uid>` -- THIS account's own per-uid Claude Code
    scratch root (session scratchpads + loose working files -- exactly the
    directory this very session's own scratchpad lives under). `tmp_dir`
    defaults to `/tmp`; `uid` defaults to `os.getuid()`."""
    tmp_dir = Path(tmp_dir) if tmp_dir else Path("/tmp")
    uid = os.getuid() if uid is None else uid
    return tmp_dir / ("claude-%d" % uid)


def discover_claude_scratch_candidates(tmp_dir=None, uid=None, now=None,
                                       min_age_days=None, proc_dir=None, home=None,
                                       child_min_age_days=None, roots=None):
    """Every direct child (file OR directory) of THIS account's OWN
    `claude-<uid>/` scratch roots (#1393 `cli_volume_session.scratch_roots`: /tmp +
    the data volume; only `<tmp_dir>/claude-<uid>` if given) safe to reclaim, #355. A
    list of dicts `{"path", "reason", "size"?, "age_days"?}` -- `reason` is
    `None` for a genuine candidate, else WHY it was excluded.

    #863 -- GRANULARITY. A cwd-key directory (`<root>/<encoded-cwd>`) that
    holds uuid-shaped `<session-uuid>` subdirs is DESCENDED: each session
    subdir is its OWN candidate (age = newest mtime in THAT subtree,
    liveness = `_session_liveness` -- a live-process fd on the subtree, the
    AUTHORITATIVE sessions registry mapping the uuid to a live pid (the only
    signal that survives a `claude -c` resume, #863), OR a fresh transcript; an
    UNDETERMINABLE liveness is KEPT but never counted as a live session), so a
    DEAD session is
    swept even while a LIVE sibling in the same cwd-key keeps writing.
    Backward-compat: a cwd-key with NO uuid children (only non-uuid session
    names) keeps today's exact whole-cwd-key handling; a non-uuid entry
    directly under a cwd-key that DOES have uuid siblings, and a loose
    file/symlink at the scratch root, likewise keep today's whole-entry
    handling. A per-session row additionally carries `uuid`, `cwd_key`, and
    `live` (True when the session was kept as live -- the visibility signal
    the disk-guard reads for `largest_live_scratch`). The empty cwd-key dir
    left after its last dead session is swept is removed in
    `sweep_claude_scratch`. `home` locates `~/.claude/projects/<cwd-key>/
    <uuid>.jsonl` for the transcript signal (defaults to `~`).

    Safety criteria (NON-NEGOTIABLE):
      - the root must be NAMED `claude-<N>` where N is LITERALLY
        `str(uid)` for THIS account, AND independently confirmed owned
        (`st_uid`) by that SAME uid -- both checks, never just one (a
        same-owner-but-DIFFERENTLY-NAMED sibling proves name alone is not
        a safe enough anchor -- live on this very box, see the module
        comment above). If the root doesn't exist, isn't a directory, is
        itself a symlink, or the ownership check fails, this returns `[]`
        -- and critically, NO OTHER user's `/tmp` content is EVER even
        listed, let alone touched;
      - a candidate's age is the NEWEST mtime found ANYWHERE inside its
        own subtree (`_dir_stats`'s recursive newest-file walk for a
        directory, or the bare file's own mtime) -- never the top entry's
        OWN mtime alone, so a session still actively writing somewhere
        deep inside an old-looking sibling tree is never wrongly judged
        idle (this is the "nikdy scratch ŽIVEJ session" mtime/age
        poistka). An EMPTY subtree (`_dir_stats` finds no file at all --
        the harness pre-creates `<cwd>/<session>/scratchpad` empty at
        session start, before a live session has written anything) falls
        back to the DIRECTORY's OWN mtime, NEVER "infinitely stale"
        (#355 adversarial-review finding 1, MAJOR, live-confirmed on
        dev1 -- unlike #315's target/ purge, where an empty `target/`
        genuinely has zero bytes to protect, an empty scratch tree has a
        live SESSION to protect instead);
      - a symlinked child is refused outright -- never followed, never
        deleted through;
      - a candidate still needs BOTH the age floor AND a live-process
        check (`_target_in_live_use`) before being genuine.

    Known, deliberate residuals (round 1/round 2 adversarial review,
    THEORETICAL, none closed under the FREEZE -- no new watchdog job):
      - finding 4 (NARROWED by #863's sessions-registry signal): a session
        whose PROCESS IS GONE (hence absent from the registry) that a human
        intends to `claude --resume` later, idle for MORE than `min_age_days`
        with no cwd/fd held inside its tree, can still have real scratch data
        reclaimed -- the registry/live-use checks see only a RUNNING process,
        and mtime only recent writes, neither of which "this dead session will
        be resumed" can express. A LIVE session (registry- or fd-present, or a
        fresh transcript) is always kept, even mid-resume (the residual every
        mtime ager here accepts). A parked session whose tree stayed EMPTY hits
        the same gap via the empty-tree fallback (round-2 F2; zero bytes lost);
      - round-2 finding F1: `_dir_stats`'s `onerror=lambda e: None` walk
        silently SKIPS a subdirectory it cannot read -- a same-uid
        mode-000 dir hiding a genuinely FRESH file, under an otherwise
        stale top-level mtime, still reads as "empty" and ages by the
        stale fallback. Reachable, but needs a self-inflicted unreadable
        subdir; never seen in a real fleet scratch tree.

    ``child_min_age_days`` (#1195 item 7) is the floor for a live session's
    scratchpad CHILDREN; None keeps the 2-day default, and the disk-guard
    passes 1 day at critical.
    """
    import time as _time
    now = _time.time() if now is None else now
    min_age_days = _min_age_days_env(min_age_days, "AIRULESET_CLAUDE_SCRATCH_MIN_AGE_DAYS",
                                     CLAUDE_SCRATCH_MIN_AGE_DAYS_DEFAULT)
    uid = os.getuid() if uid is None else uid
    return [r for root in cli_volume_session.own_scratch_roots(tmp_dir, uid, roots)
            for r in _discover_scratch_root(root, uid, now, min_age_days, proc_dir,
                                            home, child_min_age_days)]


def _discover_scratch_root(root, uid, now, min_age_days, proc_dir, home,
                           child_min_age_days):
    """One root (name + owner + symlink checked per root; missing = nothing)."""
    if root.is_symlink() or not root.is_dir():
        return []
    try:
        if os.stat(str(root)).st_uid != uid:
            return []
    except OSError:
        return []

    try:
        names = sorted(os.listdir(root))
    except OSError as e:
        return [{"path": None, "reason": "could not list %s: %s" % (root, e)}]

    out, known = [], cli_scratch_names.Sessions(home)
    for name in names:
        p = root / name
        # A loose file / symlink at the scratch root -> whole-entry handling. A cwd-key
        # dir or `s/` (#1506) is descended to its sessions (#863).
        if p.is_symlink() or not p.is_dir():
            out.append(_classify_scratch_entry(p, now, min_age_days, proc_dir))
            continue
        short = cli_scratch_names.is_short_dir(p)
        try:
            children = sorted(os.listdir(p))
        except OSError as e:
            # an unreadable cwd-key dir -> whole-entry handling; `s/` holds living sessions
            out.append({"path": str(p), "reason": "could not list (%s) -- kept" % e} if short
                       else _classify_scratch_entry(p, now, min_age_days, proc_dir))
            continue
        sessions = {cp.name: (key, uuid) for cp, key, uuid in known.within(p, children)}
        if not sessions and not short:
            # no session subdirs -> today's exact whole-cwd-key handling
            out.append(_classify_scratch_entry(p, now, min_age_days, proc_dir))
            continue
        for c in children:
            if c in sessions:
                out.append(_classify_scratch_session(
                    p / c, cwd_key=sessions[c][0], uuid=sessions[c][1], now=now,
                    min_age_days=min_age_days, proc_dir=proc_dir, home=home,
                    child_min_age_days=child_min_age_days, known=known))
            else:
                # another entry directly under a cwd-key -> whole-entry
                out.append(_classify_scratch_entry(p / c, now, min_age_days, proc_dir))

    return out


# A session whose transcript jsonl was written within this many seconds is
# treated as LIVE regardless of any process-fd signal (#863).
SCRATCH_SESSION_LIVE_MTIME_S = 10 * 60


# Tri-state session liveness (#863). A determinable POSITIVE signal, a
# determinable NEGATIVE (dead), or UNDETERMINABLE (kept, but never counted as a
# real live session in the disk-guard's largest_live_scratch -- review 5).
_SESS_LIVE = "live"
_SESS_DEAD = "dead"
_SESS_UNDET = "undeterminable"


def _proc_readable(proc_dir) -> bool:
    """True iff `/proc` (or the injected `proc_dir`) is a readable, listable
    directory -- the precondition for a determinable liveness verdict. When
    this is False, a positive `_target_in_live_use` was a FAIL-SAFE True
    (undeterminable), not a genuine live signal (#863 review 5)."""
    try:
        proc = Path(proc_dir) if proc_dir is not None else Path("/proc")
        if not proc.is_dir():
            return False
        os.listdir(proc)
        return True
    except OSError:
        return False


def _session_registry_signal(uuid, home, now, proc_dir, known) -> str:
    """Tri-state liveness of session `<uuid>` from the AUTHORITATIVE sessions
    registry (`~/.claude/sessions/*.json` -> {"pid","sessionId"}) plus the
    transcript-mtime backstop (#863). A registry record whose `sessionId`
    matches this uuid and whose `/proc/<pid>` exists => `_SESS_LIVE` -- the ONLY
    signal that survives a `claude -c` resume (the process holds an fd on a NEW
    uuid dir, not its sessionId, so the /proc-fd scan misses the real
    scratchpad session). A matching record with a DEAD pid is not-live by this
    signal. Fail-safe: any registry read/parse error => `_SESS_UNDET` (KEEP) --
    a record we cannot read might be THIS uuid's. A missing registry/transcript
    is simply no evidence (`_SESS_DEAD`); a MISSING registry DIRECTORY is not an
    error (the box may have none), so it is no-evidence, never undeterminable.
    The mtime window stays at 10 min: the age floor covers the rest."""
    try:
        proc = Path(proc_dir) if proc_dir is not None else Path("/proc")
        sdir = _claude_sessions_dir(home)
        try:
            reg_names = os.listdir(sdir)
        except OSError:
            reg_names = []
        had_corrupt = False
        for rn in reg_names:
            if not rn.endswith(".json"):
                continue
            try:
                data = json.loads((sdir / rn).read_text())
            except (OSError, ValueError):
                # Fable review 2 blue 1: a single corrupt registry file must
                # NOT disable the whole rung -- keep scanning for a genuine
                # match (a corrupt file only poisons the verdict when no
                # readable record decides it).
                had_corrupt = True
                continue
            if not isinstance(data, dict) or data.get("sessionId") != uuid:
                continue
            pid = data.get("pid")
            try:
                if pid is not None and (proc / str(int(pid))).exists():
                    return _SESS_LIVE
            except (TypeError, ValueError, OSError):
                return _SESS_UNDET
            # a matching record with a DEAD pid -> keep scanning (a duplicate
            # live record could exist), then the transcript backstop decides.
        if now - known.written(uuid) < SCRATCH_SESSION_LIVE_MTIME_S:
            return _SESS_LIVE
        # A corrupt file that we skipped (no match found among readable
        # files) MIGHT have been this uuid's record -- fail-safe UNDET/KEEP.
        return _SESS_UNDET if had_corrupt or known.problem else _SESS_DEAD
    except OSError:
        return _SESS_UNDET


def _session_liveness(cp, cwd_key, uuid, home, now, proc_dir, known) -> str:
    """Tri-state liveness of a `<cwd_key>/<uuid>` scratch SUBTREE (#863) -- the
    combined verdict `_classify_scratch_session` and the drain TOCTOU re-check
    both use. `_SESS_LIVE`: a determinable positive signal (a live process holds
    an fd inside the subtree; the registry maps uuid->a live pid; or a fresh
    transcript). `_SESS_DEAD`: determinable, no live signal. `_SESS_UNDET`: the
    liveness signals could not be read (no /proc, a registry error) -- KEPT, but
    never counted as a real live session (review 5)."""
    proc_ok = _proc_readable(proc_dir)
    if not uuid:                   # a short name of no known session (#1506)
        left = proc_ok and not known.problem and cli_scratch_names.is_leftover(cp, now)
        return _SESS_DEAD if left and not _target_in_live_use(cp, proc_dir=proc_dir) else _SESS_UNDET
    if proc_ok and any(_target_in_live_use(d, proc_dir=proc_dir)
                       for d in cli_scratch_names.folders_of(cp, cwd_key, uuid)):
        return _SESS_LIVE
    sig = _session_registry_signal(uuid, home, now, proc_dir, known)
    if sig == _SESS_LIVE:
        return _SESS_LIVE
    if sig == _SESS_UNDET or not proc_ok:
        return _SESS_UNDET
    return _SESS_DEAD


def _scratch_stat(p):
    """(size_bytes, newest_mtime) with the #355 empty-tree mtime fallback --
    the mtime half of the ONE scratch walk, ``cli_scratch_use.scratch_use_stat``
    (#1195 item 5). Callers reject a symlink first. Raises OSError on a stat
    failure (the caller turns that into a KEEP row)."""
    return scratch_use_stat(p)[:2]


SCRATCHPAD_CHILD_MIN_AGE_DAYS = 2
# #1195 item 7: at CRITICAL disk a live session's child is kept only a day after its last
# use (dev1 1.10.: 8 GB in one live scratchpad, all used within 48 h). relatime notes a read
# only when the noted one is over 24 h old, so a tool used every few hours looks 28 h unused.
SCRATCHPAD_CHILD_CRITICAL_AGE_DAYS = 1.2


def discover_stale_scratchpad_children(session_path, now, min_age_days=None,
                                       proc_dir=None):
    """Per-child aging INSIDE a live session's ``scratchpad/`` (#849 ask 2).
    Each top-level child of ``<session>/scratchpad/`` is aged independently by
    its LAST USE -- newest max(mtime, atime) of its files (#1195 item 5,
    ``cli_scratch_use``): a script read daily but never rewritten is in use.
    Past ``min_age_days`` with ``_target_in_live_use`` False it is a genuine
    candidate (reason=None); old by mtime but recently read -> a kept row.
    Returns ``[{path, size, reason, cls, floor_days}]``; ``floor_days`` is the
    floor the row was planned under, which the act-time re-check reuses (#1195
    item 7). Symlinks never followed. A missing or unreadable ``scratchpad/`` is
    simply nothing to do."""
    min_age_days = min_age_days if min_age_days is not None else SCRATCHPAD_CHILD_MIN_AGE_DAYS
    sp = Path(session_path) / "scratchpad"
    if not sp.is_dir() or sp.is_symlink():
        return []
    cutoff = min_age_days * 86400
    out = []
    try:
        children = sorted(os.listdir(sp))
    except OSError:
        return []
    for name in children:
        child = sp / name
        if child.is_symlink():
            out.append({"path": str(child), "size": 0, "cls": "scratch",
                        "reason": "symlink -- never followed"})
            continue
        try:
            size_bytes, newest_mtime, last_use = scratch_use_stat(child)
        except OSError as e:
            out.append({"path": str(child), "size": 0, "cls": "scratch",
                        "reason": "could not stat: %s" % e})
            continue
        if now - last_use < cutoff:
            if now - newest_mtime >= cutoff:
                out.append({"path": str(child), "size": size_bytes, "cls": "scratch",
                            "reason": "read within %sd (atime) -- in use, kept" % min_age_days})
            continue
        if _target_in_live_use(child, proc_dir=proc_dir):
            out.append({"path": str(child), "size": size_bytes, "cls": "scratch",
                        "reason": "in live use (open fd / cwd) -- kept"})
            continue
        out.append({"path": str(child), "size": size_bytes, "cls": "scratch",
                    "reason": None, "floor_days": min_age_days})
    return out


def _classify_scratch_session(cp, cwd_key, uuid, now, min_age_days, proc_dir, home,
                              child_min_age_days=None, known=None):
    """Per-session (#863) classification of a `<cwd-key>/<session-uuid>` subdir.
    LIVENESS FIRST (tri-state `_session_liveness`): a genuinely LIVE session (a
    live process fd on the subtree, the AUTHORITATIVE sessions registry mapping
    the uuid to a live pid, or a fresh transcript) is KEPT UNCONDITIONALLY --
    even at critical/>=95 %, independent of the age floor -- and marked
    `live=True` (the visibility signal the disk-guard's `largest_live_scratch`
    reads). An UNDETERMINABLE liveness is ALSO kept but marked `live=False`
    (review 5: never named as a real live session). Otherwise the ordinary #355
    age floor applies. Fail-safe: unresolvable liveness never sweeps.

    #849 ask 2: a LIVE or UNDETERMINABLE session ALSO reports ``stale_children``
    -- the individually-reclaimable old children inside its ``scratchpad/``,
    aged against ``child_min_age_days`` (None = the 2-day default; the
    disk-guard passes 1 day at critical, #1195 item 7)."""
    entry = {"path": str(cp), "reason": None, "uuid": uuid,
             "cwd_key": cwd_key, "live": False}
    if cp.is_symlink():
        entry["reason"] = "symlink entry -- never followed, never deleted through"
        return entry
    try:
        size_bytes, newest_mtime = _scratch_stat(cp)
    except OSError as e:
        entry["reason"] = "could not stat: %s" % e
        return entry
    entry["size"] = size_bytes
    # #1195 item 5: mtime only (not atime) -- this age decides only a DEAD session
    entry["age_days"] = (now - newest_mtime) / 86400.0
    known = known or cli_scratch_names.Sessions(home)
    liveness = _session_liveness(cp, cwd_key, uuid, home, now, proc_dir, known)
    if liveness == _SESS_LIVE:
        entry["live"] = True
        entry["reason"] = ("live session %s -- kept unconditionally "
                           "(visibility only)" % uuid)
        entry["stale_children"] = discover_stale_scratchpad_children(
            cp, now, min_age_days=child_min_age_days, proc_dir=proc_dir)
        return entry
    if liveness == _SESS_UNDET:
        entry["reason"] = "liveness undeterminable%s -- kept" % (known.problem and " (%s)" % known.problem)
        entry["stale_children"] = discover_stale_scratchpad_children(
            cp, now, min_age_days=child_min_age_days, proc_dir=proc_dir)
        return entry
    if uuid and entry["age_days"] >= min_age_days:
        # #1506: old here, but its transcript or its other folder may be newer
        try:
            last = max([known.written(uuid)] + [_scratch_stat(d)[1] for d in
                                                cli_scratch_names.folders_of(cp, cwd_key, uuid)])
        except OSError as e:
            entry["reason"] = "could not stat: %s" % e
            return entry
        entry["age_days"] = (now - last) / 86400.0
    if entry["age_days"] < min_age_days:
        entry["reason"] = "too recent (%.1fd < %sd)" % (entry["age_days"], min_age_days)
        return entry
    return entry   # reason stays None -- dead + old -> genuine candidate


def scratch_session_live_recheck(path, home=None, now=None, proc_dir=None,
                                 child_min_age_days=None, known=None) -> bool:
    """TOCTOU pre-delete liveness re-check for the disk-guard scratch drain
    executor (#863 review 4). Returns True (REFUSE the delete) iff `path` is a
    `<cwd_key>/<session-uuid>` per-session scratch dir that is now LIVE or
    UNDETERMINABLE (`_session_liveness` != dead) -- a session that raced live
    (a `claude --resume <uuid>`) since plan time. A path that is NOT a
    per-session uuid dir returns False (a whole-cwd-key / loose-file / wt-* /
    tmp-stray delete is out of scope here and proceeds). Fail-safe: for a uuid
    path, any error -> True (KEEP). #1195 item 5: a `<uuid>/scratchpad/<child>`
    is refused when it was read/written within the child floor or is held open
    since the plan (`cli_scratch_use.child_in_use`). #1195 item 7: the floor is
    `child_min_age_days` when given (the floor the plan used), else the 2-day
    default."""
    import time as _time
    now = _time.time() if now is None else now
    try:
        p = Path(path)
        if p.parent.name == "scratchpad" and cli_scratch_names.is_session_dir(p.parent.parent):
            floor = (child_min_age_days if child_min_age_days is not None
                     else SCRATCHPAD_CHILD_MIN_AGE_DAYS)
            return child_in_use(p, now, floor * 86400,
                                lambda c: _target_in_live_use(c, proc_dir=proc_dir))
        known = known or cli_scratch_names.Sessions(home)
        session = known.of(p)
        if session is None:
            return False
    except Exception:
        # Fable review 2 blue 2: a path we cannot even classify should
        # refuse the delete (fail-safe KEEP), not allow it.
        return True
    try:
        return _session_liveness(p, *session, home, now, proc_dir, known) != _SESS_DEAD
    except Exception:
        return True


def _remove_empty_cwd_key_dirs(cwd_key_dirs, uid=None, dry_run=False):
    """rmdir each EMPTY cwd-key dir in `cwd_key_dirs` (absolute paths) -- the
    dirs a session was ACTUALLY removed from THIS run, never an unrelated empty
    dir (#863 review 3; the #355 "created seconds ago must stay protected"
    principle). Empty only, never recursive, never a symlink, only THIS
    account's own dirs. Returns result rows for logging; a `(dry-run)` row acts
    on nothing."""
    uid = os.getuid() if uid is None else uid
    out = []
    for d in sorted(set(str(x) for x in cwd_key_dirs)):
        p = Path(d)
        try:
            if p.is_symlink() or not p.is_dir():
                continue
            if os.stat(str(p)).st_uid != uid:
                continue
            if any(True for _ in os.scandir(p)):
                continue   # not empty -- a live/other session still lives here
        except OSError:
            continue
        row = {"path": str(p), "size": 0, "removed": False,
               "reason": "empty cwd-key dir"}
        if dry_run:
            row["reason"] = "empty cwd-key dir (dry-run)"
            out.append(row)
            continue
        try:
            os.rmdir(p)
            row["removed"] = True
            row["reason"] = "removed empty cwd-key dir"
        except OSError as e:
            row["reason"] = "empty cwd-key rmdir failed: %s" % e
        out.append(row)
    return out


def _classify_scratch_entry(p, now, min_age_days, proc_dir):
    """Shared per-entry safety classification for `discover_claude_scratch_
    candidates` (#355) AND `discover_stray_worktree_tmp_candidates` (#380) --
    the TWO discovery functions share this ONE implementation of every
    safety rule (symlink-never-followed, empty-tree mtime fallback,
    age-floor, live-process guard) so a future safety fix in one applies
    to both automatically; only the ROOT GLOB differs between the two
    callers, never the per-entry logic. Returns `{"path", "reason", ...}`,
    `reason` is `None` for a genuine candidate."""
    entry = {"path": str(p), "reason": None}
    if p.is_symlink():
        entry["reason"] = "symlink entry -- never followed, never deleted through"
        return entry
    try:
        # `_scratch_stat` carries the #355 adversarial-review finding-1 empty-
        # tree mtime fallback (an empty <cwd>/<session>/scratchpad the harness
        # pre-creates must never read as "infinitely stale") -- shared with the
        # #863 per-session classifier.
        size_bytes, newest_mtime = _scratch_stat(p)
    except OSError as e:
        entry["reason"] = "could not stat: %s" % e
        return entry
    entry["size"] = size_bytes
    age_days = (now - newest_mtime) / 86400.0
    entry["age_days"] = age_days
    if age_days < min_age_days:
        entry["reason"] = "too recent (%.1fd < %sd)" % (age_days, min_age_days)
        return entry
    if _target_in_live_use(p, proc_dir=proc_dir):
        entry["reason"] = "in live use (or undeterminable) -- skipped"
        return entry
    return entry   # reason stays None -- genuine candidate


# --- Stray worktree tmp sweep (#380) -----------------------------------
# The ticket names `/tmp/wt-*` as a litter shape observed on gk/subdev
# (~1GB gk, 6x per subdev account) alongside .claude/worktrees leaks -- a
# DIFFERENT root than #355's own `/tmp/claude-<uid>/` scope
# (`_claude_scratch_root`), which never lists a bare top-level `/tmp/wt-*`
# entry at all. What genuinely GENERATES this shape on gk/subdev could
# NOT be confirmed from dev1 alone (no ssh access; dev1 itself has zero
# `/tmp/wt-*` entries right now -- see the #380 design comment for what
# was and was not confirmed, incl. a grep of this repo's own code and the
# installed Claude Code binary's strings, neither of which found a
# `wt-`-prefixed tmpdir generator). Rather than wait on an unconfirmed
# origin, this sweep is GENERIC by PATTERN (not by origin): any top-level
# `<tmp_dir>/wt-*` entry owned by the current uid is classified with the
# EXACT SAME safety criteria #355's own scratch sweep already uses
# (`_classify_scratch_entry`) -- symlink-never-followed, empty-tree
# mtime fallback, age floor, live-process guard. An empty match on dev1
# costs nothing; if the shape is confirmed live on gk/subdev at the next
# push, this genuinely reclaims it there.

def discover_stray_worktree_tmp_candidates(tmp_dir=None, uid=None, now=None,
                                           min_age_days=None, proc_dir=None):
    """Every top-level `<tmp_dir>/wt-*` entry OWNED by THIS account --
    #380. Same shape/return as `discover_claude_scratch_candidates`, same
    safety rules via the shared `_classify_scratch_entry` helper -- this
    function supplies only a DIFFERENT glob root, never different safety
    logic. Ownership is checked via `os.lstat` (never following a
    symlink) BEFORE classification, so a foreign-uid `wt-*` entry is
    never even listed, let alone touched -- mirrors #355's own
    `_claude_scratch_root` double-check (name AND ownership), just with
    no fixed name to check since `wt-*` is a bare prefix any user on a
    shared box could create."""
    import time as _time
    now = _time.time() if now is None else now
    min_age_days = _min_age_days_env(min_age_days, "AIRULESET_CLAUDE_SCRATCH_MIN_AGE_DAYS",
                                     CLAUDE_SCRATCH_MIN_AGE_DAYS_DEFAULT)
    uid = os.getuid() if uid is None else uid
    root = Path(tmp_dir) if tmp_dir else Path("/tmp")

    if not root.is_dir():
        return []
    try:
        candidates = sorted(root.glob("wt-*"))
    except OSError as e:
        return [{"path": None, "reason": "could not list %s: %s" % (root, e)}]

    out = []
    for p in candidates:
        try:
            lst = os.lstat(str(p))
        except OSError:
            continue   # gone between glob and lstat -- nothing to report
        if lst.st_uid != uid:
            continue   # never even classify a foreign-owned wt-* entry
        out.append(_classify_scratch_entry(p, now, min_age_days, proc_dir))

    return out


def _log_claude_scratch_results(results, log_path, now, dry_run: bool):
    import time as _time
    lines = []
    ts = _time.strftime("%Y-%m-%dT%H:%M:%SZ", _time.gmtime(now))
    for r in results:
        if r.get("path") is None:
            lines.append("%s ERROR %s" % (ts, r.get("reason", "")))
            continue
        if dry_run:
            tag = "WOULD-REMOVE" if not r.get("reason") or "dry" in r.get("reason", "") else "SKIP"
        else:
            tag = "REMOVED" if r.get("removed") else "SKIP"
        size = r.get("size")
        size_txt = " size=%s" % _human_size(size) if size is not None else ""
        lines.append("%s %s %s%s -- %s" % (
            ts, tag, r.get("path"), size_txt, r.get("reason", "")))
    if not lines:
        return
    try:
        Path(log_path).parent.mkdir(parents=True, exist_ok=True)
        with open(log_path, "a") as f:
            f.write("\n".join(lines) + "\n")
    except OSError as e:
        print("  claude-scratch-sweep: could not write log %s: %s" % (log_path, e), file=sys.stderr)


def sweep_claude_scratch(tmp_dir=None, uid=None, dry_run: bool = False,
                         now=None, log_path=None, state_path=None,
                         force: bool = False, min_age_days=None,
                         candidates=None, proc_dir=None, home=None):
    """Reclaim every stale claude scratch/tmp path EITHER
    `discover_claude_scratch_candidates` (#355, every `claude-<uid>/*` root, #1393) OR
    `discover_stray_worktree_tmp_candidates` (#380, top-level `/tmp/wt-*`)
    classifies as a genuine candidate (`reason is None`). Re-verifies
    "still not a symlink, still exists, still not in live use"
    immediately before EACH delete (a TOCTOU re-check), rather than
    trusting discovery-time state.

    #380: the two discovery sources are combined the SAME way
    `sweep_stale_worktrees` already combines `discover_stale_worktrees` +
    `discover_orphaned_worktree_branches` -- if EITHER raises, nothing from
    EITHER source is trusted (a partial discovery is not safer than none);
    #1355: each row's `stale_children` (a LIVE session's unused scratchpad
    children) are candidates too, re-checked by `refused_at_act`.

    Cadence-gated via its own state file, mirroring #315/#345/the CLI-
    version sweep exactly -- never leans on the 60s watchdog timer
    (FREEZE: no new job). `force=True` (the CLI's own manual invocation) or
    `dry_run=True` always bypasses the gate."""
    import time as _time
    now = _time.time() if now is None else now
    log_path = Path(log_path) if log_path else CLAUDE_SCRATCH_LOG_PATH
    state_path = Path(state_path) if state_path else CLAUDE_SCRATCH_STATE_PATH

    if not force and not dry_run:
        try:
            st = json.loads(state_path.read_text())
            last = float(st.get("last_run", 0))
        except (OSError, ValueError, TypeError, json.JSONDecodeError):
            last = 0
        if last > now:
            last = 0
        interval = CLAUDE_SCRATCH_MIN_INTERVAL_S
        try:
            interval = int(os.environ.get("AIRULESET_CLAUDE_SCRATCH_SWEEP_INTERVAL_S", interval))
        except ValueError:
            interval = CLAUDE_SCRATCH_MIN_INTERVAL_S
        if now - last < interval:
            return []

    results = []
    discovery_failed = False
    if candidates is None:
        try:
            candidates = discover_claude_scratch_candidates(
                tmp_dir, uid=uid, now=now, min_age_days=min_age_days,
                proc_dir=proc_dir, home=home)
            candidates = candidates + discover_stray_worktree_tmp_candidates(
                tmp_dir, uid=uid, now=now, min_age_days=min_age_days, proc_dir=proc_dir)
        except Exception as e:
            candidates = []
            discovery_failed = True
            results.append({"path": None, "removed": False,
                            "reason": "discovery error: %s" % e})
    candidates = expand_live_children(candidates)   # #1355: a live session's stale children
    for c in candidates:
        entry = dict(c)
        entry["removed"] = False
        if c.get("path") is None:
            results.append(entry)
            continue
        if c.get("reason"):
            results.append(entry)
            continue
        if dry_run:
            entry["reason"] = "would remove (dry-run)"
            results.append(entry)
            continue

        p = Path(c["path"])
        try:
            if p.is_symlink():
                entry["reason"] = "symlink entry -- refused (re-checked before delete)"
                results.append(entry)
                continue
            if not p.exists():
                entry["reason"] = "already gone"
                results.append(entry)
                continue
            if refused_at_act(c, p, now, proc_dir, _target_in_live_use) or (
                    "uuid" in c and scratch_session_live_recheck(p, home, now, proc_dir)):
                entry["reason"] = "in live use (or undeterminable) -- refused (re-checked before delete)"
                results.append(entry)
                continue
            if p.is_dir():
                shutil.rmtree(p)
            else:
                p.unlink()
            entry["removed"] = True
            entry["reason"] = "removed"
        except OSError as e:
            entry["reason"] = "delete failed: %s" % e
        results.append(entry)

    # #863: a cwd-key dir emptied by sweeping its LAST dead session is inode
    # litter -- rmdir it (empty only, and ONLY a cwd-key a per-session subtree
    # was ACTUALLY removed from THIS run, never an unrelated empty dir -- #355
    # "created seconds ago must stay protected", review 3). Skipped in dry-run;
    # never on a discovery failure (nothing was swept from the scratch root).
    if not dry_run and not discovery_failed:
        removed_ck_dirs = {str(Path(r["path"]).parent) for r in results
                           if r.get("removed") and r.get("uuid") and r.get("path")}
        if removed_ck_dirs:
            results.extend(_remove_empty_cwd_key_dirs(removed_ck_dirs, uid=uid,
                                                      dry_run=dry_run))

    _log_claude_scratch_results(results, log_path, now, dry_run)

    if not dry_run and not discovery_failed:
        try:
            state_path.parent.mkdir(parents=True, exist_ok=True)
            state_path.write_text(json.dumps({"last_run": now}))
        except OSError as e:
            print("  claude-scratch-sweep: could not write state %s: %s" % (state_path, e), file=sys.stderr)

    return results


def cmd_sweep_claude_scratch(args):
    """`airuleset.py sweep-claude-scratch [--dry-run] [--min-age-days N]` --
    manual/testable entry point for the #355 scratch/tmp sweep. Always
    `force=True` (bypasses the cadence gate that guards the automatic
    install/push wiring)."""
    print("airuleset sweep-claude-scratch")
    print("=" * 50)
    dry_run = bool(getattr(args, "dry_run", False))
    min_age_days = getattr(args, "min_age_days", None)
    results = sweep_claude_scratch(dry_run=dry_run, force=True, min_age_days=min_age_days)
    for r in results:
        if r.get("path") is None:
            print("  ERROR: %s" % r.get("reason", ""))
            continue
        acted = (str(r.get("reason", "")).startswith("would remove")
                if dry_run else bool(r.get("removed")))
        if acted:
            tag = "WOULD REMOVE" if dry_run else "REMOVED"
        else:
            tag = "skip"
        print("  %s: %s -- %s" % (tag, r["path"], r.get("reason", "")))
    acted_rows = [r for r in results
                 if (str(r.get("reason", "")).startswith("would remove")
                     if dry_run else r.get("removed"))]
    total = sum(r.get("size", 0) or 0 for r in acted_rows)
    print()
    verb = "would be " if dry_run else ""
    print("%d claude scratch path(s) %sremoved, %s %sreclaimed." % (
        len(acted_rows), verb, _human_size(total), verb))
    print("Log: %s" % CLAUDE_SCRATCH_LOG_PATH)


# --- Stray tempfile.mkdtemp litter sweep (#513) ----------------------------
# The batch-38 ENOSPC (`mkdtemp` `/tmp/tmpuoq3_vff`, tests/conftest.py's own
# `TemporaryDirectory()` fixture) was NOT inode/space exhaustion (44% inodes,
# 20G free) -- it was the ext4 htree DIRECTORY-INDEX cap: a `/tmp` holding
# 500k+ direntries returns ENOSPC on the next `mkdtemp` in `/tmp` even with
# free space/inodes (explains the transient "isolated rerun green"). Live on
# dev1: 503,113 uid-owned `tmp[a-z0-9_]{8}` entries, aged days -- test runs'
# own leaked `tempfile.mkdtemp`/`mkstemp` scratch. `sweep_claude_scratch`
# only targets the `claude-<uid>/*` roots + `/tmp/wt-*`, never these. This is the
# same discovery/action-split, own-log+state, cadence-gated shape, but with
# THREE deliberate differences forced by scale + breadth:
#   - the precise Python-tempfile signature regex `^tmp[a-z0-9_]{8}$` (NOT
#     a bare `tmp*` glob -- that also matches tmux-*, tmp.* and any app's
#     tempfile) + uid-ownership = "clearly-owned stale artifact" (constraint #3);
#   - a SINGLE inverted /proc live-use scan (`_scan_live_tmp_tops`) instead of
#     `_target_in_live_use` PER entry (500k x a full /proc walk is infeasible),
#     and TOP-LEVEL mtime for age instead of a recursive `_dir_stats` walk;
#   - REPORT-ONLY by default (a loud count/reclaimable summary), live delete
#     only under AIRULESET_TMP_PYTEST_RECLAIM_LIVE=1 -- mirrors the transcript
#     `AIRULESET_TRANSCRIPT_COMPRESS_LIVE=1` gate for a new broad destructive
#     sweep, so the supervisor reviews the report before any reclaim runs.

# Python's `tempfile._RandomNameSequence` alphabet is EXACTLY
# lowercase+digits+underscore, 8 chars -- so `^tmp[a-z0-9_]{8}$` is the
# precise signature of a `tempfile.mkdtemp`/`mkstemp` name and excludes
# `tmux-*` (dash), `tmp.*` (mktemp-shell dot), `tmpc` etc. by construction.
_TMP_MKDTEMP_RX = re.compile(r"^tmp[a-z0-9_]{8}$")
TMP_STRAY_LOG_PATH = CLAUDE_DIR / "tmp-stray-sweep.log"
TMP_STRAY_STATE_PATH = CLAUDE_DIR / "tmp-stray-sweep-state.json"
TMP_STRAY_MIN_INTERVAL_S = 24 * 3600       # env AIRULESET_TMP_STRAY_SWEEP_INTERVAL_S
TMP_STRAY_MAX_SCAN_DEFAULT = 20000         # env AIRULESET_TMP_STRAY_MAX_SCAN -- per-run classify cap
TMP_STRAY_LIVE_ENV = "AIRULESET_TMP_PYTEST_RECLAIM_LIVE"


def _scan_live_tmp_tops(tmp_dir=None, proc_dir=None):
    """ONE /proc pass -> the set of TOP-LEVEL `<tmp_dir>/<child>` paths any
    live process currently references (cwd/exe/any open fd points at or
    inside them). This inverts `_target_in_live_use` (which walks all of
    /proc PER target -- infeasible for 500k candidates): scan /proc once,
    membership-test each candidate against the returned set. Returns None
    when liveness cannot be determined -- the caller treats None as 'every
    candidate is in live use' (fail-safe), exactly `_target_in_live_use`'s
    own total-failure contract.

    None on TOTAL failure (no /proc, unreadable /proc dir) AND on TOTAL
    LOCKOUT (#513 adversarial-review MAJOR-1): pids were listed but NOT A
    SINGLE cwd/exe/fd link was readable across ALL of them -- a hardened
    /proc (`hidepid=2`) where this account can see no process's links at
    all, so an empty result would be a FALSE 'nothing live' rather than a
    real one. Returning None there fails safe (skip everything) instead of
    reclaiming a dir some unreadable process is using.

    Accepted residual (identical to `_target_in_live_use`'s own): a PARTIAL
    lockout -- a FOREIGN-uid process (whose `/proc/<pid>/fd` this account
    cannot read) holding one of THIS uid's `tmp[a-z0-9_]{8}` dirs open --
    is not detected, so under live=True that aged dir could be reclaimed
    while the foreign process holds it. Bounded harm: deletion is uid-gated
    so only THIS account's own dirs are ever touched and this account's OWN
    pids ARE readable (so its own currently-open tempdirs stay protected);
    the foreign holder's open fd survives the unlink on Linux (it keeps
    working on the now-unlinked inode); and the default is report-only."""
    tmp_root = os.path.realpath(str(tmp_dir)) if tmp_dir else "/tmp"
    prefix = tmp_root.rstrip("/") + os.sep
    proc = Path(proc_dir) if proc_dir is not None else Path("/proc")
    if not proc.is_dir():
        return None
    try:
        pids = [p for p in os.listdir(proc) if p.isdigit()]
    except OSError:
        return None
    tops = set()
    reads_ok = 0        # any successful cwd/exe/fd readlink at all (#513 MAJOR-1)

    def _consider(link):
        if link == tmp_root or link.startswith(prefix):
            rest = link[len(prefix):] if link.startswith(prefix) else ""
            first = rest.split(os.sep, 1)[0] if rest else ""
            if first:
                tops.add(prefix + first)

    for pid in pids:
        pdir = proc / pid
        for name in ("cwd", "exe"):
            try:
                link = os.readlink(pdir / name)
            except OSError:
                continue     # a vanished/foreign-uid pid -- skip it, never guess
            reads_ok += 1
            _consider(link)
        try:
            fds = os.listdir(pdir / "fd")
        except OSError:
            continue
        for fd in fds:
            try:
                link = os.readlink(pdir / "fd" / fd)
            except OSError:
                continue
            reads_ok += 1
            _consider(link)
    if pids and reads_ok == 0:
        return None          # total lockout -- undeterminable, fail safe
    return tops


def discover_stray_tmp_candidates(tmp_dir=None, uid=None, now=None,
                                  min_age_days=None, proc_dir=None, max_scan=None):
    """Classify `<tmp_dir>/tmp[a-z0-9_]{8}` entries owned by THIS uid.
    ONE `os.scandir` pass: counts EVERY name-regex match (`total_matched`,
    the loud problem size), and for up to `max_scan` of them records a row
    `{path, reason, size?, age_days?}` (`reason` None = genuine candidate).
    Safety quad-gate per entry: precise tempfile regex (already matched) +
    uid-owned + symlink-refused + top-level mtime age >= floor + not in the
    `_scan_live_tmp_tops` live set. Returns
    `{total_matched, examined:[rows], capped}` (+ `examined_error: True`
    only when the top-level `os.scandir` itself failed)."""
    import time as _time
    now = _time.time() if now is None else now
    min_age_days = _min_age_days_env(min_age_days, "AIRULESET_CLAUDE_SCRATCH_MIN_AGE_DAYS",
                                     CLAUDE_SCRATCH_MIN_AGE_DAYS_DEFAULT)
    uid = os.getuid() if uid is None else uid
    tmp_dir = Path(tmp_dir) if tmp_dir else Path("/tmp")
    max_scan = TMP_STRAY_MAX_SCAN_DEFAULT if max_scan is None else max_scan
    result = {"total_matched": 0, "examined": [], "capped": False}
    if not tmp_dir.is_dir():
        return result
    tmp_root = os.path.realpath(str(tmp_dir))
    live_tops = _scan_live_tmp_tops(tmp_dir, proc_dir)
    min_age_s = min_age_days * 86400.0
    try:
        scanner = os.scandir(tmp_dir)
    except OSError as e:
        # #513 adversarial-review MINOR: mark the discovery as errored so
        # sweep_stray_tmp does NOT advance its 24h cadence state on a total
        # scan failure (it would otherwise suppress a retry for a day).
        result["examined_error"] = True
        result["examined"].append({"path": None, "reason": "could not scandir %s: %s" % (tmp_dir, e)})
        return result
    with scanner:
        for e in scanner:
            name = e.name
            if not _TMP_MKDTEMP_RX.match(name):
                continue
            result["total_matched"] += 1
            if len(result["examined"]) >= max_scan:
                result["capped"] = True
                continue        # keep counting the true total; stop classifying
            row = {"path": e.path, "reason": None}
            result["examined"].append(row)
            try:
                if e.is_symlink():
                    row["reason"] = "symlink -- never followed, never deleted through"
                    continue
                st = e.stat(follow_symlinks=False)
            except OSError as ex:
                row["reason"] = "could not stat: %s" % ex
                continue
            if st.st_uid != uid:
                row["reason"] = "owned by another uid -- never touched"
                continue
            age_s = now - st.st_mtime
            row["age_days"] = age_s / 86400.0
            if st.st_mtime > now or age_s < min_age_s:
                row["reason"] = "too recent (%.1fd < %sd)" % (row["age_days"], min_age_days)
                continue
            live_key = os.path.join(tmp_root, name)
            if live_tops is None or live_key in live_tops:
                row["reason"] = "in live use (or undeterminable) -- skipped"
                continue
            # reason stays None -- genuine candidate
    return result


def _log_tmp_stray_summary(summary, log_path, now):
    import time as _time
    ts = _time.strftime("%Y-%m-%dT%H:%M:%SZ", _time.gmtime(now))
    line = ("%s total_matched=%d classified=%d reclaimable=%d removed=%d "
            "in_use=%d too_recent=%d capped=%s live=%s"
            % (ts, summary["total_matched"], summary["classified"],
               summary["reclaimable"], summary["removed"], summary["in_use"],
               summary["too_recent"], summary["capped"], summary["live"]))
    try:
        Path(log_path).parent.mkdir(parents=True, exist_ok=True)
        with open(log_path, "a") as f:
            f.write(line + "\n")
    except OSError as e:
        print("  tmp-stray-sweep: could not write log %s: %s" % (log_path, e), file=sys.stderr)


def sweep_stray_tmp(tmp_dir=None, uid=None, dry_run: bool = False, now=None,
                    log_path=None, state_path=None, force: bool = False,
                    min_age_days=None, proc_dir=None, max_scan=None, live=None):
    """Reclaim aged, uid-owned `tempfile.mkdtemp/mkstemp` litter
    (`/tmp/tmp[a-z0-9_]{8}`) -- the ext4 htree ENOSPC source (#513).

    REPORT-ONLY by default: deletion runs ONLY when `live` is True (from
    `AIRULESET_TMP_PYTEST_RECLAIM_LIVE=1` when `live` is left None) AND not
    `dry_run` -- mirrors the transcript-compress LIVE gate. Re-verifies
    "still not a symlink, still exists, still uid-owned, still not in live
    use" immediately before EACH delete (a TOCTOU re-check via a fresh
    `_scan_live_tmp_tops`). Cadence-gated via its own state file; `force`
    or `dry_run` bypasses the gate. Returns a SUMMARY dict (never a row per
    entry -- 500k rows is not a report)."""
    import time as _time
    now = _time.time() if now is None else now
    log_path = Path(log_path) if log_path else TMP_STRAY_LOG_PATH
    state_path = Path(state_path) if state_path else TMP_STRAY_STATE_PATH
    if live is None:
        live = os.environ.get(TMP_STRAY_LIVE_ENV) == "1"
    uid = os.getuid() if uid is None else uid

    if not force and not dry_run:
        try:
            st = json.loads(state_path.read_text())
            last = float(st.get("last_run", 0))
        except (OSError, ValueError, TypeError, json.JSONDecodeError):
            last = 0
        if last > now:
            last = 0
        interval = TMP_STRAY_MIN_INTERVAL_S
        try:
            interval = int(os.environ.get("AIRULESET_TMP_STRAY_SWEEP_INTERVAL_S", interval))
        except ValueError:
            interval = TMP_STRAY_MIN_INTERVAL_S
        if now - last < interval:
            return {"total_matched": 0, "classified": 0, "reclaimable": 0,
                    "removed": 0, "in_use": 0, "too_recent": 0, "capped": False,
                    "live": live, "reclaimed_bytes": 0, "skipped_cadence": True}

    disc = discover_stray_tmp_candidates(tmp_dir, uid=uid, now=now,
                                         min_age_days=min_age_days, proc_dir=proc_dir,
                                         max_scan=max_scan)
    examined = [r for r in disc["examined"] if r.get("path") is not None]
    genuine = [r for r in examined if r.get("reason") is None]
    in_use = sum(1 for r in examined if "in live use" in str(r.get("reason", "")))
    too_recent = sum(1 for r in examined if "too recent" in str(r.get("reason", "")))
    summary = {"total_matched": disc["total_matched"], "classified": len(examined),
               "reclaimable": len(genuine), "removed": 0, "in_use": in_use,
               "too_recent": too_recent, "capped": disc["capped"], "live": live,
               "reclaimed_bytes": 0}

    if live and not dry_run and genuine:
        live_tops = _scan_live_tmp_tops(tmp_dir, proc_dir)
        for r in genuine:
            p = Path(r["path"])
            try:
                if p.is_symlink() or not p.exists():
                    continue
                lst = os.lstat(str(p))
                if lst.st_uid != uid:
                    continue
                key = os.path.realpath(str(p))
                if live_tops is None or key in live_tops:
                    continue      # raced into live use since discovery -- refuse
                # #513 adversarial-review NIT: a directory's own st_size is
                # the ~4KB dir-entry, not the tree it holds. Measure the real
                # recursive size just before removing (bounded -- only the
                # genuine, <= max_scan reclaimables, and only under live=True).
                if p.is_dir():
                    sz = _dir_stats(p)[0]
                    shutil.rmtree(p)
                else:
                    try:
                        sz = lst.st_size
                    except OSError:
                        sz = 0
                    p.unlink()
                summary["removed"] += 1
                summary["reclaimed_bytes"] += sz
            except OSError as e:
                print("  tmp-stray-sweep: delete failed %s: %s" % (p, e), file=sys.stderr)

    _log_tmp_stray_summary(summary, log_path, now)
    if not dry_run and not disc.get("examined_error"):
        try:
            state_path.parent.mkdir(parents=True, exist_ok=True)
            state_path.write_text(json.dumps({"last_run": now}))
        except OSError as e:
            print("  tmp-stray-sweep: could not write state %s: %s" % (state_path, e), file=sys.stderr)
    return summary


def cmd_sweep_stray_tmp(args):
    """`airuleset.py sweep-stray-tmp [--dry-run] [--min-age-days N]` --
    manual entry point for the #513 stray-tempfile sweep. Always
    `force=True`. REPORT-ONLY unless AIRULESET_TMP_PYTEST_RECLAIM_LIVE=1 is
    set (loud instruction printed when it is not)."""
    print("airuleset sweep-stray-tmp")
    print("=" * 50)
    dry_run = bool(getattr(args, "dry_run", False))
    min_age_days = getattr(args, "min_age_days", None)
    s = sweep_stray_tmp(dry_run=dry_run, force=True, min_age_days=min_age_days)
    print("  matched (total tmp[a-z0-9_]{8} entries):  %d" % s["total_matched"])
    print("  classified this run:                      %d%s"
          % (s["classified"], "  (CAPPED -- more remain for next run)" if s["capped"] else ""))
    print("  reclaimable (aged, uid-owned, not live):  %d" % s["reclaimable"])
    print("  in live use / too recent (kept):          %d / %d" % (s["in_use"], s["too_recent"]))
    if s["live"]:
        print("  REMOVED: %d (%s reclaimed)" % (s["removed"], _human_size(s["reclaimed_bytes"])))
    else:
        print("  REPORT-ONLY: nothing deleted. Set %s=1 to reclaim live."
              % TMP_STRAY_LIVE_ENV)
    print("Log: %s" % TMP_STRAY_LOG_PATH)


# --- Stray hook-state litter sweep: /tmp/airuleset-* (#548) -----------------
# The SIBLING of `sweep_stray_tmp` above, for the OTHER half of the dev1
# inode-exhaustion incident: 136,516 `/tmp/airuleset-*` entries (measured
# 2026-08-18) -- per-session hook state (dedup/poll/block-count markers, run
# files, plus test-suite `mkdtemp(prefix="airuleset-...")` dirs), which mostly
# HARDCODE `/tmp/airuleset-*` (e.g. block-main-implementation.sh's
# `RUN_FILE="/tmp/airuleset-main-bash-run-<sid>"`, 46k on dev1) so the #548 CORE
# TMPDIR redirect never catches them. Dead sessions leave them forever; nothing
# fleet-wide reaped them (#494's age-reclaim lives only in a test helper).
# `sweep_stray_tmp`'s `^tmp[a-z0-9_]{8}$` regex never matches them; job 22
# (`cleanup_stale_exec_markers`) covers only the 2 EXEC-PERMISSION prefixes.
#
# SAME proven quad-gate as `sweep_stray_tmp` (precise-prefix + uid-owned +
# symlink-refused + top-mtime age >= floor + `_scan_live_tmp_tops` single
# inverted /proc scan) + a TOCTOU re-check before EACH delete. TWO deliberate
# differences from the tmp* sibling:
#   - the age FLOOR defaults to 3 DAYS (not 7): a live session re-writes its
#     hook state within minutes, so a 3-day-old marker is overwhelmingly a dead
#     session's -- the mtime gate IS the liveness signal here (a state file is
#     NOT held open by its live session, so the /proc scan only backstops a
#     mid-write file, which is <3d anyway);
#   - the EXEC-PERMISSION marker families (`airuleset-main-exec-*`,
#     `airuleset-fable-exec-*`) are EXCLUDED outright -- job 22 owns them with a
#     per-file live-SESSION check (revoking a live session's deliberately
#     granted exec exception mid-work is the one hazard mtime alone can't gate).
#   Reaps FILES and DIRS both (markers are files; `mkdtemp(prefix=)` state is a
#   dir). Regular-file/dir only via `os.lstat`, NEVER a content read (#409 FIFO
#   lesson -- this reaper never opens a candidate at all).

_AIRULESET_STATE_RX = re.compile(r"^airuleset-")
# Excluded families -- everything here shares the ONE property mtime alone
# cannot gate: a LIVE session/subagent can HOLD one for arbitrarily long while
# its mtime stays frozen, so reaping it at >3d would revoke a still-needed
# grant. A prefix match (not a bare `-exec-`/`-bgtasks-` substring) so an
# unrelated future `airuleset-execution-*` is unaffected.
#   - `airuleset-main-exec-`/`airuleset-fable-exec-`: the exec-permission
#     markers job 22 (`cleanup_stale_exec_markers`) reaps with a per-file
#     live-SESSION check (revoking a live session's exec exception mid-work).
#   - `airuleset-bgtasks-`: the #28 bg-work gate ledger
#     (`post-record-subagent-bg-launch.sh` writes it; `subagent-stop-check-
#     bg-work.sh` reads it to BLOCK a subagent stop while its bg task is live).
#     Its mtime FREEZES at bg-launch and is never refreshed while blocking, so a
#     long-lived (>3d) subagent still holding a live bg task would have its gate
#     ledger reaped, defeating the gate (#548 review B-MINOR). Practical harm is
#     ~nil (subagents are short-lived) but the exclusion keeps the safety
#     symmetry with the exec markers.
AIRULESET_STATE_EXCLUDE_PREFIXES = ("airuleset-main-exec-", "airuleset-fable-exec-",
                                    "airuleset-bgtasks-")
AIRULESET_STATE_LOG_PATH = CLAUDE_DIR / "airuleset-state-sweep.log"
AIRULESET_STATE_STATE_PATH = CLAUDE_DIR / "airuleset-state-sweep-state.json"
AIRULESET_STATE_MIN_INTERVAL_S = 24 * 3600     # env AIRULESET_STATE_SWEEP_INTERVAL_S
AIRULESET_STATE_MIN_AGE_DAYS_DEFAULT = 3       # env AIRULESET_STATE_MIN_AGE_DAYS
AIRULESET_STATE_MAX_SCAN_DEFAULT = 20000       # per-run classify cap
AIRULESET_STATE_LIVE_ENV = "AIRULESET_STATE_RECLAIM_LIVE"


def _is_excluded_airuleset_state(name):
    return any(name.startswith(p) for p in AIRULESET_STATE_EXCLUDE_PREFIXES)


def discover_stray_airuleset_state_candidates(tmp_dir=None, uid=None, now=None,
                                              min_age_days=None, proc_dir=None,
                                              max_scan=None):
    """Classify `<tmp_dir>/airuleset-*` entries owned by THIS uid, EXCLUDING the
    exec-permission marker families. Same ONE-`os.scandir`-pass + `{total_matched,
    examined:[rows], capped}` return shape as `discover_stray_tmp_candidates`;
    `reason` None = genuine candidate. Reaps both files and dirs."""
    import time as _time
    now = _time.time() if now is None else now
    min_age_days = _min_age_days_env(min_age_days, "AIRULESET_STATE_MIN_AGE_DAYS",
                                     AIRULESET_STATE_MIN_AGE_DAYS_DEFAULT)
    uid = os.getuid() if uid is None else uid
    tmp_dir = Path(tmp_dir) if tmp_dir else Path("/tmp")
    max_scan = AIRULESET_STATE_MAX_SCAN_DEFAULT if max_scan is None else max_scan
    result = {"total_matched": 0, "examined": [], "capped": False}
    if not tmp_dir.is_dir():
        return result
    tmp_root = os.path.realpath(str(tmp_dir))
    live_tops = _scan_live_tmp_tops(tmp_dir, proc_dir)
    min_age_s = min_age_days * 86400.0
    try:
        scanner = os.scandir(tmp_dir)
    except OSError as e:
        result["examined_error"] = True
        result["examined"].append({"path": None, "reason": "could not scandir %s: %s" % (tmp_dir, e)})
        return result
    with scanner:
        for e in scanner:
            name = e.name
            if not _AIRULESET_STATE_RX.match(name) or _is_excluded_airuleset_state(name):
                continue
            result["total_matched"] += 1
            if len(result["examined"]) >= max_scan:
                result["capped"] = True
                continue        # keep counting the true total; stop classifying
            row = {"path": e.path, "reason": None}
            result["examined"].append(row)
            try:
                if e.is_symlink():
                    row["reason"] = "symlink -- never followed, never deleted through"
                    continue
                st = e.stat(follow_symlinks=False)
            except OSError as ex:
                row["reason"] = "could not stat: %s" % ex
                continue
            if st.st_uid != uid:
                row["reason"] = "owned by another uid -- never touched"
                continue
            age_s = now - st.st_mtime
            row["age_days"] = age_s / 86400.0
            if st.st_mtime > now or age_s < min_age_s:
                row["reason"] = "too recent (%.1fd < %sd)" % (row["age_days"], min_age_days)
                continue
            live_key = os.path.join(tmp_root, name)
            if live_tops is None or live_key in live_tops:
                row["reason"] = "in live use (or undeterminable) -- skipped"
                continue
            # reason stays None -- genuine candidate
    return result


def _log_airuleset_state_summary(summary, log_path, now):
    import time as _time
    ts = _time.strftime("%Y-%m-%dT%H:%M:%SZ", _time.gmtime(now))
    line = ("%s total_matched=%d classified=%d reclaimable=%d removed=%d "
            "in_use=%d too_recent=%d capped=%s live=%s"
            % (ts, summary["total_matched"], summary["classified"],
               summary["reclaimable"], summary["removed"], summary["in_use"],
               summary["too_recent"], summary["capped"], summary["live"]))
    try:
        Path(log_path).parent.mkdir(parents=True, exist_ok=True)
        with open(log_path, "a") as f:
            f.write(line + "\n")
    except OSError as e:
        print("  airuleset-state-sweep: could not write log %s: %s" % (log_path, e), file=sys.stderr)


def sweep_airuleset_state(tmp_dir=None, uid=None, dry_run: bool = False, now=None,
                          log_path=None, state_path=None, force: bool = False,
                          min_age_days=None, proc_dir=None, max_scan=None, live=None):
    """Reclaim aged, uid-owned `/tmp/airuleset-*` hook-state litter (>3d) --
    #548. REPORT-ONLY unless `live` is True (from `AIRULESET_STATE_RECLAIM_LIVE=1`
    when `live` is left None). Re-verifies "still not a symlink, still exists,
    still uid-owned, still not in live use" immediately before EACH delete (a
    TOCTOU re-check via a fresh `_scan_live_tmp_tops`). Cadence-gated via its own
    state file; `force`/`dry_run` bypasses the gate. Returns a SUMMARY dict
    (never a row per entry). Mirror of `sweep_stray_tmp`, for a DIFFERENT prefix
    + a 3d floor + files-and-dirs both."""
    import time as _time
    now = _time.time() if now is None else now
    log_path = Path(log_path) if log_path else AIRULESET_STATE_LOG_PATH
    state_path = Path(state_path) if state_path else AIRULESET_STATE_STATE_PATH
    if live is None:
        live = os.environ.get(AIRULESET_STATE_LIVE_ENV) == "1"
    uid = os.getuid() if uid is None else uid

    if not force and not dry_run:
        try:
            st = json.loads(state_path.read_text())
            last = float(st.get("last_run", 0))
        except (OSError, ValueError, TypeError, json.JSONDecodeError):
            last = 0
        if last > now:
            last = 0
        interval = AIRULESET_STATE_MIN_INTERVAL_S
        try:
            interval = int(os.environ.get("AIRULESET_STATE_SWEEP_INTERVAL_S", interval))
        except ValueError:
            interval = AIRULESET_STATE_MIN_INTERVAL_S
        if now - last < interval:
            return {"total_matched": 0, "classified": 0, "reclaimable": 0,
                    "removed": 0, "in_use": 0, "too_recent": 0, "capped": False,
                    "live": live, "reclaimed_bytes": 0, "skipped_cadence": True}

    disc = discover_stray_airuleset_state_candidates(
        tmp_dir, uid=uid, now=now, min_age_days=min_age_days, proc_dir=proc_dir,
        max_scan=max_scan)
    examined = [r for r in disc["examined"] if r.get("path") is not None]
    genuine = [r for r in examined if r.get("reason") is None]
    in_use = sum(1 for r in examined if "in live use" in str(r.get("reason", "")))
    too_recent = sum(1 for r in examined if "too recent" in str(r.get("reason", "")))
    summary = {"total_matched": disc["total_matched"], "classified": len(examined),
               "reclaimable": len(genuine), "removed": 0, "in_use": in_use,
               "too_recent": too_recent, "capped": disc["capped"], "live": live,
               "reclaimed_bytes": 0}

    if live and not dry_run and genuine:
        live_tops = _scan_live_tmp_tops(tmp_dir, proc_dir)
        for r in genuine:
            p = Path(r["path"])
            try:
                if p.is_symlink() or not p.exists():
                    continue
                lst = os.lstat(str(p))
                if lst.st_uid != uid:
                    continue
                key = os.path.realpath(str(p))
                if live_tops is None or key in live_tops:
                    continue      # raced into live use since discovery -- refuse
                if p.is_dir():
                    sz = _dir_stats(p)[0]
                    shutil.rmtree(p)
                else:
                    try:
                        sz = lst.st_size
                    except OSError:
                        sz = 0
                    p.unlink()
                summary["removed"] += 1
                summary["reclaimed_bytes"] += sz
            except OSError as e:
                print("  airuleset-state-sweep: delete failed %s: %s" % (p, e), file=sys.stderr)

    _log_airuleset_state_summary(summary, log_path, now)
    if not dry_run and not disc.get("examined_error"):
        try:
            state_path.parent.mkdir(parents=True, exist_ok=True)
            state_path.write_text(json.dumps({"last_run": now}))
        except OSError as e:
            print("  airuleset-state-sweep: could not write state %s: %s" % (state_path, e), file=sys.stderr)
    return summary


# --- Transcript gzip-at-rest retention (#410, split from #380 point 3) -----
# #376 force-set `cleanupPeriodDays=3650` fleet-wide, disabling Claude
# Code's own native transcript auto-delete (the previous 30-day default)
# with NOTHING wired in to replace what it used to (silently) do --
# ~/.claude/projects/**/*.jsonl now grows completely unbounded. This is
# the size-aware retention layer: gzip-at-rest for OLD top-level session
# transcripts -- NEVER deletes, fully reversible via a plain `gunzip`
# ("história nesmie miznúť" -- the user's own explicit requirement,
# 2026-08-11). Same sweep shape as #315/#345/#355 above (discovery
# separated from action, own log+state file, cadence-gated -- FREEZE: no
# new watchdog job, no new hook), wired as a non-fatal cmd_install() step
# plus a manual/testable CLI entry point.
#
# SCOPE (v1, #410): the MAIN (top-level, per-project) transcripts -- the
# direct *.jsonl children of a `~/.claude/projects/<encoded-cwd>/`
# directory, the exact population `/resume`/`claude --continue`/
# claude-history ever read. This is the DEFAULT (`include_subagents=False`)
# and is ALL the install-step report-only sweep ever touches.
#
# SCOPE (v2, #1117): the PRESSURE path (`disk_guard._plan_transcripts`)
# additionally passes `include_subagents=True`, which walks
# `<project>/<session>/subagents/**/*.jsonl` too. The v1 comment deferred
# this ("Revisit once real subagent-transcript disk pressure exists") on a
# 2026-08-12 dev1 census that found 0 reclaimable bytes; that pressure now
# exists -- the disk-guard auto-filed #1117 at 95% on odoo-gatekeeper,
# where a single long-lived supervisor session had accumulated 4.36 GB of
# subagent transcripts (3.05 GB > 7d) that no drain rung could reclaim.
# Each subagent file is its own never-`/resume`d agent, so the subagent
# leg drops ONLY the newest-per-dir protection; every other safety rule
# (symlink refusal, age floor, size floor, the /proc live-use check,
# never-follow-a-symlinked-dir) is reused unchanged. The v1 concern about
# ad-hoc `**/*.jsonl` corpus scanners was addressed by AUDITING every
# in-repo `subagents` reader (#1117):
#   - BOUNDED well under the 7d gzip floor, so a gzipped file is always
#     outside the window: `cli_model_audit` (2h), `cli_lane_liveness` /
#     `watchdog.transcripts.count_live_workers` / `_count_live_subagents`
#     (15min). `watchdog.transcripts.newest_subagent_transcript` is
#     additionally fail-safe (None when the newest is gzipped).
#   - `cli_authorship._worktree_subagent_transcript`: no explicit age
#     bound, but it fails CLOSED -- an all-gzipped (>= floor, idle) lane
#     yields None -> `session_model` UNKNOWN -> the dispatch gate refuses;
#     a LIVE lane always has a fresh plain `.jsonl`, so it is unaffected.
#   - ACCEPTED RESIDUAL (pre-existing, NOT introduced here): `burn.scan`'s
#     mtime window is 7d and it is not gz-aware. On a WORKSTATION (7d
#     floor -- gk/dev1/controller) a gzipped file is >= 7d = outside the
#     window, so burn is unaffected. On a SHARED-STREAM box (2d floor) a
#     2-7d file can be gzipped yet still inside burn's window, so burn
#     under-reports it -- but MAIN transcripts already gzip at that same
#     2d floor (#925), so this gap pre-dates #1117; #1117 only widens it
#     to subagent spend. A gz-aware `burn.scan` is a separate follow-up.
#   - `scripts/measure_question_quality_baseline.py`: a one-shot
#     #95-item-9 REPLAY baseline (already run), read-only, not runtime --
#     gz-blind + unbounded, so it would under-sample a gzipped historical
#     transcript; acceptable for a manual one-shot, noted for completeness.
#
# claude-history's own `.jsonl.gz` READ support (find_transcripts/
# _read_jsonl, above in this file's CLAUDE_HISTORY_SCRIPT_CONTENT) landed
# in an EARLIER, standalone commit -- history-browsing of a compressed
# file was never in a broken state at any point in this ticket's history.
#
# `/resume`'s own horizon: Claude Code's native /resume command lists
# `~/.claude/projects/<key>/*.jsonl` directly -- a compressed OLD
# transcript disappears from that listing (claude-history remains the
# fallback that CAN still read it). Accepted per the approved design:
# a 30+-day-old session is already well beyond /resume's own practical
# use window in this repo's real usage pattern.

TRANSCRIPT_COMPRESS_LOG_PATH = CLAUDE_DIR / "transcript-compress-sweep.log"
TRANSCRIPT_COMPRESS_STATE_PATH = CLAUDE_DIR / "transcript-compress-sweep-state.json"
TRANSCRIPT_COMPRESS_MIN_INTERVAL_S = 24 * 3600   # env AIRULESET_TRANSCRIPT_COMPRESS_SWEEP_INTERVAL_S
# Matches CC's own FORMER native default (30 days) -- this sweep is
# provably gentler than stock cleanup once was.
TRANSCRIPT_COMPRESS_MIN_AGE_DAYS_DEFAULT = 30    # env AIRULESET_TRANSCRIPT_MIN_AGE_DAYS
TRANSCRIPT_COMPRESS_MIN_SIZE_BYTES_DEFAULT = 100 * 1024   # env AIRULESET_TRANSCRIPT_MIN_SIZE_BYTES


def _claude_projects_dir(home=None) -> Path:
    """`~/.claude/projects/` -- every Claude Code session transcript
    directory, one per encoded cwd (matches `encode_project_dir`)."""
    home = Path(home or os.environ.get("HOME") or os.path.expanduser("~"))
    return home / ".claude" / "projects"


def _claude_sessions_dir(home=None) -> Path:
    """`~/.claude/sessions/` -- the AUTHORITATIVE per-session registry the
    harness writes (one `<pid>.json` per live/resumed session, recording
    `{"pid", "sessionId", ...}`). The ONLY liveness signal that survives a
    `claude -c` resume -- the process then holds an fd on a NEW uuid dir, not
    its sessionId, so the /proc-fd scan misses the real scratchpad session
    (#863)."""
    home = Path(home or os.environ.get("HOME") or os.path.expanduser("~"))
    return home / ".claude" / "sessions"


def _min_size_bytes_env(explicit, env_key, default):
    """Same shape as `_min_age_days_env` (above), for a byte-count floor
    -- an unparseable or negative override falls back to `default` rather
    than silently disabling the floor."""
    if explicit is not None:
        return explicit
    try:
        v = int(os.environ.get(env_key, default))
    except (TypeError, ValueError):
        return default
    return default if v < 0 else v


def _classify_transcript_entry(p, is_link, mtime, size, now, min_age_days,
                               min_size_bytes, live_fn):
    """The SINGLE gzip-eligibility classifier for one already-`lstat`'d
    transcript file, shared by BOTH legs of
    `discover_old_transcript_candidates` -- the MAIN leg and the #1117
    subagent leg. Returns the `{"path", "reason", "age_days", "size"}`
    row: `reason is None` for a genuine candidate, else WHY it was
    excluded. Sharing this is deliberate (#1117 review) -- the design's
    Approach 3 was rejected precisely because two separate discoveries
    can drift; keeping ONE classifier means a future change to a safety
    rule (a new check, a changed reason string) cannot apply to one leg
    and silently miss the other. The newest-per-dir protection is NOT
    here: it is a per-directory decision the MAIN leg makes before calling
    this (the subagent leg has none -- each file is its own agent)."""
    entry = {"path": str(p), "reason": None,
             "age_days": (now - mtime) / 86400.0, "size": size}
    if is_link:
        entry["reason"] = "symlink entry -- never followed, never compressed"
        return entry
    if entry["age_days"] < min_age_days:
        entry["reason"] = "too recent (%.1fd < %sd)" % (entry["age_days"], min_age_days)
        return entry
    if size < min_size_bytes:
        entry["reason"] = "below size floor (%d B < %d B)" % (size, min_size_bytes)
        return entry
    if live_fn(p):   # #1216: one /proc snapshot per discovery, not per file
        entry["reason"] = "in live use (or undeterminable) -- skipped"
        return entry
    return entry   # reason stays None -- genuine candidate


def discover_old_transcript_candidates(home=None, projects_dir=None, now=None,
                                       min_age_days=None, min_size_bytes=None,
                                       proc_dir=None, include_subagents=False):
    """Every MAIN (top-level, per-project) `.jsonl` transcript that is
    safe to gzip-at-rest -- #410. A list of dicts `{"path", "reason",
    "size"?, "age_days"?}` -- `reason` is `None` for a genuine candidate,
    else WHY it was excluded (same discovery-shape contract as
    `discover_cli_version_candidates`/`discover_stale_worktrees` above).

    Safety criteria (NON-NEGOTIABLE):
      - only a `.jsonl` file DIRECTLY inside a project directory is ever
        considered -- an already-compressed `.jsonl.gz` sibling is never
        re-matched by the glob at all, and a `subagents/` descendant is
        never walked into (the MAIN leg; see `include_subagents` below);
      - the NEWEST `.jsonl` file in its OWN project directory is NEVER a
        candidate, regardless of age (protects `/resume`/`claude
        --continue` in a dormant project) -- computed per-directory, so a
        genuinely old but still-newest-in-its-dir file is always excluded;
      - a symlink entry is refused individually, never followed;
      - `mtime` age >= `min_age_days` (default 30, env
        AIRULESET_TRANSCRIPT_MIN_AGE_DAYS);
      - `size` >= `min_size_bytes` (default 100KB, env
        AIRULESET_TRANSCRIPT_MIN_SIZE_BYTES);
      - a surviving candidate still needs a live-process check (#315's
        exe/cwd/fd verdict, read from ONE /proc snapshot per call via
        `cli_live_snapshot.batch_checker`, #1216) before being genuine.

    `include_subagents` (default False, the v1/main-only behaviour -- #1117):
    when True, the result ALSO carries every `<project>/<session>/
    subagents/**/*.jsonl` transcript (each row the identical shape).
    Turned on ONLY by the pressure caller (`disk_guard._plan_transcripts`);
    the install-step report-only sweep keeps the default so its 30d
    behaviour stays byte-identical. Every safety rule above is reused
    unchanged for the subagent leg EXCEPT the newest-per-dir protection:
    each subagent file is its OWN agent and is never `/resume`d, so there
    is nothing to protect (a subagent idle >= the age floor is terminated).
    Symlinked subagent files are refused individually and a symlinked
    `subagents/` directory is never descended (`os.walk(followlinks=False)`).
    """
    import time as _time
    now = _time.time() if now is None else now
    min_age_days = _min_age_days_env(min_age_days, "AIRULESET_TRANSCRIPT_MIN_AGE_DAYS",
                                     TRANSCRIPT_COMPRESS_MIN_AGE_DAYS_DEFAULT)
    min_size_bytes = _min_size_bytes_env(min_size_bytes, "AIRULESET_TRANSCRIPT_MIN_SIZE_BYTES",
                                         TRANSCRIPT_COMPRESS_MIN_SIZE_BYTES_DEFAULT)
    pdir = Path(projects_dir) if projects_dir else _claude_projects_dir(home)

    if not pdir.is_dir():
        return []

    try:
        names = sorted(os.listdir(pdir))
    except OSError as e:
        return [{"path": None, "reason": "could not list %s: %s" % (pdir, e)}]

    from cli_live_snapshot import batch_checker
    live_fn = batch_checker(proc_dir)   # #1216: ONE /proc pass for both legs
    out = []
    for name in names:
        d = pdir / name
        if not d.is_dir():
            continue
        try:
            paths = sorted(d.glob("*.jsonl"))
        except OSError:
            continue
        rows = []   # (mtime, path, size, is_symlink)
        for p in paths:
            is_link = p.is_symlink()
            try:
                st = os.lstat(p)   # never follow -- report the LINK's own metadata
            except OSError as e:
                out.append({"path": str(p), "reason": "could not stat: %s" % e})
                continue
            rows.append((st.st_mtime, p, st.st_size, is_link))
        if not rows:
            continue
        rows.sort(key=lambda t: t[0], reverse=True)
        # #410 review F5: exclude by MTIME, not by object identity --
        # `p == newest_path` only ever protects the ONE row that
        # happened to sort first; a genuine mtime TIE (two files last
        # written in the same wall-clock second, with nothing newer in
        # the dir) left the other tied file eligible, contradicting this
        # function's own docstring ("the NEWEST... is NEVER a
        # candidate"). Comparing against the newest mtime VALUE excludes
        # every row that ties for newest, not just the first one found.
        newest_mtime = rows[0][0]
        for mtime, p, size, is_link in rows:
            if mtime == newest_mtime:
                continue   # newest (or tied-for-newest) in its own dir -- never a candidate
            out.append(_classify_transcript_entry(
                p, is_link, mtime, size, now, min_age_days, min_size_bytes, live_fn))

    if include_subagents:
        out.extend(_discover_subagent_transcript_candidates(
            pdir, names, now, min_age_days, min_size_bytes, live_fn))

    return out


def _discover_subagent_transcript_candidates(pdir, names, now, min_age_days,
                                             min_size_bytes, live_fn):
    """The subagent leg of `discover_old_transcript_candidates` (#1117) --
    every `<project>/<session>/subagents/**/*.jsonl` transcript, each row
    the IDENTICAL `{"path", "reason", "age_days"?, "size"?}` shape as the
    main leg -- via the SAME `_classify_transcript_entry` helper, so the
    two legs cannot drift. There is NO newest-per-dir protection here:
    each subagent file is its own never-`/resume`d agent. Every other
    safety rule of the main leg is reused unchanged (symlink refusal via
    `os.lstat` + `is_symlink`, the age floor, the size floor, and the
    shared-snapshot open-fd/cwd/exe check). `os.walk(followlinks=
    False)` (with the default `onerror=None`, which silently skips an
    unreadable subdir rather than raising) means a symlinked `subagents/`
    directory (or any symlinked dir under it) is never descended; an
    already-compressed `.jsonl.gz` file is never matched (the suffix test
    is `.jsonl`)."""
    out = []
    for name in names:
        d = pdir / name
        if not d.is_dir():
            continue
        for dirpath, _dirnames, filenames in os.walk(d, followlinks=False):
            try:
                comps = Path(dirpath).relative_to(d).parts
            except ValueError:
                continue
            if "subagents" not in comps:
                continue
            for fn in sorted(filenames):
                if not fn.endswith(".jsonl"):
                    continue
                p = Path(dirpath) / fn
                is_link = p.is_symlink()
                try:
                    st = os.lstat(p)   # never follow -- report the LINK's own metadata
                except OSError as e:
                    out.append({"path": str(p), "reason": "could not stat: %s" % e})
                    continue
                out.append(_classify_transcript_entry(
                    p, is_link, st.st_mtime, st.st_size, now,
                    min_age_days, min_size_bytes, live_fn))
    return out


def _compress_transcript_file(path, now=None):
    """Compress ONE transcript `path` (a plain `.jsonl` file) to
    `<path>.gz`, following the approved design's compress-verify-swap
    protocol -- #410. NEVER deletes the original until a fully
    independent decompress+hash verification confirms the bytes actually
    ON DISK round-trip exactly to the source.

    Steps: re-stat the source and capture (size, mtime); refuse a
    symlink outright; stream-read the source ONCE into BOTH a gzip
    writer (targeting `<name>.jsonl.gz.tmp` in the SAME directory -- same
    filesystem, so the later swap is a true atomic rename) and a running
    SHA-256; close both, then re-open the just-written `.tmp` file FRESH
    (a completely separate read pass off disk) and stream-hash the
    DEcompressed output -- the two digests must match exactly, or nothing
    proceeds; re-`stat()` the source and refuse if its (size, mtime)
    changed since step 1 (a TOCTOU race -- a resumed session writing to
    it mid-sweep); fsync + `os.replace()` (atomic rename) the tmp onto
    the final `.jsonl.gz` path, `os.utime()`-stamped to the ORIGINAL's
    mtime; only THEN `os.unlink()` the original.

    ANY failure at ANY step removes the `.tmp` (if it exists), leaves the
    original COMPLETELY untouched, and returns the reason -- the caller
    is expected to continue to its next candidate, never abort the whole
    sweep on one file's failure.

    Returns `{"path", "removed": bool, "reason"}` -- `removed=True` means
    the original `.jsonl` was safely replaced by a verified `.jsonl.gz`.
    """
    import hashlib
    import tempfile
    import time as _time
    now = _time.time() if now is None else now
    p = Path(path)
    entry = {"path": str(p), "removed": False, "reason": None}

    if p.is_symlink():
        entry["reason"] = "symlink -- refused (re-checked before compress)"
        return entry
    try:
        orig_st = os.stat(p)
    except OSError as e:
        entry["reason"] = "could not stat before compress: %s" % e
        return entry
    orig_size, orig_mtime = orig_st.st_size, orig_st.st_mtime

    # #410 review F1 (CRITICAL once live): a PREDICTABLE tmp name
    # (`<name>.gz.tmp`) collides across concurrent sweeps of the SAME
    # file -- a second writer truncates the first's still-being-hashed
    # tmp file, and the first's own verify-hash can then match the
    # SECOND writer's (also in-progress) bytes, reporting "compressed"
    # for a `.gz` that does not actually round-trip. `tempfile.mkstemp`
    # gives every call a UNIQUE name in the SAME directory (same
    # filesystem, so the later `os.replace()` swap stays a true atomic
    # rename) -- each concurrent writer then verifies only its OWN
    # bytes, collapsing the race to a harmless double-compress (the
    # second writer's later TOCTOU re-stat of the ORIGINAL, once the
    # first writer has already unlinked it, correctly refuses).
    try:
        tmp_fd, tmp_name = tempfile.mkstemp(
            dir=str(p.parent), prefix=p.name + ".", suffix=".gz.tmp")
    except OSError as e:
        entry["reason"] = "could not create unique tmp file: %s" % e
        return entry
    tmp_path = Path(tmp_name)
    final_path = p.with_name(p.name + ".gz")

    def _cleanup_tmp():
        try:
            if tmp_path.exists():
                tmp_path.unlink()
        except OSError as e:
            print("  transcript-compress: could not remove leftover tmp %s: %s"
                  % (tmp_path, e), file=sys.stderr)

    orig_hash = hashlib.sha256()
    try:
        with os.fdopen(tmp_fd, "wb") as raw:
            with gzip.GzipFile(fileobj=raw, mode="wb", mtime=orig_mtime) as gz:
                with open(p, "rb") as src:
                    while True:
                        chunk = src.read(1024 * 1024)
                        if not chunk:
                            break
                        orig_hash.update(chunk)
                        gz.write(chunk)
            raw.flush()
            os.fsync(raw.fileno())
    except OSError as e:
        entry["reason"] = "compress failed: %s" % e
        _cleanup_tmp()
        return entry

    # Independent decompress-verify: a FRESH read pass off disk -- proves
    # the bytes ON DISK round-trip, never merely trusting the writer.
    # #410 review F4: a truncated/corrupt tmp (a torn write, a concurrent
    # writer's clobber -- see the F1 fix above) raises EOFError or
    # zlib.error from inside gzip's own decompressor, NEITHER of which is
    # an OSError -- catching only OSError let that exception ESCAPE this
    # function uncaught (a genuine correctness bug, not just an
    # unhandled edge case: this function's own docstring promises "ANY
    # failure at ANY step... returns the reason", and an uncaught raise
    # here also aborts the WHOLE sweep loop in sweep_old_transcripts,
    # never reaching later candidates -- see the per-candidate try/except
    # added there for the matching fix).
    verify_hash = hashlib.sha256()
    try:
        with gzip.open(tmp_path, "rb") as f:
            while True:
                chunk = f.read(1024 * 1024)
                if not chunk:
                    break
                verify_hash.update(chunk)
    except (OSError, EOFError, zlib.error) as e:
        entry["reason"] = "verify-decompress failed: %s" % e
        _cleanup_tmp()
        return entry

    if orig_hash.digest() != verify_hash.digest():
        entry["reason"] = "hash mismatch after decompress -- refusing to touch the original"
        _cleanup_tmp()
        return entry

    # TOCTOU re-check -- has the source changed since we started reading it?
    try:
        recheck_st = os.stat(p)
    except OSError as e:
        entry["reason"] = "could not re-stat before swap: %s" % e
        _cleanup_tmp()
        return entry
    if recheck_st.st_size != orig_size or recheck_st.st_mtime != orig_mtime:
        entry["reason"] = "source changed during compression (resumed session?) -- refused"
        _cleanup_tmp()
        return entry

    try:
        os.replace(str(tmp_path), str(final_path))
        os.utime(str(final_path), (now, orig_mtime))
    except OSError as e:
        entry["reason"] = "atomic swap failed: %s" % e
        _cleanup_tmp()
        return entry

    try:
        p.unlink()
    except OSError as e:
        # The verified .gz already exists on disk at this point -- only
        # the original's own unlink failed (race/permissions). Report it
        # honestly rather than claim success.
        entry["reason"] = "compressed .gz written but original unlink failed: %s" % e
        return entry

    entry["removed"] = True
    entry["reason"] = "compressed"
    return entry


def _log_transcript_compress_results(results, log_path, now, dry_run: bool):
    import time as _time
    lines = []
    ts = _time.strftime("%Y-%m-%dT%H:%M:%SZ", _time.gmtime(now))
    for r in results:
        if r.get("path") is None:
            lines.append("%s ERROR %s" % (ts, r.get("reason", "")))
            continue
        if dry_run:
            tag = "WOULD-COMPRESS" if str(r.get("reason", "")).startswith("would compress") else "SKIP"
        else:
            tag = "COMPRESSED" if r.get("removed") else "SKIP"
        size = r.get("size")
        size_txt = " size=%s" % _human_size(size) if size is not None else ""
        lines.append("%s %s %s%s -- %s" % (
            ts, tag, r.get("path"), size_txt, r.get("reason", "")))
    if not lines:
        return
    try:
        Path(log_path).parent.mkdir(parents=True, exist_ok=True)
        with open(log_path, "a") as f:
            f.write("\n".join(lines) + "\n")
    except OSError as e:
        print("  transcript-compress: could not write log %s: %s" % (log_path, e), file=sys.stderr)


def sweep_old_transcripts(home=None, projects_dir=None, dry_run: bool = True,
                          now=None, log_path=None, state_path=None,
                          force: bool = False, min_age_days=None,
                          min_size_bytes=None, candidates=None, proc_dir=None):
    """Compress every stale MAIN transcript `discover_old_transcript_
    candidates` classifies as a genuine candidate (`reason is None`) --
    #410. NEVER DELETES anything -- gzip-at-rest only, per the approved
    design's own non-negotiable ("história nesmie miznúť"). Re-verifies
    "still a plain regular file, not in live use" immediately before EACH
    compress attempt (a TOCTOU re-check, mirroring #315/#355's own
    re-verify-before-act pattern) on top of `_compress_transcript_file`'s
    OWN internal re-stat/hash verification.

    `dry_run` DEFAULTS TO `True` -- unlike its #355 sibling sweeps
    (which default to live) -- belt-and-suspenders on top of
    `cmd_install()`'s own env-var gate: #410's hard constraint is that
    live compression must never happen by accident anywhere in this PR,
    so even a caller that forgets to pass `dry_run=` explicitly stays
    safe by construction. A caller must explicitly pass `dry_run=False`
    to ever touch a real file.

    Cadence-gated via its own state file, mirroring #315/#345/#355
    exactly -- never leans on the 60s watchdog timer (FREEZE: no new
    job). `force=True` (the CLI's own manual invocation) or `dry_run=True`
    always bypasses the gate."""
    import time as _time
    now = _time.time() if now is None else now
    log_path = Path(log_path) if log_path else TRANSCRIPT_COMPRESS_LOG_PATH
    state_path = Path(state_path) if state_path else TRANSCRIPT_COMPRESS_STATE_PATH

    if not force and not dry_run:
        try:
            st = json.loads(state_path.read_text())
            last = float(st.get("last_run", 0))
        except (OSError, ValueError, TypeError, json.JSONDecodeError):
            last = 0
        if last > now:
            last = 0            # a future-dated stamp must not wedge the gate forever
        interval = TRANSCRIPT_COMPRESS_MIN_INTERVAL_S
        try:
            interval = int(os.environ.get("AIRULESET_TRANSCRIPT_COMPRESS_SWEEP_INTERVAL_S", interval))
        except ValueError:
            interval = TRANSCRIPT_COMPRESS_MIN_INTERVAL_S
        if now - last < interval:
            return []

    results = []
    discovery_failed = False
    if candidates is None:
        try:
            candidates = discover_old_transcript_candidates(
                home, projects_dir=projects_dir, now=now,
                min_age_days=min_age_days, min_size_bytes=min_size_bytes,
                proc_dir=proc_dir)
        except Exception as e:
            candidates = []
            discovery_failed = True
            results.append({"path": None, "removed": False,
                            "reason": "discovery error: %s" % e})

    for c in candidates:
        entry = dict(c)
        entry["removed"] = False
        if c.get("path") is None:
            results.append(entry)
            continue
        if c.get("reason"):
            results.append(entry)
            continue
        if dry_run:
            entry["reason"] = "would compress (dry-run)"
            results.append(entry)
            continue

        p = Path(c["path"])
        try:
            if p.is_symlink() or not p.is_file():
                entry["reason"] = ("no longer a plain regular file -- refused "
                                   "(re-checked before compress)")
                results.append(entry)
                continue
            if _target_in_live_use(p, proc_dir=proc_dir):
                entry["reason"] = ("in live use (or undeterminable) -- refused "
                                   "(re-checked before compress)")
                results.append(entry)
                continue
        except OSError as e:
            entry["reason"] = "re-check failed: %s" % e
            results.append(entry)
            continue

        # #410 review F4: a per-candidate backstop -- _compress_transcript_
        # file()'s own internal try/except already covers every
        # documented failure mode (including EOFError/zlib.error, per
        # the F3/F4 fix above), but ANY unexpected exception escaping it
        # must still never abort the WHOLE sweep loop -- that would
        # leave the log/cadence state unwritten and every remaining
        # candidate in this sweep silently unprocessed with no record.
        try:
            compressed = _compress_transcript_file(p, now=now)
        except Exception as e:
            compressed = {"removed": False,
                         "reason": "unexpected error during compress: %s" % e}
        entry.update(compressed)
        results.append(entry)

    _log_transcript_compress_results(results, log_path, now, dry_run)

    if not dry_run and not discovery_failed:
        try:
            state_path.parent.mkdir(parents=True, exist_ok=True)
            state_path.write_text(json.dumps({"last_run": now}))
        except OSError as e:
            print("  transcript-compress: could not write state %s: %s" % (state_path, e), file=sys.stderr)

    return results


def cmd_sweep_transcripts(args):
    """`airuleset.py sweep-transcripts [--dry-run] [--min-age-days N]
    [--min-size-bytes N]` -- manual/testable entry point for the #410
    gzip-at-rest transcript-compression sweep. Always `force=True`
    (bypasses the cadence gate that guards the automatic install/push
    wiring -- a deliberate manual call should never be silently skipped).

    `--dry-run` is OPT-IN here (default False -- LIVE), matching #355's
    own sibling sweep commands' established convention exactly: an
    explicit, human-typed subcommand NAME is the real "opt-in" signal for
    a manual invocation, `--dry-run` is the safety escape hatch on top of
    it -- unlike `cmd_install()`'s own AUTOMATIC wiring, which stays
    report-only by default (see the module comment above)."""
    print("airuleset sweep-transcripts")
    print("=" * 50)
    dry_run = bool(getattr(args, "dry_run", False))
    min_age_days = getattr(args, "min_age_days", None)
    min_size_bytes = getattr(args, "min_size_bytes", None)
    results = sweep_old_transcripts(dry_run=dry_run, force=True,
                                    min_age_days=min_age_days,
                                    min_size_bytes=min_size_bytes)
    for r in results:
        if r.get("path") is None:
            print("  ERROR: %s" % r.get("reason", ""))
            continue
        acted = (str(r.get("reason", "")).startswith("would compress")
                if dry_run else bool(r.get("removed")))
        if acted:
            tag = "WOULD COMPRESS" if dry_run else "COMPRESSED"
        else:
            tag = "skip"
        print("  %s: %s -- %s" % (tag, r["path"], r.get("reason", "")))
    acted_rows = [r for r in results
                 if (str(r.get("reason", "")).startswith("would compress")
                     if dry_run else r.get("removed"))]
    total = sum(r.get("size", 0) or 0 for r in acted_rows)
    print()
    verb = "would be " if dry_run else ""
    print("%d transcript(s) %scompressed, %s %sreclaimed (never deleted -- gzip-at-rest)." % (
        len(acted_rows), verb, _human_size(total), verb))
    print("Log: %s" % TRANSCRIPT_COMPRESS_LOG_PATH)


def _run_transcript_compress_step(sweep_fn=None):
    """`cmd_install()`'s step 12 body, factored OUT of that function so a
    test can call this directly (with `sweep_fn` mocked) and assert the
    REAL `dry_run` kwarg the wiring passes under each env state -- #410
    review F2. The pre-fix test re-implemented these same two gating
    lines INSIDE itself and called the mock directly, which is
    tautological (it proves the test's OWN copy of the logic works, not
    that `cmd_install()` actually calls it that way); calling this exact
    function is what makes the assertion about the real wiring. Report-
    only (`AIRULESET_TRANSCRIPT_COMPRESS_LIVE` unset/not "1") is the
    default in every real deployment -- see the module comment + the
    #410 design comment for why."""
    sweep_fn = sweep_fn or sweep_old_transcripts
    live_compress = os.environ.get("AIRULESET_TRANSCRIPT_COMPRESS_LIVE") == "1"
    tc_results = sweep_fn(dry_run=not live_compress)
    if live_compress:
        tc_removed = [r for r in tc_results if r.get("removed")]
        if tc_removed:
            total = sum(r.get("size", 0) or 0 for r in tc_removed)
            print(f"  Compressed {len(tc_removed)} old transcript(s), "
                  f"{_human_size(total)} reclaimed (never deleted -- gzip-at-rest; "
                  f"log: {TRANSCRIPT_COMPRESS_LOG_PATH})")
    else:
        tc_candidates = [r for r in tc_results
                         if str(r.get("reason", "")).startswith("would compress")]
        if tc_candidates:
            total = sum(r.get("size", 0) or 0 for r in tc_candidates)
            print(f"  Transcript compression: REPORT-ONLY -- found "
                  f"{len(tc_candidates)} candidate(s), {_human_size(total)} "
                  f"reclaimable. Set AIRULESET_TRANSCRIPT_COMPRESS_LIVE=1 to "
                  f"enable live compression, after user sign-off (#410).")
