"""Job 22 of `run_once` (#97): the one-shot `/tmp` markers of the main-exec guard go once their
session is gone. Also `_transcript_for_sid`, for `cli_own_writes`. Names of the package are reached
as `watchdog.<name>` at call time, so a test that patches them there is seen.
"""

import os
from pathlib import Path

import watchdog


def _transcript_for_sid(projects_dir, sid):
    """Path of the session transcript <projects>/*/<sid>.jsonl, or None. (The file
    survives the pane closing, so a closed session's marker/idle is still readable.)"""
    if not sid:
        return None
    for p in Path(projects_dir).glob("*/%s.jsonl" % sid):
        return p
    return None


def _safe_mtime(path):
    try:
        return os.path.getmtime(path)
    except OSError:
        return 0.0


# --------------------------------------------------------------------------- #
# Job 22 — STALE EXEC-MARKER CLEANUP (#97, 2026-07-27). block-main-
# implementation.sh's bypass markers (/tmp/airuleset-main-exec-ok-<sid>, and
# the legacy /tmp/airuleset-fable-exec-ok-<sid>) are ONE-SHOT since #80; since
# #819 the consumption is DEFERRED to a PostToolUse consumer (post-consume-
# main-exec-marker.sh) that deletes the marker + its pending flag once the
# exempted command actually RAN. Either way, a marker touched for a session
# that then just ENDS without ever making another main-agent Bash/Edit/Write
# call is never consumed, and sits in /tmp forever (a real one found on gk:
# 0 bytes, ~21h old, for a session id that no longer ran anywhere). This is
# HYGIENE, not a security hole — the hook pairs a marker to its session id, so
# a marker for a dead session is already inert; the
# ONLY hazard is deleting a marker that belongs to a session STILL RUNNING
# (that would silently revoke a deliberately granted exception mid-work).
# So cleanup requires BOTH: the marker is older than `max_age_s`, AND no
# currently-live pane's transcript stem matches its session id.
MAIN_EXEC_MARKER_MAX_AGE_S = 6 * 3600     # a one-shot marker has no business outliving a session by this long
# #819: the deferred-consume pending flag joins the sweep. When a marker-
# exempted call is BLOCKED by a sibling PreToolUse hook, block-main-
# implementation.sh has already written /tmp/airuleset-main-exec-pending-
# <sid> but no PostToolUse consumer fires (the tool never ran), so the
# pending flag (and its marker) survive — correctly, for the retry. If the
# session then goes idle with no further call, both linger; the same age +
# live-session gate that reaps a stale marker reaps a stale pending too.
_EXEC_MARKER_PREFIXES = ("airuleset-main-exec-ok-", "airuleset-fable-exec-ok-",
                         "airuleset-main-exec-pending-")


def exec_marker_dir():
    """#1012: the directory the exec-marker STATE (ok/fable-ok/pending) lives
    in, read from the ``AIRULESET_MAIN_EXEC_STATE_DIR`` env seam (default
    ``/tmp``). Mirrors the SAME fail-safe validation both hooks apply to the
    ``AIRULESET_MAIN_EXEC_LOG_DIR`` seam (#732), so the sweeper and the hooks
    resolve the SAME directory BY CONSTRUCTION: an unset/empty/root-``/``/
    non-dir/non-writable override falls back to ``/tmp``. In production the var
    is unset -> ``/tmp`` (unchanged); the test suite sets it to a per-run dir
    (conftest + the push-gate test_env) so a synthetic-clock ``run_once`` never
    sweeps the LIVE ``/tmp`` marker family (the #1012 incident)."""
    ovr = (os.environ.get("AIRULESET_MAIN_EXEC_STATE_DIR") or "").rstrip("/")
    if ovr and os.path.isdir(ovr) and os.access(ovr, os.W_OK):
        return ovr
    return "/tmp"


def _session_id_is_live(sid, run=None, projects_dir=None):
    """True when SOME currently-live claude pane's transcript stem is this
    exact session id — regardless of which cwd it runs in (unlike
    `_find_pane_for_session`, which needs a specific target cwd; a stale
    marker only carries a session id, no cwd)."""
    run = run or watchdog._default_run
    projects_dir = projects_dir or watchdog.PROJECTS_DIR
    for _pid, cwd in watchdog.list_claude_panes(run):
        tinfo = watchdog.find_active_transcript(projects_dir, cwd)
        if tinfo and tinfo[0].stem == sid:
            return True
    return False


def _safe_unlink(path):
    try:
        os.unlink(path)
    except OSError as exc:
        print("exec-marker-cleanup: %s stays (%s)" % (path, type(exc).__name__))


def cleanup_stale_exec_markers(now, run=None, projects_dir=None,
                               max_age_s=MAIN_EXEC_MARKER_MAX_AGE_S,
                               tmp_dir=None, dry_run=False):
    """Job 22 — see the section comment. Best-effort (never raises); returns
    log lines. Never removes a marker whose session id still resolves to a
    live pane, no matter how old the file is.

    #1012: ``tmp_dir=None`` (the default) resolves to ``exec_marker_dir()`` —
    the ``AIRULESET_MAIN_EXEC_STATE_DIR`` seam the hooks also read — so the
    sweeper and the hooks agree by construction and a synthetic-clock test run
    can no longer sweep the LIVE ``/tmp``. An explicit ``tmp_dir=`` caller (the
    Job 22 watchdog tests) still wins, unchanged."""
    if tmp_dir is None:
        tmp_dir = exec_marker_dir()
    logs = []
    try:
        entries = os.listdir(tmp_dir)
    except OSError:
        return logs
    for name in entries:
        prefix = next((p for p in _EXEC_MARKER_PREFIXES if name.startswith(p)), None)
        if not prefix:
            continue
        sid = name[len(prefix):]
        if not sid:
            continue
        path = os.path.join(tmp_dir, name)
        age = now - _safe_mtime(path)
        if age < max_age_s:
            continue                            # not old enough to be orphaned yet
        if _session_id_is_live(sid, run=run, projects_dir=projects_dir):
            continue                            # a live session — NEVER touch its marker
        if not dry_run:
            _safe_unlink(path)
        logs.append("exec-marker-cleanup %s age=%ds" % (name, int(age)))
    return logs
