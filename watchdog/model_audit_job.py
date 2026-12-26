"""#871/#991 — model-FLOAT audit job (machine-channel only, never an owner ping).

Hourly, reads the newest-assistant model of every live pane's MAIN transcript
and every RECENT subagent transcript under it (recency-windowed — see
`MODEL_AUDIT_SUBAGENT_RECENCY_S`, #871 fix), and JOURNALS any
model on the BAN-LIST (`airuleset.BANNED_MODELS` — Opus 5; #991 narrowed this
from the exact-id allowlist to the ban-list, since the working model may
legitimately float onto sonnet/haiku/another allowlisted tier). The audit is
about sessions that CAN STILL FLOAT —
i.e. LIVE state only — so a subagent transcript is considered ONLY when its
mtime is within the shared recency window; a subagent dispatched weeks ago
(long dead, possibly from before the ban even existed) is not a live float
risk and is never journaled. Bounded by construction (a per-pane recency
window, not a "walk the whole history" scan), so this stays cheap per 60s
sweep even though it now checks every recent subagent, not just the newest.

Machine-channel ONLY (the #850 repo-health class): it returns journal LOG lines
and NEVER pings the owner (this module deliberately imports no `notify` send
path). The owner's remedy per floated session is `/model -> MANAGED_MODEL`, or a
relaunch (which re-lands the launch pin). Read-only — never keystrokes, never
writes (feedback_never_keystroke_human_active_pane / no_manual_pane_nudges).
"""

import glob
import os
import time

MODEL_AUDIT_INTERVAL_S = 3600

# #871 — a live pane's `subagents/` dir accumulates EVERY subagent this
# session has EVER dispatched, over its whole multi-week lifetime. Walking
# the WHOLE history (the pre-fix behaviour) reported ~1200 long-dead
# subagents on a single audit run -- weeks-old, already-terminated
# `claude-opus-5` transcripts from before the ban even existed are not a
# live FLOAT risk. The audit is about sessions that CAN STILL FLOAT, i.e.
# LIVE state only, so a subagent transcript is considered ONLY when its
# mtime is within this window of "now".
MODEL_AUDIT_SUBAGENT_RECENCY_S = 7200  # 2h


def subagent_transcripts(main_path, now=None,
                         recency=MODEL_AUDIT_SUBAGENT_RECENCY_S):
    """Every subagent transcript under a main transcript's session dir --
    `<main.parent>/<main.stem>/subagents/**/*.jsonl` (the #6 layout) -- whose
    mtime is within `recency` seconds of `now` (default: time.time() at call
    time). A transcript older than the window is a dead historical subagent,
    not a live float risk, and is excluded (#871). [] on any error / no
    subagents dir / an unreadable file. Read-only."""
    try:
        base = os.path.join(os.path.dirname(main_path),
                            os.path.splitext(os.path.basename(main_path))[0],
                            "subagents")
        if not os.path.isdir(base):
            return []
        when = time.time() if now is None else now
        out = []
        for p in sorted(glob.glob(os.path.join(base, "**", "*.jsonl"),
                                  recursive=True)):
            try:
                if (when - os.path.getmtime(p)) <= recency:
                    out.append(p)
            except OSError:
                continue
        return out
    except OSError:
        return []


def _flag(read_model, path, kind, pane, cwd, out):
    import airuleset
    m = read_model(path)
    # #991: the AUDIT ban-list predicate — flags only a BANNED model (Opus 5),
    # tolerating a served dated snapshot / provider prefix. A pane on any
    # allowlisted tier (incl. sonnet/haiku) is never journaled.
    if m and airuleset.is_banned_model_for_audit(m):
        out.append("model-float %s pane=%s model=%s cwd=%s "
                    "(BANNED model — /model -> %s or relaunch)"
                    % (kind, pane, m, cwd, airuleset.MANAGED_MODEL))


def model_float_audit_job(now, state, panes, projects_dir, read_model,
                          find_transcript, subagent_transcripts,
                          interval=MODEL_AUDIT_INTERVAL_S, dry_run=False,
                          due_fn=None):
    """Return journal log lines for every live pane/subagent on a banned model.
    Hourly-gated via `state["model_audit_last_ts"]`. Dependency-injected for
    tests. NEVER pings the owner. `dry_run` does not change behaviour (this job
    is already side-effect-free beyond journaling) but is accepted for the
    uniform job signature.

    `subagent_transcripts(main_path, now)` returns EVERY subagent transcript
    path within the recency window (in production wiring, this is
    `subagent_transcripts` above). A transcript path already
    flagged for an earlier pane in this SAME sweep (e.g. two panes resolving
    to the same main transcript) is checked at most once."""
    if due_fn is None:
        from .repo_health import _sweep_due
        due_fn = _sweep_due
    if not due_fn(state, "model_audit_last_ts", now, interval):
        return []
    out = []
    seen_sub = set()
    for pane, cwd in panes:
        tr = find_transcript(projects_dir, cwd)
        if not tr:
            continue
        main_path = tr[0] if isinstance(tr, tuple) else tr
        if not main_path:
            continue
        _flag(read_model, main_path, "main", pane, cwd, out)
        for sub in subagent_transcripts(main_path, now):
            if str(sub) in seen_sub:
                continue
            seen_sub.add(str(sub))
            _flag(read_model, sub, "sub", pane, cwd, out)
    state["model_audit_last_ts"] = now
    return out
