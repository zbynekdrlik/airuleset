#!/usr/bin/env python3
"""Audit bounce trends per stream.

Usage:
    python3 scripts/audit_bounce_rule_updates.py --rounds --repo owner/name
    python3 scripts/audit_bounce_rule_updates.py --rounds --repo owner/name --json
    python3 scripts/audit_bounce_rule_updates.py --rounds --repo owner/name --window 14

Reports per-stream bounce count trends and flags:
- treadmill!  — >= 2 bounce-adds on the SAME ticket within 24 h

The 24 h rule (#957): every repeated bounce class (same finding type
bounced >= 2x across a stream's tickets) MUST get a mechanical prevention
(hook / gate / script / Prevencia rule) within 24 h of recurrence.  A
stream with a rising bounce count violates this.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

# Repo root for imports.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import airuleset  # noqa: E402
import cli_quals  # noqa: E402
from gates import audit as gates_audit  # noqa: E402  (#1020: CLI-token bypass reader)


# ---------------------------------------------------------------------------
# Data helpers
# ---------------------------------------------------------------------------

def canonical_stream(raw_name):
    """Canonicalize a stream name via rename aliases (#537).

    Returns the rename TARGET when ``raw_name`` is a known old name, or
    ``raw_name`` itself otherwise.  This groups old and new names under the
    NEW canonical form — e.g. both ``montalu`` and ``montalu1`` map to
    ``montalu1`` (if that alias exists in STREAM_RENAME_ALIASES)."""
    aliases = airuleset.STREAM_RENAME_ALIASES
    # Old name -> canonical new name.
    if raw_name in aliases:
        return aliases[raw_name]
    # Already the new name (or no alias).
    return raw_name


# ---------------------------------------------------------------------------
# Fetching
# ---------------------------------------------------------------------------

def fetch_bounce_issues(repo, runner=None):
    """Fetch open+recently-updated issues with prio:bounce or
    ready-for-review labels.

    Returns a list of dicts with keys:
        number, title, labels (list of label-name strings),
        streams (list of canonical stream names).
    """
    run = runner or airuleset._gh_out

    issues = []
    seen = set()
    for label in ("prio:bounce", "ready-for-review"):
        raw = run("issue", "list", "-R", repo, "--state", "all",
                  "--label", label, "-L", "200",
                  "--json", "number,title,labels", timeout=20)
        if not raw:
            continue
        try:
            rows = json.loads(raw)
        except (ValueError, TypeError):
            continue
        for row in rows:
            num = row.get("number")
            if num in seen:
                continue
            seen.add(num)
            raw_labels = row.get("labels", [])
            label_names = []
            for lb in raw_labels:
                if isinstance(lb, dict):
                    label_names.append(lb.get("name", ""))
                else:
                    label_names.append(str(lb))
            streams = [canonical_stream(n[len("stream:"):])
                       for n in label_names if n.startswith("stream:")]
            issues.append({
                "number": num,
                "title": row.get("title", ""),
                "labels": label_names,
                "streams": streams or ["unknown"],
            })
    return issues


def fetch_open_issues(repo, runner=None):
    """Open issues in `repo` as [{number, title}] (up to 500), or []."""
    run = runner or airuleset._gh_out
    raw = run("issue", "list", "-R", repo, "--state", "open", "-L", "500",
              "--json", "number,title", timeout=30)
    if not raw:
        return []
    try:
        rows = json.loads(raw)
    except (ValueError, TypeError):
        return []
    return [{"number": r.get("number"), "title": r.get("title", "")}
            for r in rows if isinstance(r, dict) and r.get("number")]


def fetch_issue_comments(repo, number, runner=None):
    """[{body, created_at}] for `repo#number` in creation order (paginated),
    or []. Uses `gh api …/comments --paginate -q '.[]'` (the full thread, so a
    recent design comment is never truncated)."""
    run = runner or airuleset._gh_out
    raw = run("api", "repos/%s/issues/%s/comments" % (repo, number),
              "--paginate", "-q", ".[]", timeout=30)
    out = []
    for line in (raw or "").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except (ValueError, TypeError):
            continue
        if isinstance(obj, dict) and isinstance(obj.get("body"), str):
            out.append({"body": obj["body"],
                        "created_at": obj.get("created_at", "")})
    return out


def audit_design_by(repo, since=None, issues_runner=None, comments_runner=None):
    """List OPEN issues whose NEWEST `Design-by:` comment is NOT
    `Design-by: main <accepted main id>` (#1061; Opus 5.6 now, the prior
    mains Opus 5.5 and Fable still accepted, #1248). `since` (YYYY-MM-DD) restricts to
    design comments created on/after that date, so pre-fix tickets never count.
    An issue with NO `Design-by:` comment (or none since `since`) is not a
    violation (no design-authorship signal). Reuses the single-source
    gates.designdispatch regex + accepted-main-id set. Returns a list of dicts."""
    from gates import designdispatch as dd
    accepted = dd._accepted_main_ids()
    violations = []
    for iss in fetch_open_issues(repo, runner=issues_runner):
        comments = fetch_issue_comments(repo, iss["number"],
                                        runner=comments_runner)
        newest = None
        for c in comments:
            m = dd._DESIGN_BY_RE.search(c.get("body") or "")
            if m:
                newest = (m.group("role").lower(),
                          (m.group("model") or "").strip(),
                          c.get("created_at", ""))
        if newest is None:
            continue
        role, model, ts = newest
        if since and ts and ts < since:
            continue  # design comment predates the fix date
        if role == "main" and dd._norm_model(model) in accepted:
            continue  # compliant
        violations.append({
            "number": iss["number"], "title": iss["title"],
            "design_by": "%s %s" % (role, model or "?"), "created_at": ts})
    return violations


def print_design_by_text(violations, since):
    scope = " since %s" % since if since else ""
    if not violations:
        print("design-by audit: 0 violations%s -- every open ticket's newest "
              "design comment is Design-by: main <Fable id>." % scope)
        return
    print("design-by audit: %d violation(s)%s -- the design must be authored "
          "by the Fable MAIN (#871/#1061):" % (len(violations), scope))
    for v in violations:
        print("  #%s  Design-by: %s  (%s)  %s" % (
            v["number"], v["design_by"], v.get("created_at", "?"), v["title"]))


def fetch_bounce_events_for_issue(number, repo, runner=None):
    """Fetch prio:bounce label-add event timestamps for one issue.

    Returns a list of datetime (UTC).  None entries represent events
    with unparseable timestamps (counted but excluded from window math).
    """
    run = runner or airuleset._gh_out

    events_path = "repos/%s/issues/%s/events" % (repo, number)
    events_raw = run("api", events_path, "--paginate", timeout=30)
    return cli_quals._bounce_label_events(events_raw)


# ---------------------------------------------------------------------------
# Trend computation
# ---------------------------------------------------------------------------

def compute_trends(issues_with_events, window_days=7):
    """Compute per-stream bounce count trends.

    ``issues_with_events`` is a list of dicts, each carrying:
        streams (list[str]), bounce_timestamps (list[datetime|None]).

    Returns a dict:
        {stream: {recent_bounces, prior_bounces,
                  trend, treadmill_issues}}
    """
    now = datetime.now(timezone.utc)
    recent_start = now - timedelta(days=window_days)
    prior_start = now - timedelta(days=2 * window_days)

    per_stream = {}

    for item in issues_with_events:
        for stream in item.get("streams", ["unknown"]):
            if stream not in per_stream:
                per_stream[stream] = {
                    "recent_bounces": 0,
                    "prior_bounces": 0,
                    "treadmill_issues": [],
                }
            entry = per_stream[stream]

            # Count bounces per window (skip None timestamps).
            ts_list = [ts for ts in item.get("bounce_timestamps", [])
                       if ts is not None]
            for ts in ts_list:
                if ts >= recent_start:
                    entry["recent_bounces"] += 1
                elif ts >= prior_start:
                    entry["prior_bounces"] += 1

            # Treadmill detection: >= 2 bounce-adds on SAME ticket within 24h.
            sorted_ts = sorted(ts_list)
            for i in range(1, len(sorted_ts)):
                if (sorted_ts[i] - sorted_ts[i - 1]) <= timedelta(hours=24):
                    num = item.get("number", 0)
                    if num not in entry["treadmill_issues"]:
                        entry["treadmill_issues"].append(num)
                    break

    # Compute trends.
    for stream, data in per_stream.items():
        rb, pb = data["recent_bounces"], data["prior_bounces"]

        if rb == 0 and pb == 0:
            data["trend"] = "none"
        elif rb > pb:
            data["trend"] = "rising"
        elif rb < pb:
            data["trend"] = "falling"
        else:
            data["trend"] = "flat"

    return per_stream


# ---------------------------------------------------------------------------
# First-pass rate (#963)
# ---------------------------------------------------------------------------

def first_pass_rate(trends, issues_with_events):
    """Compute per-stream first-pass rate.

    first-pass rate = share of tickets with ZERO prio:bounce events
    (never bounced = round 1 = first-pass success).

    Returns {stream: float} where 1.0 = 100% first-pass.
    """
    if not trends:
        return {}

    # Count per-stream: tickets total and tickets with 0 bounce events.
    per_stream_total = {}
    per_stream_zero = {}

    for item in issues_with_events:
        n_bounces = len(item.get("bounce_timestamps", []))
        for stream in item.get("streams", ["unknown"]):
            if stream not in trends:
                continue
            per_stream_total[stream] = per_stream_total.get(stream, 0) + 1
            if n_bounces == 0:
                per_stream_zero[stream] = (
                    per_stream_zero.get(stream, 0) + 1)

    result = {}
    for stream in trends:
        total = per_stream_total.get(stream, 0)
        if total == 0:
            result[stream] = 0.0
        else:
            result[stream] = per_stream_zero.get(stream, 0) / total
    return result


# ---------------------------------------------------------------------------
# Bypass-token metric (#1003)
# ---------------------------------------------------------------------------
# A bypass token (`# airuleset:<kebab>-ok <reason>`) used by a lane is a
# FINDING against the RULE, not an approval (owner ruling, odoo-erp gk
# 12.9.2026): the hook forced a token on a LEGITIMATE change, so the daily
# count of these tokens in MERGED commit messages must trend to 0 as each
# false-positive class is fixed at its cause. This view surfaces that count,
# per day per repo, alongside the existing #957/#963 flow metric. NO new
# script -- it lives in this one.

BYPASS_TOKEN_RE = re.compile(r"airuleset:[a-z-]*-ok")


def fetch_bypass_commits(repo, window_days=7, runner=None):
    """Fetch merged commits (default branch) in the last `window_days` via the
    GitHub commits API. Returns the parsed list (the API shape), or [] on any
    failure. `runner` is injectable for tests (defaults to airuleset._gh_out)."""
    run = runner or airuleset._gh_out
    since = (datetime.now(timezone.utc) - timedelta(days=window_days)).strftime(
        "%Y-%m-%dT%H:%M:%SZ")
    raw = run("api", "repos/%s/commits?since=%s&per_page=100" % (repo, since),
              "--paginate", timeout=60)
    if not raw:
        return []
    try:
        data = json.loads(raw)
    except (ValueError, TypeError):
        return []
    return data if isinstance(data, list) else []


def count_bypass_tokens(commits):
    """Pure: count airuleset bypass tokens (airuleset:<kebab>-ok) in merged
    commit messages. `commits` is the GitHub commits-API list shape. Returns
    ``{"per_day": {YYYY-MM-DD: n}, "per_kind": {token: n}, "total": n}`` --
    days/kinds with zero hits are simply absent.

    Accepted caveats (observability only, never a gate):
    - (review-1 F4) a commit that merely DOCUMENTS the token syntax (a
      doctrine/hook-comment edit mentioning `airuleset:secret-ok`) is counted
      too — over-counting is the CONSERVATIVE direction (surfaces more for
      review, never HIDES a real bypass).
    - (review-2 F4) this view sees only tokens IN COMMIT MESSAGES, so it covers
      commit-message bypasses (`test-skip-ok` on an --allow-empty merge commit,
      `no-design`/`no-test` in a message) but is BLIND to command-line-only
      bypasses that never enter git history — `airuleset:secret-ok` (a trailing
      `git add`/commit shell comment) and `airuleset:scope-gate-ok` (a
      `gh issue create` comment). Those classes need their own audit-log view;
      this one does not claim to count them."""
    per_day, per_kind, total = {}, {}, 0
    for c in commits or []:
        if not isinstance(c, dict):
            continue
        cm = c.get("commit") or {}
        msg = cm.get("message", "") or ""
        date = ((cm.get("committer") or {}).get("date")
                or (cm.get("author") or {}).get("date") or "")
        day = date[:10] if date else "unknown"
        toks = BYPASS_TOKEN_RE.findall(msg)
        if not toks:
            continue
        per_day[day] = per_day.get(day, 0) + len(toks)
        for t in toks:
            per_kind[t] = per_kind.get(t, 0) + 1
        total += len(toks)
    return {"per_day": per_day, "per_kind": per_kind, "total": total}


def print_bypasses_text(commit_counts, cli_counts):
    """TSV with a `source` column (commit|cli): one row per (day, source), a
    per-source total, then a per-token breakdown. #1020 Part 2 item 3 -- the
    commit source is `count_bypass_tokens` (merged commit messages, per repo),
    the cli source is `gates.audit.count_cli_bypasses` (the per-hook CLI-token
    audit logs, per box), unified in ONE table so the daily count of BOTH can be
    trended toward 0."""
    print("day\tsource\tbypass_tokens")
    for source, counts in (("commit", commit_counts), ("cli", cli_counts)):
        for day in sorted(counts["per_day"]):
            print("%s\t%s\t%d" % (day, source, counts["per_day"][day]))
    for source, counts in (("commit", commit_counts), ("cli", cli_counts)):
        print("total\t%s\t%d" % (source, counts["total"]))
    for source, counts in (("commit", commit_counts), ("cli", cli_counts)):
        if counts["per_kind"]:
            print("# %s by token (trend each to 0 by fixing its false-positive class):"
                  % source)
            for kind in sorted(counts["per_kind"]):
                print("#   %s\t%s\t%d" % (source, kind, counts["per_kind"][kind]))


def print_selfservice_blocks_text(counts):
    """TSV of self-service-gate BLOCK recurrences (#1049): per stream (a rising
    count is a stream repeatedly escalating a self-serviceable PROD read),
    per reason-code, and a total. Trend each stream toward 0 -- the #957 24h
    recurrence discipline for this gate."""
    print("stream\tselfservice_blocks")
    for stream in sorted(counts["per_stream"]):
        print("%s\t%d" % (stream, counts["per_stream"][stream]))
    print("total\t%d" % counts["total"])
    if counts["per_reason"]:
        print("# by reason-code:")
        for reason in sorted(counts["per_reason"]):
            print("#   %s\t%d" % (reason, counts["per_reason"][reason]))


def print_label_flips_text(counts):
    """TSV of blind label flips per stream (#1056 L2): a returned bounce
    re-flagged with no real response — from the L1 gate's BLOCK lines + the
    gk-side revert automat's notes. Target 0 per stream; a rising count is a
    stream still re-flagging returned bounces."""
    print("stream\tlabel_flips")
    for stream in sorted(counts["per_stream"]):
        print("%s\t%d" % (stream, counts["per_stream"][stream]))
    print("total\t%d" % counts["total"])
    if counts["per_source"]:
        print("# by source:")
        for source in sorted(counts["per_source"]):
            print("#   %s\t%d" % (source, counts["per_source"][source]))


# ---------------------------------------------------------------------------
# Output
# ---------------------------------------------------------------------------

def format_weekly_report(trends, issues_with_events):
    """Format a compact markdown table for pasting on a tracking issue.

    Columns: stream | recent | prior | trend | first-pass | treadmill
    """
    rates = first_pass_rate(trends, issues_with_events)
    lines = []
    lines.append("| stream | recent | prior | trend | first-pass | "
                 "treadmill |")
    lines.append("|--------|--------|-------|-------|------------|"
                 "-----------|")

    for stream in sorted(trends):
        d = trends[stream]
        rate_pct = "%.0f%%" % (rates.get(stream, 0.0) * 100)
        treadmill = ""
        if d["treadmill_issues"]:
            treadmill = ",".join(str(n) for n in d["treadmill_issues"])
        lines.append("| %s | %d | %d | %s | %s | %s |" % (
            stream, d["recent_bounces"], d["prior_bounces"],
            d["trend"], rate_pct, treadmill))

    return "\n".join(lines)


def print_text(trends):
    """Print TSV: stream  recent  prior  trend  [flags]."""
    print("stream\trecent\tprior\ttrend\tflags")
    for stream in sorted(trends):
        d = trends[stream]
        flags = []
        if d["treadmill_issues"]:
            flags.append("treadmill!(%s)" % ",".join(
                str(n) for n in d["treadmill_issues"]))
        print("%s\t%d\t%d\t%s\t%s" % (
            stream, d["recent_bounces"], d["prior_bounces"],
            d["trend"], " ".join(flags)))


def print_json(trends):
    """Print JSON output."""
    json.dump(trends, sys.stdout, indent=2, default=str)
    print()


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main(argv=None):
    p = argparse.ArgumentParser(
        description="Audit bounce trends per stream.")
    p.add_argument("--rounds", action="store_true",
                   help="Print per-stream bounce trend")
    p.add_argument("--bypasses", action="store_true",
                   help="Count airuleset bypass tokens (airuleset:...-ok) in "
                        "merged commit messages, per day (must trend to 0)")
    p.add_argument("--selfservice-blocks", dest="selfservice_blocks",
                   action="store_true",
                   help="Count self-service-gate BLOCKs (#1049) per stream + "
                        "reason from ~/.claude/selfservice-gate.log (a rising "
                        "per-stream count = a stream repeatedly escalating a "
                        "self-serviceable PROD read; trend to 0)")
    p.add_argument("--design-by", dest="design_by", action="store_true",
                   help="List OPEN issues whose newest Design-by comment is NOT "
                        "'Design-by: main <Fable id>' (#1061; target 0). "
                        "Restrict to comments since --since <YYYY-MM-DD>.")
    p.add_argument("--label-flips", dest="label_flips", action="store_true",
                   help="Count blind label flips per stream + day (#1056 L2): "
                        "the L1 blind-label-flip gate log (BLOCK lines) UNION "
                        "the gk-side revert automat's notes. Box-local logs, no "
                        "--repo needed. Target 0.")
    p.add_argument("--since", default=None,
                   help="YYYY-MM-DD cutoff for --design-by (only design comments "
                        "on/after this date count)")
    # #1049-review-2 MINOR-4: --repo is required only for the GitHub-querying
    # views (--rounds / --bypasses); --selfservice-blocks reads a box-local log
    # and needs no repo. Validated per-command below rather than at parse time.
    p.add_argument("--repo", required=False, default=None,
                   help="GitHub repo (owner/name) — required for "
                        "--rounds / --bypasses")
    p.add_argument("--window", type=int, default=7,
                   help="Window size in days (default: 7)")
    output_fmt = p.add_mutually_exclusive_group()
    output_fmt.add_argument("--json", dest="json_out", action="store_true",
                            help="Output as JSON")
    output_fmt.add_argument("--weekly-report", dest="weekly_report",
                            action="store_true",
                            help="Print a compact markdown table with "
                                 "first-pass rate")
    args = p.parse_args(argv)

    if (args.rounds or args.bypasses or args.design_by) and not args.repo:
        p.error("--repo is required for --rounds / --bypasses / --design-by")

    if args.design_by:
        violations = audit_design_by(args.repo, since=args.since)
        if args.json_out:
            json.dump(violations, sys.stdout, indent=2)
            print()
        else:
            print_design_by_text(violations, args.since)
        return

    if args.bypasses:
        commits = fetch_bypass_commits(args.repo, window_days=args.window)
        commit_counts = count_bypass_tokens(commits)
        # #1020 Part 2 item 3 -- ALSO the per-hook CLI-token audit logs (the
        # bypasses commit messages never carry): the box-local audits/*.log
        # bypass family + the /tmp main-exec log family, per day per box.
        cli_counts = gates_audit.count_cli_bypasses(window_days=args.window)
        if args.json_out:
            json.dump({"commit": commit_counts, "cli": cli_counts},
                      sys.stdout, indent=2)
            print()
        else:
            print_bypasses_text(commit_counts, cli_counts)
        return

    if args.selfservice_blocks:
        # #1049 -- self-service-gate BLOCK recurrences per stream (box-local
        # ~/.claude/selfservice-gate.log, written by gates.selfservice).
        counts = gates_audit.count_selfservice_blocks(window_days=args.window)
        if args.json_out:
            json.dump(counts, sys.stdout, indent=2)
            print()
        else:
            print_selfservice_blocks_text(counts)
        return

    if args.label_flips:
        # #1056 L2 (i) -- blind label flips per stream + day (box-local
        # ~/.claude/labeledit-gate.log BLOCK lines + audits/labeledit-reverts.log).
        counts = gates_audit.count_label_flips(window_days=args.window)
        if args.json_out:
            json.dump(counts, sys.stdout, indent=2)
            print()
        else:
            print_label_flips_text(counts)
        return

    if not args.rounds:
        p.print_help()
        return

    issues = fetch_bounce_issues(args.repo)
    if not issues:
        if args.json_out:
            print("{}")
        else:
            print("No bounce-lane issues found.")
        return

    # Enrich each issue with bounce timestamps.
    for issue in issues:
        issue["bounce_timestamps"] = fetch_bounce_events_for_issue(
            issue["number"], args.repo)

    trends = compute_trends(issues, window_days=args.window)

    if args.weekly_report:
        print(format_weekly_report(trends, issues))
    elif args.json_out:
        print_json(trends)
    else:
        print_text(trends)


if __name__ == "__main__":
    main()
