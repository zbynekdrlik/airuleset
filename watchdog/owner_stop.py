"""#1257 — the OWNER-STOP latch: a session the owner stopped, paused or left is
never resumed by a machine keystroke (owner 20.10.2026: "nejaké tvoje procesy
spustili a dali pokračovať gk-quality/gk-infra aj keď som ich mal /exit … to
nesmieš!").

SET from STRUCTURED facts, never pane prose (`classify`, `_exits`):
  exit          a pane at a bare shell no live claude pane's cwd matches: the
                cwd's newest session ended (CC 2.1.306 writes NO `/exit` record,
                probed 26.10.2026; a `/exit`/`/quit` record still counts);
  goal-none     the owner's `/goal clear` / `/goal` answered `No goal set`;
  goal-cleared  a `Goal cleared:` that is not the watchdog's own #522 disarm
                (`state["goal_disarmed_q"]`, MACHINE_CLEAR_WINDOW_S, read live);
                a clear `refresh` once matched is kept in the session's record
                (`mclears`) and stays machine after the veto is reaped;
  interrupt     `[Request interrupted by user…]`;
  pause         a genuine owner prompt that is EXACTLY one `STOP_PHRASES` entry
                once lowercased, de-accented, stripped of punctuation and of
                the `_FILLERS` ("pauzni sa keď môžeš", "Stop!", "skonči na
                dnes"). A prompt that merely CONTAINS a stop word
                (`STOP_WORD_RX`: "prestaň sa pýtať a pokračuj", "oprav stop
                button") is NEUTRAL: it neither sets nor clears (it still
                is an owner act, so its session inherits nothing).
CLEARED only by a later OWNER act: any other genuine prompt
(`questions._is_genuine_human_prompt` — a machine prompt, `continue`, a nudge
pointer, a task notification never counts), any other owner slash command, or
the owner's own `Goal set:` arm. While latched no machine keystroke can type a
slash command or a `/goal`, so a later command record is the owner's. A
session with neither a fact nor an owner act in its WHOLE transcript (a
`claude` the owner restarted but has not typed into) inherits the cwd's
previous session. Each pane reads ITS OWN session: when two or more panes
share a cwd, the session whose resume boundary matches the pane's claude
start (#645); a pane that does not resolve fails CLOSED (latched when any
candidate session of the cwd is). `deliver_goal` checks the session it arms
by `sid` (`sid_latch`).

ENFORCED at the ONE send-keys builder `tmux_io.keys` (`withhold`: every kind,
recovery and cap-exempt included; only an owner-authored delivery passes — the
owner's Discord reply, ❓-flag prompt or card reopen), and on the paths that
bypass it: `relaunch_pane`, `impl_window_presence`, `deliver_goal`. Riders that
would read a withheld send as a swallow pre-check `pane_latch` and journal a
hold instead (report-owed, dying-subagent, job 4 working-stall).
`refresh` (top of every sweep, before any keystroke job) maps every
claude/node/bun pane to its transcripts (a node/bun pane hosting no claude is
mapped but never shares a cwd; an unmapped pane answers from its cwd: fail
CLOSED), persists `state[STATE_KEY]` (per session `fact`/`ts` + matched
`mclears` — written ONLY by the pane that owns the session; per pane
`pane:<pid>` what a pane derives from another session; per window
`win:<key>` the impl window's own session; 7-day TTL), seeds the memo and
journals ONE line per episode. A leaf."""
import os
import re
from pathlib import Path

STATE_KEY = "owner_stop_latch"
TAIL_BYTES = 8 * 1024 * 1024   # api-request-* records add ~2 MiB a minute
TAIL_ENTRIES = 400              # user and system entries, the only kinds classified
RECORD_TTL_S = 7 * 24 * 3600
MACHINE_CLEAR_WINDOW_S = 600
MAX_MCLEARS = 20        # matched #522 disarm clears kept per session record
STOP_PHRASES = frozenset((   # de-accented: "skonči" reads "skonci"
    "stop", "stop here", "stop now", "pause", "halt", "pauza", "pauzni",
    "pauzni sa", "zastav", "zastav sa", "stoj", "skonci", "koniec",
    "nepokracuj", "skonci na dnes"))
_FILLERS = ("ked mozes", "na dnes", "for today", "for now", "prosim", "teraz",
            "zatial", "please")
STOP_WORD_RX = re.compile(   # the Stop HOOK / a stop CONDITION is vocabulary
    r"(?<![\w-])(?:pauzni(?:te)?|pauz[au]|zastav(?:te)?|stopni(?:te)?|"
    r"stop(?!\s*(?:hook|condition|podmien))|nepokra[cč]uj(?:te)?|skon[cč]i(?:te)?|"
    r"presta[nň](?:te)?|pause|halt|don'?t continue|do not continue)(?![\w-])",
    re.IGNORECASE)
_STOP_COMMANDS = ("exit", "quit")
_CMD_RX = re.compile(r"<command-name>/?([^<\s]+)</command-name>")
from machine_prompts import INTERRUPT_PREFIX as _INTERRUPT  # noqa: E402 (#1379)

_PANES = {}        # pane_id -> context of THIS sweep (`refresh`)
_SWEEP = {}        # {"state", "projects_dir", "cwds": {pane_id: cwd}} of the sweep
_MEMO = {}         # (pane_id, file stamps) -> latch
_WITHHELD = set()  # pane ids already journalled by `withhold` this sweep


def reset():   # a new sweep, or a test
    _PANES.clear()
    _SWEEP.clear()
    _MEMO.clear()
    _WITHHELD.clear()


def _ts(entry):
    from datetime import datetime
    try:
        return datetime.fromisoformat(
            str(entry.get("timestamp")).replace("Z", "+00:00")).timestamp()
    except (TypeError, ValueError):
        return None


def _text(entry):
    """The TOP-LEVEL text of a `user`/`system` entry (never a nested
    tool_result: a session that grepped another transcript is not its state)."""
    if entry.get("type") == "system":
        c = entry.get("content")
        return c if isinstance(c, str) else ""
    c = (entry.get("message") or {}).get("content")
    if isinstance(c, str):
        return c
    if isinstance(c, list):
        return " ".join(b.get("text", "") for b in c
                        if isinstance(b, dict) and b.get("type") == "text")
    return ""


def _is_stop_phrase(text):
    """True iff `text` is EXACTLY one STOP_PHRASES entry once lowercased,
    de-accented, stripped of punctuation and of the politeness/time fillers."""
    import unicodedata
    t = unicodedata.normalize("NFKD", text.lower())
    t = re.sub(r"[^\w\s]", " ", "".join(c for c in t if not unicodedata.combining(c)))
    t = re.sub(r"\b(?:%s)\b" % "|".join(_FILLERS), " ", t)
    return " ".join(t.split()) in STOP_PHRASES


def classify(entry, machine_clears=(), known=()):
    """("stop", fact) | ("clear", why) | ("machine", ts) | ("neutral", why) |
    None for ONE transcript entry. `machine_clears` are live #522 disarm times; `known` are
    the exact times of clears an earlier `refresh` matched to one."""
    if not isinstance(entry, dict) or entry.get("type") not in ("user", "system"):
        return None
    text = _text(entry).strip()
    if not text:
        return None
    if text.startswith(_INTERRUPT):
        return ("stop", "interrupt")
    if text.startswith(("<command-name>", "<command-message>")):
        m = _CMD_RX.search(text)
        name = m.group(1).lstrip("/").lower() if m else ""
        if name in _STOP_COMMANDS:
            return ("stop", "exit")
        return None if name in ("", "goal") else ("clear", "/" + name)
    import watchdog
    if text.startswith(watchdog._GOAL_LCS_OPEN) or text.startswith(
            watchdog.GOAL_ARM_ACTIVE_PREFIX):
        if "no goal set" in text.lower():
            return ("stop", "goal-none")
        from watchdog import goal_scan
        mark = goal_scan._parse_goal_marker(text, entry.get("type") == "system")
        if mark and mark.get("state") == "set":
            return ("clear", "goal-set")
        if mark and mark.get("clear_kind") == "user":
            ts = _ts(entry)
            if ts is not None and (ts in known or any(
                    isinstance(c, (int, float)) and 0 <= ts - c <= MACHINE_CLEAR_WINDOW_S
                    for c in machine_clears)):
                return ("machine", ts)           # the watchdog's own #522 disarm
            return ("stop", "goal-cleared")
        return None
    from watchdog import questions
    if not questions._is_genuine_human_prompt(entry):
        return None
    if _is_stop_phrase(text):
        return ("stop", "pause")
    return ("neutral", "stop-word") if STOP_WORD_RX.search(text) else ("clear", "prompt")


def scan(entries, rec=None, machine_clears=()):
    """(latch, saw, found): replay `entries` (oldest → newest) on top of the
    persisted `rec`; an entry at or before `rec["ts"]` is already accounted
    for. `latch` is {"fact", "ts"} or None; `saw` is True when a fact, an owner
    act or a persisted latch was seen; `found` lists the clears matched to the
    watchdog's own disarm (`rec["mclears"]` keeps them machine for good)."""
    rec = rec if isinstance(rec, dict) else {}
    latch = dict(rec) if rec.get("fact") else None
    floor = latch.get("ts") if latch else None
    known = set(c for c in rec.get("mclears") or () if isinstance(c, (int, float)))
    saw, found = latch is not None, []
    for e in entries or ():
        ts = _ts(e) if isinstance(e, dict) else None
        if isinstance(floor, (int, float)) and (ts is None or ts <= floor):
            continue
        c = classify(e, machine_clears, known)
        if c is None or c[0] == "machine":
            found += [c[1]] if c else []
            continue
        saw = True              # an owner act, a neutral prompt included
        if c[0] != "neutral":   # ... which neither sets nor clears
            latch = {"fact": c[1], "ts": ts or 0} if c[0] == "stop" else None
    return latch, saw, found


def _tail(path):
    from watchdog import transcripts
    return [e for e in transcripts._read_jsonl_byte_tail(str(path), TAIL_BYTES, 1 << 30)
            if isinstance(e, dict) and e.get("type") in ("user", "system")][-TAIL_ENTRIES:]


def _whole(path, entries):
    """True when `entries` is the WHOLE session (nothing older was cut off)."""
    try:
        return os.path.getsize(path) <= TAIL_BYTES and len(entries) < TAIL_ENTRIES
    except OSError:
        return False


def _machine_clears(state, sid):
    """The watchdog's own #522 disarm time for `sid`, read LIVE from
    `state["goal_disarmed_q"]` on every evaluation: `qrepoke` may write the veto
    after `refresh` in the same sweep."""
    dq = state.get("goal_disarmed_q") if isinstance(state, dict) else None
    m = dq.get(sid) if isinstance(dq, dict) and sid else None
    return [m["disarmed_ts"]] if isinstance(m, dict) and isinstance(
        m.get("disarmed_ts"), (int, float)) else []


def _evaluate(ctx):
    """(latch, found) for one pane context {tpath, prev, rec, prev_rec, state}:
    `found` = the session's clears matched to the watchdog's own disarm."""
    tpath = ctx.get("tpath")
    if not tpath:
        return None, []
    state, prev = ctx.get("state"), ctx.get("prev")
    entries = _tail(tpath)
    latch, saw, found = scan(entries, ctx.get("rec"), _machine_clears(state, tpath.stem))
    if not saw and prev and _whole(tpath, entries):
        inherited = scan(_tail(prev), ctx.get("prev_rec"),
                         _machine_clears(state, prev.stem))[0]
        latch = dict(inherited, inherited=True) if inherited else None
    for alt, rec in ([] if latch else ctx.get("alts") or ()):
        other = scan(_tail(alt), rec, _machine_clears(state, alt.stem))[0]
        if other:      # an unresolved pane of a shared cwd fails CLOSED
            return dict(other, via=alt.stem), found
    return latch, found


def _latch_of(ctx):
    return _evaluate(ctx)[0]


def _sessions(projects_dir, cwd):
    """The cwd's transcripts, newest first."""
    from watchdog import transcripts
    d = Path(projects_dir) / transcripts.encode_project_dir(cwd)
    try:
        return sorted(d.glob("*.jsonl"), key=lambda p: p.stat().st_mtime,
                      reverse=True)
    except OSError:
        return []


def _two_newest(projects_dir, cwd):
    files = _sessions(projects_dir, cwd)
    return (files[0] if files else None), (files[1] if len(files) > 1 else None)


def _own_session(ctx, pid, n, run, recs, projects_dir):
    """`n` (>1) claude panes share the cwd: point `ctx` at the session whose
    resume boundary matches this pane's claude start (#645). Unresolved (no
    start, 0 or >1 boundary owners), keep the newest and add the other
    candidates that were written at or after that start as `alts` (a session
    that ended before this claude started is not its own), so the pane fails
    CLOSED, and mark it not `own` (nothing it derives is persisted on a
    session record). No inheritance: the previous session of a shared cwd is
    not this pane's."""
    import watchdog
    from watchdog import transcripts
    cands = _sessions(projects_dir, ctx["cwd"])[:n + 1]
    start = watchdog._pane_claude_start_epoch(pid, run=run) if run else None
    own = [t for t in cands if start is not None
           and transcripts._transcript_resume_boundary_at(t, start)]
    if len(own) == 1:
        ctx.update(tpath=own[0], sid=own[0].stem, rec=recs.get(own[0].stem),
                   prev=None, prev_rec=None)
    else:
        ctx.update(own=False, prev=None, prev_rec=None, alts=[
            (t, recs.get(t.stem)) for t in cands if t != ctx["tpath"]
            and (start is None or _mtime(t) >= start)])


def _mtime(path):
    try:
        return os.path.getmtime(path)
    except OSError:
        return float("inf")       # unreadable: kept as a candidate (fail closed)


def _context(projects_dir, cwd, state, recs=None):
    tpath, prev = _two_newest(projects_dir, cwd)
    if recs is None:
        recs = state.get(STATE_KEY) if isinstance(state, dict) else None
    recs = recs if isinstance(recs, dict) else {}
    sid = tpath.stem if tpath else None
    return {"cwd": cwd, "tpath": tpath, "prev": prev, "sid": sid, "state": state,
            "rec": recs.get(sid), "prev_rec": recs.get(prev.stem) if prev else None}


def cwd_latch(projects_dir, cwd, state=None):
    """The latch for `cwd`'s newest session; a caller without `state` reads the
    sweep's (`refresh`)."""
    state = state if state is not None else _SWEEP.get("state")
    try:
        return _latch_of(_context(projects_dir, cwd, state))
    except Exception:          # noqa: BLE001 -- unreadable = no proof of a stop
        return None


def sid_latch(projects_dir, cwd, sid, state=None):
    """The latch for session `sid` of `cwd` (`deliver_goal` arms THAT session):
    its own transcript, inheriting from the cwd's next older session; the
    cwd's newest when `sid` has no transcript yet."""
    state = state if state is not None else _SWEEP.get("state")
    try:
        files = _sessions(projects_dir, cwd)
        idx = [p.stem for p in files].index(str(sid))
    except ValueError:
        return cwd_latch(projects_dir, cwd, state)
    try:
        recs = state.get(STATE_KEY) if isinstance(state, dict) else None
        recs = recs if isinstance(recs, dict) else {}
        prev = files[idx + 1] if idx + 1 < len(files) else None
        return _latch_of({"cwd": cwd, "tpath": files[idx], "sid": str(sid),
                          "prev": prev, "state": state, "rec": recs.get(str(sid)),
                          "prev_rec": recs.get(prev.stem) if prev else None})
    except Exception:          # noqa: BLE001 -- unreadable = no proof of a stop
        return None


def note_window(key, pane_id, dry_run=False):
    """Remember the session of tmux window `key` (the dual-agent impl window,
    #1060) while it exists — it shares its cwd with the main window — so
    `window_latch` judges THAT session once the window is gone. Only a pane
    resolved to its OWN session is remembered; an unresolved sweep keeps the
    previous record. Stamped with the sweep's `now`."""
    state = _SWEEP.get("state")
    ctx = _PANES.get(pane_id) if pane_id else None
    if dry_run or not isinstance(state, dict) or not ctx or not ctx.get("sid") \
            or not ctx.get("own", True):
        return
    if not isinstance(state.get(STATE_KEY), dict):
        state[STATE_KEY] = {}
    state[STATE_KEY]["win:%s" % key] = {"sid": ctx["sid"],
                                        "seen": _SWEEP.get("now")}


def window_latch(key, projects_dir, cwd):
    """The latch for window `key`'s last remembered session (`note_window`),
    else for `cwd`'s newest session."""
    state = _SWEEP.get("state")
    recs = state.get(STATE_KEY) if isinstance(state, dict) else None
    rec = recs.get("win:%s" % key) if isinstance(recs, dict) else None
    if isinstance(rec, dict) and rec.get("sid"):
        return sid_latch(projects_dir, cwd, rec["sid"], state)
    return cwd_latch(projects_dir, cwd, state)


def _stamp(path):
    try:
        st = os.stat(path)
        return (str(path), st.st_size, st.st_mtime_ns)
    except (OSError, TypeError):
        return None


def _memo_key(pane_id, ctx):
    return (pane_id, _stamp(ctx.get("tpath")), _stamp(ctx.get("prev")),
            tuple(_stamp(t) for t, _r in ctx.get("alts") or ()))


def _unmapped(pane_id):
    """The context of a pane `refresh` did not map: its cwd's newest session,
    from the sweep's pane inventory (fail CLOSED). None when the sweep never
    saw the pane or its cwd has no session."""
    cwd = (_SWEEP.get("cwds") or {}).get(pane_id)
    if not cwd or not _SWEEP.get("projects_dir"):
        return None
    try:
        ctx = _context(_SWEEP["projects_dir"], cwd, _SWEEP.get("state"))
    except Exception:          # noqa: BLE001 -- unreadable = no session to read
        return None
    if ctx.get("sid"):
        _PANES[pane_id] = ctx
        return ctx
    return None


def pane_latch(pane_id):
    """The latch for a pane this sweep (mapped by `refresh`, else its cwd's —
    `_unmapped`), re-read when its transcripts changed since (memoized on their
    size+mtime; `refresh` seeds the memo); None when nothing maps it."""
    ctx = _PANES.get(pane_id) or _unmapped(pane_id)
    if not ctx:
        return None
    key = _memo_key(pane_id, ctx)
    if key[1] is None:
        return None
    if key not in _MEMO:
        try:
            _MEMO[key] = _latch_of(ctx)
        except Exception:      # noqa: BLE001 -- unreadable = no proof of a stop
            _MEMO[key] = None
    return _MEMO[key]


def latch_sid(pane_id):
    """The session whose latch holds `pane_id` this sweep: the pane's own
    session, or its cwd's newest when the pane is unresolved or unmapped.
    None when nothing holds the pane, or when a sibling's `via` latch holds
    it."""
    latch = pane_latch(pane_id)
    ctx = _PANES.get(pane_id)
    return ctx.get("sid") if ctx and latch and not latch.get("via") else None


def withhold(pane_id, logs=None):
    """True iff `pane_id` is latched: the caller types NOTHING. Journals ONE
    `owner-stop latch: withheld` line per pane per sweep."""
    latch = pane_latch(pane_id)
    if not latch:
        return False
    if pane_id not in _WITHHELD and isinstance(logs, list):
        _WITHHELD.add(pane_id)
        logs.append("owner-stop latch: withheld every keystroke into %s (%s)"
                    % (pane_id, latch.get("fact")))
    return True


def _clock(ts):
    import time
    return time.strftime("%d.%m. %H:%M", time.localtime(ts)) if ts else "?"


def _exits(panes, projects_dir, run):
    """[(cwd, tpath)] — every tmux pane at a bare shell (no claude) whose cwd no
    live claude pane serves: the cwd's newest transcript is a session that ended
    there. Read from the sweep's memoized pane inventory."""
    from watchdog.resurrect import _SHELL_COMMANDS
    from watchdog.tmux_io import _pane_inventory_raw
    live = {str(pid) for pid, _c in panes or ()}
    live_cwds = {str(c) for _p, c in panes or ()}
    out, done = [], set()
    for line in (_pane_inventory_raw(run) or "").splitlines():
        parts = line.split("\t")
        if len(parts) < 3 or parts[0].strip() in live:
            continue
        cmd, cwd = parts[1].strip().lstrip("-"), parts[2].strip()
        if cmd not in _SHELL_COMMANDS or not cwd or cwd in live_cwds or cwd in done:
            continue
        done.add(cwd)
        tpath, _prev = _two_newest(projects_dir, cwd)
        if tpath:
            out.append((cwd, tpath))
    return out


def _hosts_claude(pane_pid):
    """True when the pane's process tree runs the Claude CLI in either launch
    shape (`tmux_io._pane_claude_pid`, issue 959 aware). A pane_pid that is
    not a pid, or an unreadable /proc, reads True: fail CLOSED, a real Claude
    is never taken for a dev server."""
    import watchdog
    root = str(pane_pid or "").strip()
    try:
        if not root.isdigit() or not os.listdir("/proc"):
            return True
    except OSError:            # the shared walk would read a fault as "no Claude"
        return True
    return watchdog._pane_claude_pid(root) is not None


def _all_panes(panes, run):
    """(claude panes, other panes, {pane_id: cwd}) from the sweep's memoized
    inventory. Claude panes = `panes` + every node/bun pane the job-20 riders
    iterate that hosts a Claude CLI (`_hosts_claude`); the other node/bun
    panes (a dev server) are still mapped — a rider may type there — but never
    count as a second Claude of their cwd nor keep the cwd live for the exit
    scan."""
    from watchdog.long_turn import _reconcile_candidate_panes
    from watchdog.tmux_io import _pane_inventory_raw
    cwds, ppids = {}, {}
    for line in (_pane_inventory_raw(run) or "").splitlines():
        parts = line.split("\t")
        if len(parts) >= 3 and parts[0].strip():
            cwds.setdefault(parts[0].strip(), parts[2].strip())
            ppids.setdefault(parts[0].strip(), parts[3].strip() if len(parts) > 3 else "")
    known = {str(p) for p, _c in panes or ()}
    claude, other = list(panes or ()), []
    for p, c, _cmd in _reconcile_candidate_panes(run):
        if p not in known:
            (claude if _hosts_claude(ppids.get(p)) else other).append((p, c))
    return claude, other, cwds


def _note_pane(recs, pid, cwd, held, now, dry_run, seen, owns=False):
    """A pane latched by what it DERIVES from another session — a shared-cwd
    sibling's latch (`via`), or anything a pane not resolved to its own
    session sees (an unresolved pane, a dev-server pane). `held` = [source
    sid, fact, ts] or None. ONE journal line per pane episode, kept under
    `pane:<pid>`; never on a session record another pane may own. `owns` =
    the pane now runs its own latched session: its hold moves to that
    session's record (which journals it), so no `cleared` line."""
    key = "pane:%s" % pid
    old = recs.get(key) if isinstance(recs.get(key), dict) else {}
    where = "%s pane %s" % (os.path.basename(str(cwd)) or cwd, pid)
    logs = []
    if held and old.get("held") != held:
        logs.append("owner-stop latch %s -> SET (%s of sid %s, pane not resolved "
                    "to its own session, %s): no machine keystroke until the "
                    "owner types there" % (where, held[1], held[0], _clock(held[2])))
    elif not held and old.get("held") and not owns:
        logs.append("owner-stop latch %s -> cleared (sid %s no longer holds it)"
                    % (where, old["held"][0]))
    if held:
        seen.add(key)
    if not dry_run and held:
        recs[key] = {"held": held, "seen": now}
    elif not dry_run:
        recs.pop(key, None)
    return logs


def _note_session(recs, sid, cwd, own, found, now, dry_run, quiet=False):
    """A session's record: persist its fact (`own`) and the clears matched to
    the watchdog's own disarm (`found`); journal SET / cleared once per
    episode. `quiet` = no pane owns the session this sweep: the unresolved
    pane's hold line carries the episode and the record is marked `q`. A
    pane that later owns a `q` record journals its SET then; a `q` record's
    clear is the pane's line; a record this session journalled journals its
    clear even when quiet."""
    old = recs.get(sid) if isinstance(recs.get(sid), dict) else {}
    where = "%s sid=%s" % (os.path.basename(str(cwd)) or cwd, sid)
    mcl = sorted(set(old.get("mclears") or ()) | set(found))[-MAX_MCLEARS:]
    by_pane = bool(old.get("q"))
    logs = []
    if own and not quiet and (by_pane or (old.get("fact"), old.get("ts"))
                              != (own["fact"], own.get("ts"))):
        logs.append("owner-stop latch %s -> SET (%s%s, %s): no machine keystroke "
                    "and no /goal arm until the owner types a new prompt"
                    % (where, own["fact"], " in the previous session"
                       if own.get("inherited") else "", _clock(own.get("ts"))))
    elif not own and old.get("fact") and not by_pane:
        logs.append("owner-stop latch %s -> cleared (%s)" % (
            where, "its transcript no longer holds a stop" if quiet
            else "the owner typed a new prompt"))
    if not dry_run:
        new = dict({"seen": now}, **({"mclears": mcl} if mcl else {}))
        if own:
            new.update(fact=own["fact"], ts=own.get("ts") or 0,
                       **({"q": 1} if quiet else {}))
        if own or mcl:
            recs[sid] = new
        else:
            recs.pop(sid, None)
    return logs


def refresh(state, panes, projects_dir, now, dry_run=False, run=None):
    """Once per sweep, BEFORE any keystroke job: latch every session whose
    claude left its pane (`_exits`, needs `run`), map every claude/node/bun pane
    to its transcripts, persist each session's latch and journal its
    transitions (SET once per episode, cleared once). Returns the journal lines."""
    logs = reset() or []
    if not isinstance(state, dict):
        return logs
    _SWEEP.update(state=state, projects_dir=projects_dir, now=now)
    others = []
    if run:
        try:
            panes, others, _SWEEP["cwds"] = _all_panes(panes, run)
        except Exception as e:     # noqa: BLE001 -- an inventory fault never stops the sweep
            logs.append("owner-stop latch: pane inventory unreadable (%r), claude "
                        "panes only" % (e,))
    recs = state.get(STATE_KEY)
    recs = dict(recs) if isinstance(recs, dict) else {}
    try:
        from watchdog.session_restart import waiting    # ended by a crash or a restart, not by the owner (#1536)
        exits = [x for x in _exits(panes, projects_dir, run) if x[1].stem not in waiting(state)] if run else ()
    except Exception as e:         # noqa: BLE001 -- a pane-scan fault never stops the sweep
        exits = ()
        logs.append("owner-stop latch: exit scan failed (%r), no exit latched" % (e,))
    for cwd, tpath in exits:
        rec = recs.get(tpath.stem)
        if not isinstance(rec, dict) or not rec.get("fact"):
            try:   # the session's END: nothing in it happened after the exit
                rec = dict(rec or {}, fact="exit", ts=max([os.path.getmtime(tpath)] + [
                    t for t in (_ts(e) for e in _tail(tpath)) if t]))
            except OSError:
                continue
            logs.append("owner-stop latch %s sid=%s -> SET (exit: no claude in the "
                        "pane): the next session there gets no machine keystroke "
                        "until the owner types" % (os.path.basename(cwd) or cwd,
                                                     tpath.stem))
        if not dry_run:
            recs[tpath.stem] = dict(rec, seen=now)
    seen, shared, unclaimed = set(), {}, {}
    for _p, cwd in panes or ():
        shared[cwd] = shared.get(cwd, 0) + 1
    for pid, cwd in list(panes or ()) + others:
        try:
            ctx = _context(projects_dir, cwd, state, recs)
            if (pid, cwd) in others:
                ctx["own"] = False        # a dev server: maps, never owns
            elif ctx["sid"] and shared.get(cwd, 0) > 1:
                _own_session(ctx, pid, shared[cwd], run, recs, projects_dir)
            latch, found = _evaluate(ctx) if ctx["sid"] else (None, [])
        except Exception as e:     # noqa: BLE001 -- one bad pane never stops the sweep
            logs.append("owner-stop latch %s -> unreadable (%r), not latched" % (pid, e))
            continue
        sid = ctx["sid"]
        if not sid:
            continue
        _PANES[pid] = ctx
        _MEMO[_memo_key(pid, ctx)] = latch      # the sweep's first check reads no tail
        mine = ctx.get("own", True)
        derived = latch if latch and (latch.get("via") or not mine) else None
        src = derived and (derived.get("via") or (
            ctx["prev"].stem if derived.get("inherited") and ctx.get("prev") else sid))
        logs += _note_pane(recs, pid, cwd, [src, derived["fact"], derived.get("ts")]
                           if derived else None, now, dry_run, seen,
                           owns=bool(mine and latch and not derived))
        if mine:                            # only a pane's OWN session is persisted
            seen.add(sid)
            logs += _note_session(recs, sid, cwd, None if derived else latch, found,
                                  now, dry_run)
            ctx["rec"] = recs.get(sid)
        else:   # what its OWN transcript says is still that session's fact
            unclaimed.setdefault(sid, (cwd, None if latch and (
                latch.get("via") or latch.get("inherited")) else latch, found, ctx))
    for sid, (cwd, fact, found, ctx) in unclaimed.items():
        if sid not in seen:              # no pane owns it this sweep
            seen.add(sid)
            logs += _note_session(recs, sid, cwd, fact, found, now, dry_run,
                                  quiet=True)
            ctx["rec"] = recs.get(sid)
    if not dry_run:
        for sid in [k for k, v in recs.items() if k not in seen and (
                not isinstance(v, dict) or not isinstance(v.get("seen"), (int, float))
                or now - v["seen"] > RECORD_TTL_S)]:
            recs.pop(sid, None)
        if recs:
            state[STATE_KEY] = recs
        else:
            state.pop(STATE_KEY, None)     # no empty namespace in a quiet state
    return logs
