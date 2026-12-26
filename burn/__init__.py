"""Token-spend attribution: the hourly row, its fleet merge and the two alerts.

Ported from a scratch analyzer that measured the 2026-07 burn behind the
whole cost-fix package (#37): ~$13,600 across all 6 managed boxes over 8
days, 76% Fable 5 (running as the MAIN session model, not the advisor shape
the rules mandate), 92% of that spend in input context (cache read + cache
write) vs 8% output. See `modules/core/model-awareness.md` for the pricing
table this module mirrors and the Opus-5-era default-tier policy this
measurement justified (`MANAGED_MODEL` in airuleset.py).

Walks `~/.claude/projects/` (Claude Code's own transcript store — every
top-level session file AND every nested `subagents/agent-*.jsonl`, #149),
parses each assistant `message.usage` entry, and aggregates by model / day /
project / main-vs-sidechain. The watchdog calls it once an hour (jobs 13, 16
and 19, `watchdog/burn_jobs.py`); claudy reads the merged file. stdlib only.
"""
import datetime
import gzip
import json
import os
import zlib
from collections import defaultdict
from pathlib import Path

from .fleet_tail import (_parse_ts, burn_alert_since, _reset_dt,  # noqa: F401
                         in_weekly_window, read_rows_since,
                         shared_weekly_window, weekly_window_start)
from .host_detail import (FLEET_WEEKLY_CANDIDATE_MAX_AGE, SessionAgg,  # noqa: F401
                          _weekly_candidate_is_fresh, session_id_of,
                          snapshot_sessions, weekly_windows)


class _SafeGzLines:
    """A context-manager line iterator over a `.jsonl.gz` that treats a corrupt
    or truncated stream as end-of-file (#1117).

    gzip decompression is LAZY — a corrupt / truncated `.jsonl.gz` does not fail
    at open, it raises (`EOFError`, `gzip.BadGzipFile` — itself an `OSError` —
    or `zlib.error`) partway through iteration. The plain `open(errors="replace")`
    path never had that failure mode: decode errors are silently replaced and
    iteration never raises, so one bad transcript could never abort a whole burn
    report. This wrapper restores that property for the gz path — the readers
    keep using `with fh:` / `for line in fh:` unchanged, and a decompression
    failure simply stops the file early (partial data already read is kept),
    never propagating out to crash `scan` (and the watchdog burn jobs that
    call it)."""

    def __init__(self, fh):
        self._fh = fh

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self._fh.close()
        return False

    def __iter__(self):
        try:
            for line in self._fh:
                yield line
        except (OSError, EOFError, zlib.error):
            return


def _open_transcript(path):
    """Open a transcript for text reading, transparently decompressing a
    `.jsonl.gz` (#1117).

    The disk-guard pressure drain gzips transcripts in place (2-day floor on
    shared-stream boxes, #925) via `cli_scratch_sweep._compress_transcript_file`
    (#410), which `os.utime()`-stamps the `.gz` with the ORIGINAL mtime — so a
    compressed file can still sit inside the 7-day burn window. Every burn
    reader routes its transcript reads through here so a `.jsonl.gz` counts
    exactly like its plain twin. `encoding="utf-8"` (transcripts are UTF-8 JSON)
    + `errors="replace"` are pinned on BOTH branches so the gz read is
    byte-for-byte equivalent to the plain read regardless of the box's locale.
    A `.gz` is wrapped so a corrupt stream degrades to EOF instead of raising
    mid-iteration (see `_SafeGzLines`)."""
    if path.endswith(".gz"):
        return _SafeGzLines(
            gzip.open(path, "rt", encoding="utf-8", errors="replace"))
    return open(path, "r", encoding="utf-8", errors="replace")

# per-Mtok (input, cache_write, cache_read, output) — Opus-5-era pricing, the
# SAME table `modules/core/model-awareness.md` documents. `cache_write` here
# is the 5-min rate; Opus's 1-hour $10/Mtok rate isn't separately tracked
# (transcripts don't record which TTL a given write used).
PRICE = {
    "fable": (10.0, 12.5, 1.0, 50.0),
    "opus": (5.0, 6.25, 0.5, 25.0),
    "sonnet": (2.0, 2.5, 0.2, 10.0),
    "haiku": (1.0, 1.25, 0.1, 5.0),
}


def tier(model):
    """Map a `message.model` id (e.g. `claude-fable-5-1[1m]`) to a PRICE key, or
    'other' when unrecognized (never crashes on an unknown/foreign model).

    #1119: `claude-opus-5-5[1m]` (the managed main, which bare subagents inherit) maps
    to the `opus` price key by substring, since a separate Opus 5.5 per-Mtok
    rate is not known from a primary source in this repo — the Opus family key
    is the honest best-available cost basis. The `opus` key is checked before
    `sonnet`/`haiku` in PRICE-insertion order, so the match is unambiguous."""
    m = (model or "").lower()
    for k in PRICE:
        if k in m:
            return k
    return "other"


def _empty_row():
    return [0, 0, 0, 0, 0.0, 0]   # in, cache_w, cache_r, out, usd, msgs


def _dump(d, top=None):
    items = sorted(d.items(), key=lambda kv: -kv[1][4])
    if top:
        items = items[:top]
    return {k: {"in": v[0], "cache_w": v[1], "cache_r": v[2], "out": v[3],
                "usd": round(v[4], 2), "msgs": v[5]} for k, v in items}


def scan(root, days=7, now=None):
    """Walk EVERY transcript under `root` — the top-level session file AND
    any nested transcript (`subagents/agent-*.jsonl` at any depth) reachable
    via `_split_transcripts()` (#149: the old `root/*/*.jsonl` glob was
    two-level-only and never reached a subagent transcript at all, so
    `isSidechain` — which appears ONLY there — was always False and
    `main_vs_sidechain` reported a false 100%-MAIN split). All three of
    `_split_transcripts()`'s kinds (main/sub/other) are scanned here — spend
    is spend.

    Returns the printable {in, cache_w, cache_r, out, usd, msgs} shape per
    bucket, grouped by model / day / project / main-vs-sidechain. A file
    whose mtime is older than the cutoff is skipped WITHOUT being opened
    (cheap on a directory with years of transcripts); a line without `usage`
    or with an unparsable timestamp is skipped.

    Aggregation is per-REQUEST, not per-line (#149): Claude Code writes one API response as several
    transcript lines (one per content block — `thinking`, then each
    `tool_use`), each carrying a COPY of the same request-level `usage` —
    counting every line inflated turns/tokens ~2.13x on real data. Each
    file's lines are first folded into per-request state via the shared
    `_fold_usage_line()` helper, then aggregated ONCE per request — which also means an all-zero-
    usage line (the `<synthetic>` interrupt/error placeholder shape) is
    dropped before it ever reaches `by_model`/`msgs`, since
    `_fold_usage_line()` folds nothing for it. Tool-use counting is the one
    exception: a request's `tool_use` blocks are spread across its several
    lines, so `by_hour_tools` still inspects every raw LINE's content,
    independent of the request fold. A folded request whose timestamp is
    OUTSIDE `[cutoff, now]` is dropped too — both too old AND future-dated
    (a clock-skew/malformed-timestamp artifact)."""
    now = now or datetime.datetime.now(datetime.timezone.utc)
    cutoff = now - datetime.timedelta(days=days)
    agg = defaultdict(_empty_row)
    by_day = defaultdict(_empty_row)
    by_proj = defaultdict(_empty_row)
    by_day_model = defaultdict(_empty_row)
    by_hour = defaultdict(_empty_row)
    by_hour_model = defaultdict(_empty_row)
    side = defaultdict(_empty_row)
    # #80: MAIN-agent tool-call counts per hour. The lever behind the burn is
    # the NUMBER of main-agent turns (each re-sends the whole context), so
    # the Bash:Agent ratio is the metric — counted here, in the pass that is
    # already walking every assistant entry, rather than by a second parser.
    by_hour_tools = defaultdict(lambda: [0, 0])       # hour -> [bash, agent]
    sessions = SessionAgg()      # #1154: per-session split of the same requests
    files = 0
    lines = 0
    for path, proj, kind in _split_transcripts(root):
        sid = session_id_of(path, root, proj)
        try:
            mt = datetime.datetime.fromtimestamp(
                os.path.getmtime(path), datetime.timezone.utc)
            if mt < cutoff:
                continue
        except OSError:
            continue
        files += 1
        try:
            fh = _open_transcript(path)
        except OSError:
            continue
        with fh:
            order = []
            reqs = {}
            req_meta = {}
            for line in fh:
                if '"usage"' not in line:
                    continue
                try:
                    e = json.loads(line)
                except ValueError:
                    continue
                msg = e.get("message") or {}
                sc = bool(e.get("isSidechain"))
                sessions.note_cwd(sid, e.get("cwd"), kind == "main")
                # Tool-use counting sees every raw LINE (a request's blocks
                # are spread across several lines) — independent of the
                # per-request fold below.
                if not sc:
                    blocks = msg.get("content")
                    if isinstance(blocks, list):
                        ts_line = e.get("timestamp") or ""
                        try:
                            t_line = datetime.datetime.fromisoformat(
                                ts_line.replace("Z", "+00:00"))
                        except ValueError:
                            t_line = None
                        if t_line is not None and t_line >= cutoff:
                            hour_line = t_line.astimezone().strftime("%Y-%m-%dT%H:00")
                            counts = by_hour_tools[hour_line]
                            for b in blocks:
                                if not isinstance(b, dict) or b.get("type") != "tool_use":
                                    continue
                                nm = b.get("name")
                                if nm == "Bash":
                                    counts[0] += 1
                                elif nm in ("Agent", "Task"):
                                    counts[1] += 1
                rid = _fold_usage_line(e, order, reqs)
                if rid is not None:
                    meta = req_meta.setdefault(rid, {})
                    if msg.get("model"):
                        meta["model"] = msg.get("model")
                    meta["sc"] = meta.get("sc", False) or sc
            for rid in order:
                r = reqs[rid]
                t = r.get("ts")
                if t is None or t < cutoff or t > now:
                    continue
                lines += 1
                meta = req_meta.get(rid) or {}
                model = meta.get("model") or "?"
                tr = tier(model)
                i, cw, cr, o = r["in"], r["cache_w"], r["cache_r"], r["out"]
                p = PRICE.get(tr)
                usd = (i * p[0] + cw * p[1] + cr * p[2] + o * p[3]) / 1e6 if p else 0.0
                local_t = t.astimezone()
                day = local_t.strftime("%Y-%m-%d")
                hour = local_t.strftime("%Y-%m-%dT%H:00")
                sc = meta.get("sc", False)
                for d, k in (
                    (agg, model), (by_day, day), (by_proj, proj),
                    (by_day_model, day + "|" + tr),
                    (by_hour, hour), (by_hour_model, hour + "|" + model),
                    (side, ("sidechain" if sc else "main") + "|" + tr),
                ):
                    row = d[k]
                    row[0] += i
                    row[1] += cw
                    row[2] += cr
                    row[3] += o
                    row[4] += usd
                    row[5] += 1
                sessions.add(hour, sid, proj, model, usd)
    return {
        "files_scanned": files,
        "usage_lines": lines,
        "days": days,
        "by_model": _dump(agg),
        "by_day": dict(sorted(_dump(by_day).items())),
        "by_day_tier": dict(sorted(_dump(by_day_model).items())),
        "by_hour": dict(sorted(_dump(by_hour).items())),
        "by_hour_model": dict(sorted(_dump(by_hour_model).items())),
        "by_hour_session": sessions.dump(),
        "by_project": _dump(by_proj, top=12),
        "main_vs_sidechain": _dump(side),
        "by_hour_main_tools": {k: {"bash": v[0], "agent": v[1]}
                               for k, v in sorted(by_hour_tools.items())},
    }


def _blank_row():
    return {"in": 0, "cache_w": 0, "cache_r": 0, "out": 0, "usd": 0.0, "msgs": 0}


def burn_history_dir():
    """`~/.claude/burn-history/` — resolved at CALL time (never a frozen
    module-level constant): `Path.home()` reads `$HOME` when invoked, and a
    constant computed at import time would freeze whatever `$HOME` was at
    first `import burn` — silently wrong for any test (or any caller) that
    points `$HOME` elsewhere afterward."""
    return Path.home() / ".claude" / "burn-history"


def snapshots_path():
    return burn_history_dir() / "snapshots.jsonl"


def hourly_snapshot(now, root=None, host=None, user=None, days=2,
                    usage_cache_path=None):
    """Aggregate the PREVIOUS full hour (the hour immediately before the one
    `now` falls in) into the single-JSON-line shape `snapshots.jsonl` wants:
    `{"ts", "host", "user", "window_h": 1, "usd", "msgs", "avg_ctx",
    "scope": "agents", "account_email", "by_model": {<model>: <usd>, ...}}`.

    Reuses `scan()`'s per-line parser (no second transcript parser) — this
    just picks the ONE hour bucket out of its `by_hour` / `by_hour_model`
    breakdown. `days` only bounds how many transcript FILES `scan()` even
    opens (a small window trivially covers "the previous hour" since a
    file's mtime cutoff check is on WALL-CLOCK age, not on the target hour);
    it is not the reporting window itself. `now` must be a timezone-aware
    datetime (the same convention `scan()` uses).

    `"scope": "agents"` (#149) marks this row as belonging to the post-
    reconciliation era, where `scan()` (and therefore this figure) includes
    subagent spend alongside main-session spend. A row written before #149
    has NO `scope` key at all — `hourly_burn_alert()` only compares rows that
    carry the SAME scope, so an hour after the deploy boundary never reads as
    a false spike.

    `"account_email"` (#269) is the SAME field `watchdog.write_usage_cache()`
    already writes into `~/.claude/airuleset-usage-cache.json` (the field
    `statusbar.account_email_segment` renders) — read here via
    `load_usage_cache(usage_cache_path)` so fleet reporting can map a box to
    the Anthropic subscription account it is spending against.
    `usage_cache_path` defaults to the module's own `usage_cache_path()`
    (the real local cache) and is only overridden in tests; "" on any
    missing/unreadable/malformed cache — never blocks or crashes, mirroring
    `write_usage_cache()`'s own degrade-to-"" convention for this exact
    field. "Malformed" explicitly includes a cache file that parses as
    valid JSON but is NOT an object (e.g. a bare string/number/list) —
    `load_usage_cache()` only returns `None` on an unparseable file, so a
    JSON-valid-but-wrong-shape cache is caught HERE with its own
    `isinstance` check, never passed through to `.get()`.

    #1154 (additive): `"sessions"` splits this hour's `usd` per session and
    `"weekly_window"` lists every cached weekly window with its scope and a
    `stale` verdict; see `burn/host_detail.py` for both shapes."""
    root = root or os.path.expanduser("~/.claude/projects")
    data = scan(root, days=days, now=now)
    end = now.astimezone().replace(minute=0, second=0, microsecond=0)
    start = end - datetime.timedelta(hours=1)
    hour_key = start.strftime("%Y-%m-%dT%H:00")
    row = data["by_hour"].get(hour_key) or _blank_row()
    prefix = hour_key + "|"
    by_model = {k[len(prefix):]: v["usd"]
                for k, v in data["by_hour_model"].items() if k.startswith(prefix)}
    msgs = row["msgs"]
    avg_ctx = int(round((row["cache_r"] + row["cache_w"]) / msgs)) if msgs else 0
    tools = data.get("by_hour_main_tools", {}).get(hour_key) or {}
    usage_cache = load_usage_cache(usage_cache_path)
    if not isinstance(usage_cache, dict):
        usage_cache = None
    return {
        "ts": start.isoformat(),
        "host": host or os.uname().nodename,
        "user": user or os.environ.get("USER", "?"),
        "window_h": 1,
        "scope": "agents",
        "usd": round(row["usd"], 4),
        "msgs": msgs,
        "avg_ctx": avg_ctx,
        "by_model": {k: round(v, 4) for k, v in by_model.items()},
        # #80: the dispatch-ratio inputs — MAIN-agent Bash calls vs Agent/Task
        # dispatches in this hour. `main_bash / main_agent` IS the acceptance
        # metric ("under 5:1"), now readable from the file instead of from a
        # hand-run script over a 23MB transcript.
        "main_bash": int(tools.get("bash", 0)),
        "main_agent": int(tools.get("agent", 0)),
        "account_email": (usage_cache or {}).get("account_email") or "",
        # #1154: per-session split of THIS hour + every weekly window with scope.
        "sessions": snapshot_sessions(data.get("by_hour_session"), hour_key),
        "weekly_window": weekly_windows(usage_cache, now.timestamp()),
    }


def _read_jsonl(path):
    """Every parseable JSON object line in `path`, skipping blank/malformed
    lines. Never raises — a corrupt/missing history file must not break
    the hourly jobs."""
    rows = []
    try:
        with open(path, "r", errors="replace") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    rows.append(json.loads(line))
                except ValueError:
                    continue
    except OSError:
        return []
    return rows


def load_snapshots(path=None):
    return _read_jsonl(path or snapshots_path())


def hour_bucket_of_ts(ts_str):
    """Epoch-hour bucket (`int(epoch_seconds // 3600)`) of an ISO-8601
    timestamp STRING, converted to UTC first — comparing raw hour-of-day
    digits (or the raw string) across differing UTC offsets is exactly the
    #60 bug (gk writes `+00:00`, dev1 `+02:00` — the SAME instant renders
    with different hour digits in each). None when `ts_str` is missing,
    None, or unparsable — callers treat that as "can't verify freshness"
    and error rather than trusting it.

    The single canonical implementation — `airuleset._hour_bucket_of_ts`
    (used by `_fleet_remote_row`) and `watchdog.fleet_burn_job`'s own
    local-row freshness check (#63) both delegate here, so the "which hour
    bucket is this timestamp in" question can never drift between the two
    call sites again."""
    dt = _parse_ts(ts_str)
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=datetime.timezone.utc)
    return int(dt.timestamp() // 3600)


# --------------------------------------------------------------------------- #
# #55 follow-up (2026-07-25) — FLEET monitoring. Job 13 above only ever
# measured THIS box. The user's ask: "zacat aj v hodinovych intervaloch
# vyhodnocovat stav spotreby tokenov cez monitorovanu sadu claude targetov" —
# i.e. dev1, dev2, gatekeeper, and montalu/marek/david@subdev, merged into ONE
# hourly view, with an automatic sustainability read against the weekly
# token-usage cache and a budget-exceeded ping. The network/ssh collection
# lives in `cli_burn._watchdog_fleet_fetch` —
# everything HERE stays a pure function over already-collected data, per the
# ticket's own testing note ("burn/ je cista funkcia nad datami").
# --------------------------------------------------------------------------- #

def fleet_path():
    return burn_history_dir() / "fleet.jsonl"


def load_fleet(path=None, since=None):
    """Every row, or with an aware `since` only rows with `ts >= since`, read
    backwards from the end (#1154 part 2: `fleet_tail`; the file is never
    trimmed — claudy reads it as history)."""
    if since is None:
        return _read_jsonl(path or fleet_path())
    return read_rows_since(path or fleet_path(), since)


def usage_cache_path():
    """`~/.claude/airuleset-usage-cache.json` — the SAME file
    `watchdog.write_usage_cache()` maintains (path string duplicated
    deliberately: `burn` must never import `watchdog`, which already imports
    `burn` — see `hourly_snapshot()`'s call from `watchdog.burn_snapshot_job`
    — so importing the constant back would be circular). Resolved at CALL
    time like every other path helper in this module."""
    return Path.home() / ".claude" / "airuleset-usage-cache.json"


def load_usage_cache(path=None):
    """Best-effort read of the watchdog's usage cache; None on any
    missing/corrupt file. Never raises."""
    path = path or usage_cache_path()
    try:
        with open(path) as f:
            return json.load(f)
    except Exception:
        return None


def merge_fleet_row(ts, host_rows, weekly_pct=None, resets_at=None):
    """Pure merge of one collection cycle's per-host rows into the single
    fleet.jsonl row shape: `{ts, per_host, total_usd, total_msgs,
    weighted_avg_ctx}` (+ `weekly_pct`/`resets_at` when given — carried
    forward hourly so `observed_pct_per_day()` gets a genuine time series
    with no separate history file). A host whose row is missing/None or
    carries an `"error"` key is excluded from the totals but still appears in
    `per_host` as `{"error": <msg>}` — one bad host (ssh timeout, fail2ban
    ban, corrupt JSON) never drops the rest of the fleet. A row that isn't
    even a dict (a remote line that parsed to a bare number/list/string) is
    reported as `"malformed row"` rather than crashing — never raises.

    A `"stale": True` marker on an input row (set by
    `airuleset._fleet_remote_row` when the remote's latest line is for the
    WRONG hour — #60) is carried through into `per_host` unchanged, so
    a reader can tell "no sample for this hour yet" from a hard collection
    failure ("couldn't reach the host at all") — both are excluded from the totals the same way, but
    they mean different things to the reader.

    #149/F6 (STRICT unanimity, not best-effort): the merged row carries
    `"scope": "agents"` ONLY when EVERY CONTRIBUTING (non-error) host row
    carries it (the post-subagent-reconciliation shape `hourly_snapshot()`
    now stamps) — letting `hourly_burn_alert()`'s REL-median / weekly-step
    checks tell a genuinely new-scope fleet row apart from an old one. An
    earlier best-effort version tagged the merged row if ANY host carried
    it — a mixed old+new fleet hour (one host already reconciled, one not)
    got tagged anyway, poisoning the REL baseline with an hour that still
    partly excludes subagent spend. A merged row with ZERO contributors
    (every host errored) is never tagged either — "unanimous over an empty
    set" is not the same claim as "confirmed new-scope". It still
    self-corrects naturally: an untagged (mixed or contributor-less) row is
    simply excluded from every scope-gated comparison, exactly like any
    other pre-#149 row, until every contributing host is pushed."""
    per_host = {}
    total_usd = 0.0
    total_msgs = 0
    weighted_ctx_sum = 0.0
    total_main_bash = 0
    total_main_agent = 0
    saw_contributor = False
    all_agents_scope = True
    for name, row in (host_rows or {}).items():
        if row is None or row == {}:
            per_host[name] = {"error": "no data"}
            continue
        if not isinstance(row, dict):
            per_host[name] = {"error": "malformed row"}
            continue
        if row.get("error"):
            entry = {"error": row.get("error")}
            if row.get("stale"):
                entry["stale"] = True
            per_host[name] = entry
            continue
        usd = float(row.get("usd", 0.0) or 0.0)
        msgs = int(row.get("msgs", 0) or 0)
        avg_ctx = int(row.get("avg_ctx", 0) or 0)
        # #80: a box that has not been pushed yet sends no main_bash/
        # main_agent — count it as zero, never crash on the missing key.
        main_bash = int(row.get("main_bash", 0) or 0)
        main_agent = int(row.get("main_agent", 0) or 0)
        per_host[name] = {"usd": round(usd, 4), "msgs": msgs, "avg_ctx": avg_ctx,
                          "main_bash": main_bash, "main_agent": main_agent,
                          "by_model": row.get("by_model") or {},
                          # #269: box->account mapping — piggybacks on the
                          # SAME collection round-trip, no new ssh reads.
                          "account_email": row.get("account_email") or "",
                          # #286: this host's OWN weekly %/reset (from ITS
                          # OWN local usage cache, fetched over the SAME ssh
                          # round-trip by `_fleet_remote_row`) — present but
                          # None when unavailable (mirrors account_email's
                          # own present-but-blank convention).
                          "weekly_pct": row.get("weekly_pct"),
                          "resets_at": row.get("resets_at"),
                          # #286-review: the WRITE TIME of the remote cache
                          # this percent came from, so a reader can refuse a
                          # stale one; present but None like `weekly_pct`.
                          "weekly_ts": row.get("weekly_ts")}
        for k in ("sessions", "weekly_window"):      # #1154, additive
            if k in row:
                per_host[name][k] = row[k]
        total_usd += usd
        total_msgs += msgs
        weighted_ctx_sum += avg_ctx * msgs
        total_main_bash += main_bash
        total_main_agent += main_agent
        saw_contributor = True
        if row.get("scope") != "agents":
            all_agents_scope = False
    out = {
        "ts": ts,
        "per_host": per_host,
        "total_usd": round(total_usd, 4),
        "total_msgs": total_msgs,
        "weighted_avg_ctx": int(round(weighted_ctx_sum / total_msgs)) if total_msgs else 0,
        "total_main_bash": total_main_bash,
        "total_main_agent": total_main_agent,
    }
    if saw_contributor and all_agents_scope:
        out["scope"] = "agents"
    if weekly_pct is not None:
        out["weekly_pct"] = weekly_pct
    if resets_at is not None:
        out["resets_at"] = resets_at
    return out


def weekly_budget(cache, now=None):
    """{'weekly_pct', 'resets_at', 'remaining_days', 'budget_pct_per_day'}
    from the usage cache's shared weekly window — `budget_pct_per_day` is the
    remaining allowance spread evenly over the remaining days (the rate that
    would land at exactly 100% right at reset). None when no weekly window is
    cached at all (fresh box, cache not yet written)."""
    now = now or datetime.datetime.now(datetime.timezone.utc)
    wk = shared_weekly_window(cache)
    if not wk:
        return None
    pct, resets_at = wk
    reset_dt = _reset_dt(resets_at)       # naive = UTC; one parser (#1154)
    if reset_dt is None:
        return {"weekly_pct": pct, "resets_at": resets_at,
                "remaining_days": None, "budget_pct_per_day": None}
    remaining_days = max((reset_dt - now).total_seconds() / 86400.0, 0.0)
    budget = ((100.0 - pct) / remaining_days) if remaining_days > 0 else None
    return {"weekly_pct": pct, "resets_at": resets_at,
            "remaining_days": round(remaining_days, 2),
            "budget_pct_per_day": round(budget, 2) if budget is not None else None}


MIN_PACE_SPAN_H = 12   # hours of in-window samples before a pace is given


def observed_pct_per_day(rows, resets_at=None):
    """Observed weekly-% consumption rate (%/day), from the OLDEST and NEWEST
    fleet rows that carry a `weekly_pct` sample (each hourly collection
    stamps the CURRENT usage-cache percent onto its own row — a genuine
    hourly time series with no separate history file). With `resets_at`
    only samples of THAT weekly window count (`in_weekly_window`, #1154 — a
    pace across a reset is meaningless, live it read -0.38 %/day). None when
    fewer than 2 such samples exist yet, their timestamps don't parse, or
    they span less than MIN_PACE_SPAN_H (the cache percent is an integer, so
    one 1 % tick over 1 h would read 24 %/day)."""
    samples = [(r.get("ts"), r.get("weekly_pct")) for r in rows
              if r.get("weekly_pct") is not None and _parse_ts(r.get("ts")) is not None
              and (resets_at is None or in_weekly_window(r, resets_at))]
    if len(samples) < 2:
        return None
    samples.sort(key=lambda s: _parse_ts(s[0]))
    t0, p0 = samples[0]
    t1, p1 = samples[-1]
    d0, d1 = _parse_ts(t0), _parse_ts(t1)
    hours = (d1 - d0).total_seconds() / 3600.0
    if hours < MIN_PACE_SPAN_H:
        return None
    return (p1 - p0) / hours * 24.0


def fleet_sustainability(rows, cache, now=None):
    """Combine `weekly_budget()` + `observed_pct_per_day()` into one verdict:
    'sedi' (observed pace <= budget), 'prekracuje rozpocet' (observed pace >
    budget), or a Slovak explanation of why no verdict is possible yet
    (no cache / not enough hourly samples)."""
    budget = weekly_budget(cache, now=now)
    if not budget:
        return {"budget": None, "observed_pct_per_day": None,
                "verdict": "chyba usage cache (este nie je zapisana)"}
    observed = observed_pct_per_day(rows, budget.get("resets_at"))
    if observed is None:
        return {"budget": budget, "observed_pct_per_day": None,
                "verdict": "zatial nedostatok hodinovych vzoriek na odhad tempa"}
    bpd = budget.get("budget_pct_per_day")
    if bpd is None:
        verdict = "neznamy rozpocet (chyba cas resetu)"
    elif observed <= bpd:
        verdict = "sedi"
    else:
        verdict = "prekracuje rozpocet"
    return {"budget": budget, "observed_pct_per_day": round(observed, 2), "verdict": verdict}


def fleet_budget_alert(rows, cache, now=None):
    """None, or `{'message', 'top_host', 'top_model'}` when the observed
    %/day pace exceeds the sustainable budget — the trigger for job 16's ONE
    hourly deduped Discord ping (#55 point C: "tempo, ktore by vycerpalo
    weekly pred resetom"). `top_host`/`top_model` are the latest row's
    biggest $ contributors, named in the ping so the user knows where to
    look."""
    s = fleet_sustainability(rows, cache, now=now)
    budget = s.get("budget")
    observed = s.get("observed_pct_per_day")
    if not budget or observed is None or budget.get("budget_pct_per_day") is None:
        return None
    if observed <= budget["budget_pct_per_day"]:
        return None
    latest = rows[-1] if rows else {}
    per_host = latest.get("per_host") or {}
    top_host, top_host_usd = None, -1.0
    top_model, top_model_usd = None, -1.0
    for h, v in per_host.items():
        if "error" in v:
            continue
        if v.get("usd", 0.0) > top_host_usd:
            top_host_usd, top_host = v.get("usd", 0.0), h
        for model, usd in (v.get("by_model") or {}).items():
            if usd > top_model_usd:
                top_model_usd, top_model = usd, model
    msg = ("⚠️ **Sada tokenov — tempo %.2f%%/den prekracuje rozpocet %.2f%%/den** "
          "(tyzdenny limit %.0f%%, reset za %.1f dna). Najviac minul: %s%s."
          % (observed, budget["budget_pct_per_day"], budget["weekly_pct"],
             budget.get("remaining_days") or 0.0, top_host or "?",
             (" (%s)" % top_model) if top_model else ""))
    return {"message": msg, "top_host": top_host, "top_model": top_model}


# --------------------------------------------------------------------------- #
# #81 (2026-07-26) -- HOURLY BURN ALERT. Job 16 above only ever WRITES the
# hourly fleet row; nothing ever LOOKS at it against a reference and pings
# on its own. The user's own words: "jedina vec, ktora to ma dnes robit, je
# to, ze si na to spomeniem... a prave pri incidente spotreba vyskoci
# najviac" (the only thing that does this today is remembering to check --
# and exactly during an incident, when spend spikes most, there's no time
# to remember). Pure comparison + Slovak message-render over already-
# collected `fleet.jsonl` rows -- `watchdog.burn_alert_job` (job 19) is the
# thin wiring/dedup/send wrapper around this, mirroring how job 16 already
# wraps `fleet_budget_alert` above. Three independent thresholds (env-
# overridable, sane defaults): an absolute $ ceiling for one hour, a
# multiple of the MEDIAN of the last N hours, and crossing a whole step of
# the weekly usage window (job 16 already stamps `weekly_pct` onto every
# row, #55) -- any one firing sends ONE combined message.
# --------------------------------------------------------------------------- #

# #149 re-baseline (measured 2026-07-31, dev1, `~/.claude/projects`, 48h
# window ending ~2026-07-31T16:xx UTC, throwaway script under
# /tmp/claude-149/): OLD (pre-#149) discovery+per-line `scan()` totaled
# $1666.09 across that window (main-tree only, no request dedup — itself
# inflated ~2.13x by the #150-class per-line duplicate counting the OLD code
# never corrected); NEW (post-#149) discovery+per-request `scan()` totaled
# $2311.90 (both trees, deduped) -- a 1.39x TOTAL ratio. The single busiest
# hour moved from $88.67 (old) to $103.62 (new, a DIFFERENT hour) -- a 1.17x
# PEAK ratio, smaller than the total ratio because request-dedup shrinks the
# main-tree contribution even as subagent spend gets added. The 1.39x TOTAL
# ratio is the more stable of the two (44 hourly samples vs one) -- it is
# what the F5 recalibration below scales by.
#
# F5 ABS recalibration (measured 2026-07-31, dev1, read-only against
# `~/.claude/burn-history/fleet.jsonl`): the FIRST cut above (20.0 * 1.39,
# rounded UP to 30.0) was calibrated against dev1's OWN hourly buckets --
# but job 19 (`watchdog.burn_alert_job`) feeds `hourly_burn_alert()` job
# 16's FLEET-WIDE MERGED `total_usd` (every managed host summed by
# `merge_fleet_row()`), a materially bigger population. Against that
# population $30 fired on 264 of 317 real old-scope (pre-#149) hourly rows
# (83%, sample: 2026-07-25..2026-07-31) -- an alert that fires on 83% of
# hours is noise, not an alarm. Recalibrated from the population that
# actually hits the threshold: those 317 old-scope `fleet.jsonl` rows have
# a p95 total_usd of $151.27; scaled by the SAME measured 1.39x old->new
# ratio above (151.27 * 1.39 ~= 210.27) and rounded to a clean $210 -- a
# threshold a p95-by-construction population crosses on roughly 1 hour in
# 20 (<5%), not 5 in 6.
BURN_ALERT_ABS_USD = 210.0         # one hour above this many USD alone triggers
BURN_ALERT_REL_MULT = 3.0          # one hour more than this many x the median
                                    # of the last BURN_ALERT_REL_WINDOW hours
BURN_ALERT_REL_WINDOW = 6
BURN_ALERT_WEEKLY_STEP_PCT = 5.0   # crossing each whole this-many-percent step
                                    # of the weekly window triggers


def _median(vals):
    vals = sorted(vals)
    n = len(vals)
    if not n:
        return None
    mid = n // 2
    return vals[mid] if n % 2 else (vals[mid - 1] + vals[mid]) / 2.0


def _weekly_step_crossed(prev_pct, cur_pct, step):
    """True iff the weekly usage % genuinely INCREASED since the previous
    hourly row and moved into a NEW whole `step`-sized bucket -- e.g.
    77 -> 80 with step=5: floor(77/5)=15, floor(80/5)=16, crossed. A drop
    (a weekly-window RESET, or a missing sample on either side) is never
    treated as a crossing -- only a genuine forward step counts."""
    if prev_pct is None or cur_pct is None or cur_pct <= prev_pct:
        return False
    return int(cur_pct // step) > int(prev_pct // step)


def hourly_burn_alert(rows, abs_usd=None, rel_mult=None, rel_window=None,
                      weekly_step_pct=None):
    """None, or `{"hour_bucket", "reasons", "message"}` for the LATEST
    hourly row in `rows` (job 16's merged `fleet.jsonl`, oldest-first,
    newest-last) -- the trigger for job 19's ONE hourly deduped Discord
    ping. `rows` empty -> None (nothing to evaluate yet). A quiet hour
    (no threshold crossed) also returns None -- the caller sends nothing.

    The three thresholds are independent; ANY one firing produces ONE
    combined message (never a ping per threshold) via `render_burn_alert`.
    `reasons` lists which threshold(s) actually fired, in plain terms, for
    the job's own log line -- never shown to the user (the message itself
    is user-facing; `reasons` is operator-facing).

    #149: the REL-median and weekly-step comparisons only consider PRIOR
    rows whose `scope` matches the LATEST row's own `scope` (F3: an earlier
    version filtered priors to a hardcoded `scope == "agents"` without ever
    checking the latest row's own scope, so tagged priors + an untagged
    latest still compared across the boundary -- fixture: tagged $1 priors
    + an untagged $50 latest read as a false 50x median spike). Comparing
    across the boundary would compare against a baseline that either
    excludes or includes subagent spend differently, roughly doubling every
    figure and firing on the discontinuity itself rather than on a real
    spike. A latest row with NO `scope` key (pre-#149) matches only other
    untagged priors, so old-vs-old history stays comparable mid-rollout
    too. ABS is unaffected -- it only ever reads the CURRENT (latest) row.
    The "previous N hours" $ figures in the rendered MESSAGE stay unscoped
    -- that is informational trend context for the reader, not a threshold
    decision.

    REL also has an explicit WARM-UP (F4): fewer than `max(3, rel_window //
    2)` same-scope prior samples means it may not fire at all, however far
    above the median the latest hour sits -- with only 1-2 priors, a single
    stale/uncharacteristic hour becomes the whole median (measured live: a
    lone $2 prior let a $7 hour read as "3x the median"). The weekly-step
    check has no equivalent warm-up threshold; its own `prev_pct is None`
    guard is already a genuine warm-up, since a step-crossing check has
    nothing to compare against without at least one prior sample."""
    if not rows:
        return None
    abs_usd = BURN_ALERT_ABS_USD if abs_usd is None else abs_usd
    rel_mult = BURN_ALERT_REL_MULT if rel_mult is None else rel_mult
    rel_window = BURN_ALERT_REL_WINDOW if rel_window is None else rel_window
    weekly_step_pct = (BURN_ALERT_WEEKLY_STEP_PCT if weekly_step_pct is None
                      else weekly_step_pct)
    latest = rows[-1]
    hb = hour_bucket_of_ts(latest.get("ts"))
    total_usd = latest.get("total_usd", 0.0) or 0.0
    prev_rows = rows[max(0, len(rows) - 1 - rel_window):-1]
    want_scope = latest.get("scope")
    scoped_prev = [r for r in rows[:-1] if r.get("scope") == want_scope]
    scoped_prev_window = scoped_prev[-rel_window:] if rel_window else scoped_prev
    prev_totals = [r.get("total_usd", 0.0) or 0.0 for r in scoped_prev_window]
    median_prev = _median(prev_totals)
    min_rel_samples = max(3, rel_window // 2) if rel_window else 3
    reasons = []
    if total_usd > abs_usd:
        reasons.append("nad absolutnym prahom $%.2f" % abs_usd)
    if (median_prev is not None and median_prev > 0
            and len(prev_totals) >= min_rel_samples
            and total_usd > rel_mult * median_prev):
        reasons.append("%.1fx median poslednych %d hodin ($%.2f)"
                       % (rel_mult, len(prev_totals), median_prev))
    prev_pct = scoped_prev[-1].get("weekly_pct") if scoped_prev else None
    cur_pct = latest.get("weekly_pct")
    if _weekly_step_crossed(prev_pct, cur_pct, weekly_step_pct):
        reasons.append("tyzdenny krok %.0f%% -> %.0f%%" % (prev_pct, cur_pct))
    if not reasons:
        return None
    return {"hour_bucket": hb, "reasons": reasons,
           "message": render_burn_alert(latest, prev_rows, prev_pct, cur_pct)}


def _fmt_int(n):
    return format(int(round(n)), ",")


def render_burn_alert(latest, prev_rows, prev_pct=None, cur_pct=None):
    """Slovak, phone-readable burn-alert message -- the ticket's own
    example format: `Spotreba 14:00 -- $64.88 (337 sprav), tyzdenne 77 ->
    80 %` + the top 2 hosts by $ for that hour + the $ totals of the up to
    3 hours immediately before it (most recent first). `prev_pct`/
    `cur_pct` are omitted from the header entirely when either is None
    (no weekly-window crossing to report for this hour)."""
    ts = latest.get("ts") or "?"
    hour_label = ts[11:16] if len(ts) >= 16 else ts   # "...T14:00+02:00" -> "14:00"
    total_usd = latest.get("total_usd", 0.0) or 0.0
    total_msgs = latest.get("total_msgs", 0)
    weekly_part = (", tyzdenne %.0f -> %.0f %%" % (prev_pct, cur_pct)
                  if (prev_pct is not None and cur_pct is not None) else "")
    lines = ["Spotreba %s -- $%.2f (%d sprav)%s"
            % (hour_label, total_usd, total_msgs, weekly_part)]
    per_host = latest.get("per_host") or {}
    top = sorted((kv for kv in per_host.items() if "error" not in kv[1]),
                key=lambda kv: -kv[1].get("usd", 0.0))[:2]
    if top:
        lines.append("najviac: " + " · ".join(
            "%s $%.2f (%d sprav, ctx %s)"
            % (h, v.get("usd", 0.0), v.get("msgs", 0), _fmt_int(v.get("avg_ctx", 0)))
            for h, v in top))
    prev3 = list(reversed(prev_rows[-3:]))
    if prev3:
        n = len(prev3)
        unit = "hodinu" if n == 1 else ("hodiny" if n < 5 else "hodin")
        lines.append("predchadzajuce %d %s: " % (n, unit) + " · ".join(
            "$%.2f" % (r.get("total_usd", 0.0) or 0.0) for r in prev3))
    return "\n".join(lines)


def _split_transcripts(root):
    """Yield `(path, project, kind)` for every transcript under `root`.

    `kind` is "main" for a transcript sitting directly in the project dir, and
    "sub" for one under a `subagents/` component at any depth. Anything else
    below a project dir is SKIPPED and counted, rather than silently folded into
    either bucket — if Claude Code grows a new transcript location, that shows
    up as a non-zero `skipped_other` instead of a quietly wrong split.
    """
    try:
        entries = sorted(os.listdir(root))
    except OSError:
        return
    for proj in entries:
        pdir = os.path.join(root, proj)
        if not os.path.isdir(pdir):
            continue
        for dirpath, _dirnames, filenames in os.walk(pdir):
            rel = os.path.relpath(dirpath, pdir)
            comps = [] if rel == "." else rel.split(os.sep)
            if not comps:
                kind = "main"
            elif "subagents" in comps:
                kind = "sub"
            else:
                kind = "other"
            # #1117: also yield gzipped transcripts (`.jsonl.gz`, written by the
            # disk-guard pressure drain). A `.jsonl` + `.jsonl.gz` pair for the
            # same transcript (the compress-verify-swap window can leave both on
            # disk briefly) is counted ONCE, preferring the plain file.
            names = set(filenames)
            for fn in sorted(filenames):
                if fn.endswith(".jsonl"):
                    yield os.path.join(dirpath, fn), proj, kind
                elif fn.endswith(".jsonl.gz") and fn[:-len(".gz")] not in names:
                    yield os.path.join(dirpath, fn), proj, kind


def _fold_usage_line(e, order, reqs):
    """Fold one parsed transcript event's usage into a per-request accumulator.

    Requests are keyed by `requestId` (falling back to `message.id`), and each
    key keeps the LAST usage snapshot seen for it — Claude Code writes one API
    response as several transcript lines (one per content block: `thinking`,
    then each `tool_use`), each carrying a COPY of the same request-level
    `usage`; the trailing block also carries the response's real
    `output_tokens`, so keeping the last (max for `out`, since an earlier
    block can already carry the final count too) is correct for every field
    (#150 — a request counted per-line inflated turns/tokens ~2.13x on real
    data).

    A `<synthetic>` placeholder (interrupt / error) carries a usage block of
    four zeros and a UUID where a requestId would be — dropped on the ZERO
    USAGE, never on the model string, so a placeholder written without that
    marker is dropped too (measured live: counting it as a request produced a
    context of 0 for the dispatch it belonged to).

    `order`/`reqs` are mutated in place, scoped to one file's whole scan.
    Returns the folded requestId, or None if this event carried no usable
    usage — a caller checks that to know whether to also capture side data
    (cwd, model) for the folded request.
    """
    msg = e.get("message") or {}
    u = msg.get("usage") or {}
    if not u:
        return None
    if not any(int(u.get(k) or 0) for k in
               ("input_tokens", "cache_creation_input_tokens",
                "cache_read_input_tokens", "output_tokens")):
        return None
    rid = e.get("requestId") or msg.get("id")
    if rid is None:
        rid = "line:%d" % len(order)
    if rid not in reqs:
        order.append(rid)
        reqs[rid] = {}
    r = reqs[rid]
    t = _parse_ts(e.get("timestamp") or "")
    if t is not None and t.tzinfo is None:
        t = t.replace(tzinfo=datetime.timezone.utc)
    r["ts"] = t or r.get("ts")
    r["in"] = int(u.get("input_tokens") or 0)
    r["cache_w"] = int(u.get("cache_creation_input_tokens") or 0)
    r["cache_r"] = int(u.get("cache_read_input_tokens") or 0)
    r["out"] = max(int(r.get("out", 0)), int(u.get("output_tokens") or 0))
    return rid
