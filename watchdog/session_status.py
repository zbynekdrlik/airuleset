"""Session heartbeat — per-session structured status file (#486, step G1).

PRODUCER + READER for the "one-glance" supervision redesign. A tiny JSON
heartbeat is written to ``~/.claude/session-status/<sid>.json`` on EVERY turn
boundary (Stop / SubagentStop / SessionStart) by three EXISTING hooks that
invoke this module's CLI. It carries the STRUCTURED facts a hook has
in-process for free — the turn's terminal status marker (❓/⏳/✅), the session
cwd, whether a ``/goal`` is armed (for a main Stop), and which hook event last
wrote it — so the watchdog can read a session's liveness / armed / marker
state from DATA instead of scraping the rendered tmux footer (the render-parse
blindness #486 exists to end).

Readers: `one_glance` (G3), `overgrown` (#1434: `running`, `crons`, `cron_next`).

FRESHNESS = the file's mtime, never the stored ``ts`` (a debug convenience); a
file older than ``stale_after_s`` is STALE.

COST: no network / gh / subprocess; ~0.15-0.48 s per call, mostly Python start
plus importing ``watchdog`` for the CANONICAL ``scan_goal_markers`` (never a
re-implemented parser, #486) and one bounded tail scan. SubagentStop /
SessionStart skip the goal scan (guarded so they never block the host hook).
"""
import argparse
import json
import os
import re
import stat as _stat
import sys
import time
from collections import namedtuple
from pathlib import Path

SCHEMA_VERSION = 1
DEFAULT_STALE_AFTER_S = 300   # G1 default; G3 passes its own threshold
# #486 G3 -- retention for the reaper below. A file untouched for 7 days is a dead
# session; an idle one that later resumes re-creates its file on the next turn.
SESSION_STATUS_TTL_S = 7 * 24 * 60 * 60

_NOTE = "airuleset session heartbeat (#486 G1); FRESHNESS = this file's mtime, not `ts`."

# The one parser of /goal markers (#486). Guarded: a broken package import makes
# goal detection "unknown" instead of breaking the module load.
try:
    from watchdog import scan_goal_markers as _scan_goal_markers
except Exception:  # pragma: no cover - defensive; package import is normally fine
    _scan_goal_markers = None


# --------------------------------------------------------------------------- #
# terminal status marker
# --------------------------------------------------------------------------- #

# A marker only counts at the START of the last line (after optional whitespace /
# markdown chars), as in question_footer.py: in `✅ DONE: … Discord ❓ ping …`
# the ❓ is prose, not an active question.
_MARK_PREFIX = r"^[\s*_>~#-]*"
_MARK_NEEDS_RE = re.compile(_MARK_PREFIX + r"❓")
_MARK_WORKING_RE = re.compile(_MARK_PREFIX + r"⏳")
_MARK_DONE_LINE_RE = re.compile(
    _MARK_PREFIX + r"✅\s*(DONE|complete[d]?|work\s+complete)", re.I)
_MARK_DONE_HEADING_RE = re.compile(r"(?m)^#{1,6}\s*✅\s*Work\s+Complete\b", re.I)


def classify_marker(msg):
    """Terminal status marker of a turn's final assistant text: one of
    ``needs_you`` / ``working`` / ``done`` / ``unknown``.

    Mirrors the two existing gates so the heartbeat AGREES with what they
    already consider the turn's state: the marker is read from the START of the
    LAST non-blank line (``stop-check-status-marker.sh``'s terminal-marker rule
    + ``question_footer.py``'s line-start anchor — a ❓/⏳/✅ MID-SENTENCE
    is prose, never a marker); an active ❓ on that line WINS over a
    ``## ✅ Work Complete`` heading elsewhere; the completion-report heading anywhere counts as done. The
    ask-and-continue dual-marker shape (a ``❓ ASKED:`` line in the BODY,
    ``⏳ WORKING:`` as the terminal line) resolves to ``working`` — the terminal
    line decides.
    """
    if not msg:
        return "unknown"
    lines = [ln for ln in msg.splitlines() if ln.strip()]
    last = lines[-1] if lines else ""
    if _MARK_NEEDS_RE.search(last):
        return "needs_you"
    if _MARK_WORKING_RE.search(last):
        return "working"
    if _MARK_DONE_LINE_RE.search(last):
        return "done"
    if _MARK_DONE_HEADING_RE.search(msg):
        return "done"
    return "unknown"


# --------------------------------------------------------------------------- #
# armed /goal (via the canonical scanner)
# --------------------------------------------------------------------------- #

def goal_armed_from_transcript(transcript_path):
    """``True`` / ``False`` / ``None`` for "is a ``/goal`` armed", read from the
    STRUCTURED transcript via the canonical ``watchdog.scan_goal_markers`` (so
    the heartbeat can never drift from the rest of the supervision).

    ``None`` = could not be attempted (no ``transcript_path``, or the canonical
    scanner unavailable). ``False`` = the scanner ran and found no ``Goal set:``
    as the newest marker in its scanned window — which, matching
    ``scan_goal_markers``'s own fail-safe, also covers an unreadable / missing
    transcript. ``True`` = the newest marker is ``Goal set:``.
    """
    if not transcript_path or _scan_goal_markers is None:
        return None
    try:
        _off, mark = _scan_goal_markers(transcript_path)
    except Exception:  # pragma: no cover - the scanner is itself fail-safe
        return None
    if not mark:
        return False
    return mark.get("state") == "set"


# --------------------------------------------------------------------------- #
# paths
# --------------------------------------------------------------------------- #

_SAFE_RE = re.compile(r"[^A-Za-z0-9_-]")


def _safe(token):
    """Defang a session_id / agent_id to a filesystem-safe token. Close to the
    ``tr -cd 'A-Za-z0-9._-'`` filter the hooks apply to CC ids, but also strips
    the dot (this module builds the FILENAME itself, so dropping ``.`` keeps a
    crafted ``..`` id from ever forming a surprising name; a real uuid id
    carries no dot, so the two agree in practice)."""
    cleaned = _SAFE_RE.sub("", token or "")
    return cleaned or "unknown"


def status_dir(base_dir=None):
    """The directory heartbeat files live in. ``base_dir`` (explicit) >
    ``AIRULESET_SESSION_STATUS_DIR`` env (tests / overrides) > the default
    ``~/.claude/session-status/``."""
    if base_dir:
        return Path(base_dir)
    env = os.environ.get("AIRULESET_SESSION_STATUS_DIR")
    if env:
        return Path(env)
    return Path.home() / ".claude" / "session-status"


def status_path(sid, agent_id=None, base_dir=None):
    """Heartbeat file path. main → ``<sid>.json``; subagent →
    ``<sid>__<agent_id>.json``.

    A subagent SHARES the parent's sid (its SubagentStop payload carries the
    PARENT's ``session_id`` plus its own ``agent_id``), so it MUST be keyed by
    agent_id or it would clobber the main session's file — #486 point (b)."""
    base = status_dir(base_dir)
    sid_s = _safe(sid)
    if agent_id:
        return base / ("%s__%s.json" % (sid_s, _safe(agent_id)))
    return base / ("%s.json" % sid_s)


# --------------------------------------------------------------------------- #
# producer
# --------------------------------------------------------------------------- #

_WAIT_RX = re.compile(r"^([A-Z_]+=\S* |nohup |exec |timeout (-k \S+ )?\S+ )*(/usr/bin/)?python3 (-u )?"
                      r"\"?\S*airuleset\.py\"? stream-wait(?! --left)( |$)")
_IDLE_RX = re.compile(r"^(cd|sleep|tail|head|date|echo|true|#)( |$)")      # Claude Code cuts a command at 1000


def running_tasks(payload):
    """#1434: what runs behind the prompt when a turn ends, by type: `wait` for the one waiter
    of an idle goal (a command that is `stream-wait` and nothing else), else Claude Code's own
    word. Never the command, which may hold a secret. None = the payload does not say."""
    tasks = payload.get("background_tasks")
    if not isinstance(tasks, list):
        return None
    out = []
    for t in tasks:
        t = t if isinstance(t, dict) else {"status": "running"}
        if t.get("status") in ("completed", "failed", "killed", "stopped", "cancelled"):
            continue
        cmd = str(t.get("command") or "").replace("2>&1", "").replace("&&", ";").replace("||", ";")
        parts = [p.strip() for p in re.split(r"[;|\n]", cmd) if p.strip()]
        waits = len(cmd) < 900 and not re.search(r"[&`<]|\$\(|>\(", cmd) and any(_WAIT_RX.match(p) for p in parts) and all(
            _WAIT_RX.match(p) or _IDLE_RX.match(p) for p in parts)
        out.append("wait" if waits and t.get("type") == "shell" else str(t.get("type") or "?"))
    return out


# Claude Code brings a reminder back with its conversation, also after a compaction and a shrink, but not one that was
# due while the window was closed, nor a `/loop` that sets its own pace, at most an hour ahead (tried on 2.1.358).
REMINDER_S = 70 * 60


def reminders(payload):
    """#1434: how many reminders (`CronCreate`) the session holds and when the next one is due, in
    epoch seconds. Never their text. None = the payload does not say."""
    crons = payload.get("session_crons")
    if not isinstance(crons, list):
        return {"crons": None, "cron_next": None}
    due = [c.get("next_fire_at") if isinstance(c, dict) else None for c in crons]
    known = due and all(isinstance(d, (int, float)) for d in due)
    return {"crons": len(crons), "cron_next": min(due) / 1000 if known else None}


def reminders_ahead(data, now):
    """Is every reminder of the heartbeat far enough ahead to outlive a restart? No when it does not say."""
    due = data.get("cron_next")
    return isinstance(due, (int, float)) and due - now > REMINDER_S


def build_heartbeat(payload, event, goal_armed=None, now=None):
    """Pure builder: the heartbeat dict from a hook payload + event. No I/O."""
    ts = int(now if now is not None else time.time())
    kind = "subagent" if event == "subagent_stop" else "main"
    msg = payload.get("last_assistant_message") or ""
    data = {
        "schema": SCHEMA_VERSION,
        "sid": payload.get("session_id") or "unknown",
        "kind": kind,
        "last_turn": event,
        "ts": ts,
        "cwd": payload.get("cwd") or "",
        "marker": classify_marker(msg),
        "goal_armed": goal_armed,
        "_note": _NOTE,
    }
    if event == "stop":
        data.update(running=running_tasks(payload), **reminders(payload))
    if kind == "subagent":
        data["agent_id"] = payload.get("agent_id") or "unknown"
        agent_type = payload.get("agent_type")
        if agent_type:
            data["agent_type"] = agent_type
    return data


def write_heartbeat(payload, event, base_dir=None, now=None):
    """Compute + ATOMICALLY write the heartbeat file (#486 point (c)); returns its Path.

    goal-armed is scanned ONLY for a main ``stop`` (n/a for a subagent, and a
    fresh ``session_start`` has no goal yet).
    """
    goal_armed = None
    if event == "stop":
        goal_armed = goal_armed_from_transcript(payload.get("transcript_path"))
    data = build_heartbeat(payload, event, goal_armed=goal_armed, now=now)
    sid = payload.get("session_id") or "unknown"
    # A subagent is ALWAYS keyed by agent_id (defaulting to "unknown" when the
    # payload lacks one) so it can never fall back to <sid>.json and clobber the
    # main session's file — the whole point of #486 (b).
    agent_id = (payload.get("agent_id") or "unknown") if event == "subagent_stop" else None
    path = status_path(sid, agent_id, base_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name("%s.tmp.%d" % (path.name, os.getpid()))
    tmp.write_text(json.dumps(data), encoding="utf-8")
    os.replace(tmp, path)
    return path


# --------------------------------------------------------------------------- #
# reader helper
# --------------------------------------------------------------------------- #

SessionStatus = namedtuple(
    "SessionStatus",
    "state age_s data sid kind marker goal_armed cwd agent_id agent_type "
    "last_turn error",
)


def _emit_warn(on_warn, message):
    if on_warn is not None:
        on_warn(message)
    else:  # loud by default — a corrupt heartbeat must never pass silently
        print(message, file=sys.stderr)


def _absent(error=None):
    return SessionStatus("absent", None, None, None, None, None, None, None,
                         None, None, None, error)


def _corrupt(age, error, on_warn, path):
    _emit_warn(on_warn, "session-status: corrupt %s: %s" % (path, error))
    return SessionStatus("corrupt", age, None, None, None, None, None, None,
                         None, None, None, str(error))


def read_status(path=None, sid=None, agent_id=None, base_dir=None, now=None,
                stale_after_s=DEFAULT_STALE_AFTER_S, on_warn=None):
    """Read one heartbeat → a ``SessionStatus`` verdict.

    ``state`` ∈ {``fresh``, ``stale``, ``corrupt``, ``absent``}. Freshness is
    the file's MTIME vs ``stale_after_s`` (#486 point d). A half-written or
    otherwise unparseable file NEVER raises — it returns ``corrupt`` (data
    ``None``) and is logged LOUDLY via ``on_warn`` (default stderr), so a
    corrupt file can never crash a sweep (#486 point c).

    Pass ``path`` directly, or ``sid`` (+ ``agent_id`` for a subagent) to
    resolve it via ``status_path``.
    """
    if path is None:
        path = status_path(sid, agent_id, base_dir)
    path = Path(path)
    now = time.time() if now is None else now
    try:
        st = path.stat()
    except FileNotFoundError:
        return _absent()
    except OSError as exc:
        return _corrupt(None, exc, on_warn, path)
    age = now - st.st_mtime
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError("heartbeat is not a JSON object")
    except Exception as exc:
        return _corrupt(age, exc, on_warn, path)
    state = "stale" if age > stale_after_s else "fresh"
    return SessionStatus(
        state, age, data,
        data.get("sid"), data.get("kind"), data.get("marker"),
        data.get("goal_armed"), data.get("cwd"),
        data.get("agent_id"), data.get("agent_type"), data.get("last_turn"),
        None,
    )


# --------------------------------------------------------------------------- #
# reaper (#486 G3 -- the consumer owns retention)
# --------------------------------------------------------------------------- #

def reap_stale_status(*, now=None, base_dir=None, ttl_s=SESSION_STATUS_TTL_S,
                      on_warn=None):
    """Delete heartbeat files whose mtime is older than ``ttl_s`` (definitively
    dead sessions) and return a one-line summary list (``[]`` when nothing was
    reaped, so a per-sweep caller stays silent on the common no-op path).

    The G1 producer writes one file per main session (overwritten each turn) and
    one per ``(sid, agent_id)`` subagent (never removed), so the directory grows
    unbounded over a box's lifetime. G3 is the CONSUMER of these files (the
    one-glance predicate reads them), so it owns their retention -- this mirrors
    the sibling compact-boundary dir's ``find … -mtime +N -delete`` sweep and
    the ``reclaim_stale_orphans`` age-gated discipline: REGULAR files only, an
    ``mtime`` strictly older than ``now - ttl_s`` (so a concurrent LIVE session's
    freshly-rewritten file is NEVER touched), and it NEVER raises -- a dir it
    can't list, a file it can't stat or unlink, is warned (loudly, default
    stderr) and skipped, never allowed to crash the sweep it runs inside.
    """
    def _warn(msg):
        _emit_warn(on_warn, "session-status reaper: %s" % msg)

    warn = _warn
    now = time.time() if now is None else now
    cutoff = now - ttl_s
    base = status_dir(base_dir)
    try:
        entries = list(base.iterdir())
    except FileNotFoundError:
        return []          # no dir yet -> nothing to reap, not an error
    except OSError as exc:
        warn("dir unreadable (%s): %s" % (base, exc))
        return []
    reaped = 0
    for p in entries:
        try:
            st = p.stat()
        except OSError as exc:
            warn("stat failed (%s): %s" % (p, exc))
            continue
        if not _stat.S_ISREG(st.st_mode):
            continue       # never a dir/socket -- only the heartbeat files
        if st.st_mtime >= cutoff:
            continue       # still within the retention window -- keep
        try:
            p.unlink()
            reaped += 1
        except FileNotFoundError:
            continue       # a concurrent reaper won the race -- fine
        except OSError as exc:
            warn("unlink failed (%s): %s" % (p, exc))
    if reaped:
        return ["session-status: reaped %d stale heartbeat file(s) "
                "(mtime > %dd old) from %s" % (reaped, ttl_s // 86400, base)]
    return []


# --------------------------------------------------------------------------- #
# CLI — invoked by the three hooks (payload JSON on stdin)
# --------------------------------------------------------------------------- #

def main(argv=None):
    """Read the hook payload JSON on stdin, write the heartbeat. NEVER raises /
    always returns 0 — a heartbeat failure must not interfere with the Stop
    decision pipeline."""
    parser = argparse.ArgumentParser(prog="watchdog.session_status")
    parser.add_argument("--event", required=True,
                        choices=["stop", "subagent_stop", "session_start"])
    args = parser.parse_args(argv)
    try:
        raw = sys.stdin.read()
    except Exception:
        raw = ""
    try:
        payload = json.loads(raw) if raw.strip() else {}
        if not isinstance(payload, dict):
            payload = {}
    except Exception:
        payload = {}
    try:
        write_heartbeat(payload, args.event)
    except Exception:  # pragma: no cover - producer must never break the hook
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
