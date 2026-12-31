"""cli_stream_wait -- `airuleset.py stream-wait`, the ONE idle waiter an armed
`/goal` loop keeps live while nothing is workable (#1128 streams, #1522 all).

On a FULL-authority box the loop ends only with I, U and W at 0 (owner
22.12.2026), so with only U and W left it waits here, on the box's own
`core-quals` set. Every launch first refuses (exit 3) what is not waiting at
all: work in I, a W ticket whose daily push (with a date ahead: its daily look)
is due, and a W ticket whose named
blockers (`owner/repo#N` in its newest `Waiting-on:` line) are all closed.
`--left` prints `I=<n> U=<n> W=<n>`, the loop's proof, and exits. `--track N TEXT`
ties an asked question to the ticket it is kept on, so the two count once.

Root cause it serves: the reduced-authority (fork-no-merge / branch-merge)
`/goal` templates used to carry a (B) SLICE EMPTY stop, so a stream whose own
`I` was 0 while the gatekeeper held its hand-off ACHIEVED and the session sat
idle (david1-4, 2026-09-23) -- a later gk bounce, client reply or new stream
ticket then waited for the owner. The owner ruling: a stream loop has NO
backlog-empty end. When nothing is dispatchable it keeps exactly one background
`stream-wait` live and ends the turn. The design premise (the #733 gk incident:
an armed loop with a live background waiter sat idle at the prompt) is that
Claude Code defers /goal evaluation while a background task runs, so an idle
stream costs one turn per wake, not one per evaluation.

What it does: poll the stream's OWN slice through the SAME search
`slice-quals` runs (`_slice_quals` quals unioned by `_union_open_issues` over
`AUTOPILOT_SKIP_EXCL` -- never a parallel derivation, #367/#391), fingerprint
each open ticket as (number, updatedAt, sorted label names), and exit 0 on the
FIRST fingerprint change (printing what changed) or after `--max` seconds as a
heartbeat. `updatedAt` moves on every comment, label change and reopen, so a gk
verdict, a bounce, a client reply and a new stream ticket all wake it. The last
fingerprint seen is PERSISTED per repo (`STATE_DIR`), so a change that landed
while no waiter ran (the loop was working, or between its slice check and this
launch) wakes the FIRST poll instead of being absorbed into a fresh baseline.
A session's own writes do not wake it (`cli_own_writes`), unless they made work.

Failure posture: a gh error, an unresolvable identity or any exception inside
a poll is NEVER a change -- it is counted and retried next poll; a gh-rate
backoff (#1040/#1067, read from the CACHED status only, no gh call) skips the
poll. #1329: a stream with work waiting is refused (exit 3, the
dispatchable tickets and unhandled bounces printed) -- the waiter never idles
a loop that has work (david3 sat 9 h on it with 28 dispatchable tickets). A waiter killed from outside (a memory-pressure reap, a
compaction) exits silently -- the loop's own liveness checks relaunch it, not
this module. Pure stdlib; the wait loop takes injected
fetch/clock/sleep/backoff/baseline/record seams so tests drive it with fakes.
"""

import json
import os
import re
import sys
import time

DEFAULT_INTERVAL_S = 300
DEFAULT_MAX_S = 3600
REST_MAX_S = 20 * 60            # the watchdog closes a window after five minutes of rest (`watchdog/overgrown.py`)
IN_CI_MAX_S = 900               # a PR is in CI: its end changes no ticket
LOOK_EVERY_S = 24 * 3600        # a W ticket with a date ahead (#1522)
REVIEW_EVERY_S = 20 * 3600      # the owner's question about the whole W list (#1522)
REVIEW_NEWER_S = 4 * 3600       # the same, when a wait was written since the last time
CORE_MAX_S = 6 * 3600           # a push falls due once a day, so four launches a day see it
OWNER = "zbynekdrlik"
_REF_RE = re.compile(r"(?<![\w/.#-])(?:(?:([\w-]+)/)?([A-Za-z][\w.-]*))?#(\d{1,6})\b")
# The fingerprint fields -- `_union_open_issues(fields=...)` fetches exactly
# these through the slice search (the ETag snapshot already carries updatedAt).
FIELDS = ("number", "updatedAt", "labels")
STATE_DIR = os.path.expanduser("~/.claude/stream-wait")


def fingerprint(rows):
    """{number: (updatedAt, sorted label names)} for a `{number: row}` map.
    Only the fingerprint fields count; title and other fields never do."""
    fp = {}
    for n, r in (rows or {}).items():
        names = tuple(sorted((lb or {}).get("name") or ""
                             for lb in (r.get("labels") or [])))
        fp[n] = (r.get("updatedAt"), names)
    return fp


def describe_change(old, new, own=()):
    """Human lines naming what moved between two fingerprints: new tickets,
    tickets that left the slice, and tickets whose labels (`+x`/`-y`) or
    updatedAt (a comment / reopen) changed. The `own` tickets are left out; without
    them it is never empty when the two differ."""
    old, new = ({n: v for n, v in fp.items() if n not in own} for fp in (old, new))
    lines = []
    for n in sorted(set(new) - set(old)):
        lines.append("#%s new in the slice" % n)
    for n in sorted(set(old) - set(new)):
        lines.append("#%s left the slice (closed or relabelled)" % n)
    for n in sorted(set(old) & set(new)):
        if old[n] == new[n]:
            continue
        added = sorted(set(new[n][1]) - set(old[n][1]))
        removed = sorted(set(old[n][1]) - set(new[n][1]))
        delta = ["+" + x for x in added] + ["-" + x for x in removed]
        lines.append("#%s updated%s" % (n, (" (" + " ".join(delta) + ")")
                                        if delta else " (new activity)"))
    return lines


def state_path(root):
    """The per-repo persisted-fingerprint file (keyed like the footer cache)."""
    import statusbar
    return os.path.join(STATE_DIR, "%s.json" % statusbar.cwd_key(root))


def load_baseline(path):
    """The persisted fingerprint, or None when missing / unreadable (a fresh
    first-poll baseline is then the fail-safe)."""
    try:
        with open(path, encoding="utf-8") as fh:
            raw = json.load(fh).get("fp")
        return {int(n): (v[0], tuple(v[1])) for n, v in raw.items()}
    except (OSError, ValueError, TypeError, AttributeError, IndexError):
        return None


def save_baseline(path, fp):
    """Persist `fp` atomically; a failed write only costs the next launch its
    persisted baseline (logged, never raised)."""
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = "%s.%d.tmp" % (path, os.getpid())
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump({"ts": time.time(),
                       "fp": {str(n): [u, list(lb)] for n, (u, lb) in fp.items()}},
                      fh)
        os.replace(tmp, path)
    except OSError as exc:
        sys.stderr.write("stream-wait: baseline not saved (%s)\n" % exc)


def is_core(root):
    """True on a FULL-authority box: its set is `core-quals`, not a slice."""
    import airuleset
    return airuleset.resolve_authority(cwd=root) == "full"


def window_role():
    """The declared role of this window (the gatekeeper's review / infra /
    quality windows each hold their own I, U and W), else None."""
    import cli_concurrency
    return cli_concurrency.resolve_role(os.getcwd())


def _repo_root():
    import airuleset
    return airuleset._repo_root() or None


def _own_quals(root):
    """The search quals of what this box watches (may raise SliceUnresolved)."""
    import airuleset
    if is_core(root):
        return airuleset._obligation_quals()
    return airuleset._slice_quals(airuleset._current_user(), cwd=root)


def fetch_slice(root=None, quals=None):
    """(rows, None) for this box's open, non-skip set, or (None, err) on
    ANY gh failure / unresolvable identity -- never an empty slice on error."""
    import airuleset
    if root is None:
        root = _repo_root()
    if quals is None:
        try:
            quals = _own_quals(root)
        except airuleset.SliceUnresolved as exc:
            return None, str(exc)
    rows, failed = airuleset._union_open_issues(
        quals, airuleset.AUTOPILOT_SKIP_EXCL, cwd=root, fields=FIELDS)
    if failed:
        return None, "a slice query failed (gh error)"
    return rows, None


def make_fetch(root):
    """A poll function that resolves the slice quals ONCE (on the first
    success) -- the own-account quals cost a `gh api user` call each time."""
    import airuleset
    cache = {}

    def fetch():
        if "quals" not in cache:
            try:
                cache["quals"] = _own_quals(root)
            except airuleset.SliceUnresolved as exc:
                return None, str(exc)
        return fetch_slice(root, cache["quals"])
    return fetch


def _default_backoff():
    """The cached gh-rate backoff (seconds) -- the probe never spends a gh
    call itself (the ops_wait_refresh pattern). Fail-open -> 0."""
    try:
        import cli_gh_rate
        return cli_gh_rate.current_gh_backoff(status=cli_gh_rate._load_cache())
    except Exception as exc:  # noqa: BLE001 -- a probe failure never blocks a poll
        sys.stderr.write("stream-wait: gh-rate probe failed (%s)\n"
                         % type(exc).__name__)
        return 0


def _poll(fetch):
    """One fetch; ANY exception is a poll error (never kills the waiter --
    an instantly-dead waiter would wake the loop into a relaunch spin)."""
    try:
        return fetch()
    except Exception as exc:  # noqa: BLE001 -- the no-change fail-safe
        return None, "%s: %s" % (type(exc).__name__, exc)


def _check_bounds(interval, max_s):
    if interval <= 0 or max_s <= 0:
        raise ValueError("stream-wait: --interval and --max must be > 0")


def wait_for_change(fetch, interval, max_s, now_fn=time.monotonic,
                    sleep_fn=time.sleep, backoff_fn=_default_backoff,
                    baseline=None, record_fn=None, own_fn=None):
    """Poll `fetch` every `interval` s until its fingerprint differs from
    `baseline` (the persisted one; else the first successful poll), or `max_s`
    s elapse. `record_fn(fp)` sees every successful poll; `own_fn(old, new)` names the
    tickets this session changed itself, which wakes nobody. Returns
    `(verdict, lines, stats)`: verdict "changed" (lines = what moved) or
    "heartbeat" (lines = []); stats counts polls / errors / rate holds.
    Never sleeps past the deadline; an error or a rate hold is no change."""
    _check_bounds(interval, max_s)
    deadline = now_fn() + max_s
    stats = {"polls": 0, "errors": 0, "holds": 0}
    while True:
        if backoff_fn() > 0:
            stats["holds"] += 1
        else:
            stats["polls"] += 1
            rows, err = _poll(fetch)
            if err or rows is None:
                stats["errors"] += 1
                sys.stderr.write("stream-wait: poll error, no change (%s)\n"
                                 % (err or "no rows"))
            else:
                fp = fingerprint(rows)
                own, lines = (), []
                if baseline is not None and fp != baseline:
                    own = own_fn(baseline, fp) if own_fn is not None else ()
                    lines = describe_change(baseline, fp, own)
                if record_fn is not None:
                    record_fn(fp)       # after the question: a waiter killed over it asks again
                if lines:
                    return "changed", lines, stats
                if own:
                    sys.stderr.write("stream-wait: this session's own change of %s, still waiting\n"
                                     % ", ".join("#%d" % n for n in sorted(own)))
                baseline = fp
        remaining = deadline - now_fn()
        if remaining <= 0:
            return "heartbeat", [], stats
        sleep_fn(min(interval, remaining))


def _read_part(flags, label, core=False, comments=False):
    """One `core-quals` / `slice-quals` run with `flags` -> its member lines, or
    None when it could not measure (a gh failure exit, an `unmeasurable:` line,
    any exception), logged."""
    import argparse
    import contextlib
    import io
    import cli_quals_cmd
    if core:
        flags = dict(flags, role=window_role())
    buf = io.StringIO()
    try:
        with contextlib.redirect_stdout(buf):
            (cli_quals_cmd.cmd_core_quals if core else
             cli_quals_cmd.cmd_slice_quals)(argparse.Namespace(**flags))
    except (SystemExit, Exception) as exc:  # noqa: BLE001 -- the caller decides, logged
        sys.stderr.write("stream-wait: %s gate unreadable (%s)\n"
                         % (label, type(exc).__name__))
        return None
    lines = [ln for ln in buf.getvalue().splitlines()
             if ln.strip() and (comments or not ln.startswith("#"))]
    if any(ln.startswith("unmeasurable") for ln in lines):
        sys.stderr.write("stream-wait: %s gate %s\n" % (label, lines[0]))
        return None
    return lines


def _gate_part(flags, label, core=False):
    """`_read_part`, where an unreadable list never refuses the wait: the gate
    fails OPEN, like the IDLE clause's "prints 0 (or errors)"."""
    return _read_part(flags, label, core) or []


def named_blockers(rows, slug):
    """`{ticket: [(owner/repo, number)]}` from the newest valid `Waiting-on:`
    line of each row (`{"number", "comments"}`)."""
    from gates import opswait
    out = {}
    for row in rows:
        lines = [rest for c in sorted(row.get("comments") or [], key=lambda c: c.get("createdAt") or "")
                 for rest, problem in opswait.waiting_on_lines(c.get("body")) if not problem]
        refs = []
        for m in _REF_RE.finditer(lines[-1] if lines else ""):
            ref = ("%s/%s" % (m.group(1) or OWNER, m.group(2)) if m.group(2) else slug, int(m.group(3)))
            if ref != (slug, row.get("number")) and ref not in refs:
                refs.append(ref)
        if refs:
            out[row["number"]] = refs
    return out


def all_closed(named, states):
    """The tickets whose every named blocker is known to be closed. A merged PR
    is not: the wait is usually for the release that carries it."""
    return {n: ["%s#%d" % r for r in refs] for n, refs in named.items()
            if all(states.get(r) == "CLOSED" for r in refs)}


def _wait_comments(numbers, root):
    """`{W ticket: (comments, label events, partial)}`, one read for all of them."""
    import cli_quals
    waits = {}
    cli_quals._ops_wait_prefetch_comments(_own_quals(root), root, waits=waits)
    return {n: waits[n] for n in sorted(set(numbers) & set(waits))}


def looks_due(numbers, root):
    """The W tickets with a date ahead on which nobody of us wrote for a day. The date
    frees them from the push, not from the look: on 25.12.2026 three of 17 had ended one
    to three days before and no one had seen it (#1522). Any own comment counts, on a
    weekend too, for a look asks nobody. Any failure is the empty set (logged)."""
    import airuleset
    import cli_quals
    from gates import opswait
    due, now = set(), time.time()
    if not numbers:
        return due
    try:
        login = airuleset._stream_self_login()
        for n, (comments, labels, _partial) in (_wait_comments(numbers, root) if login else {}).items():
            ages = cli_quals._ages_from_comments(comments, login, labels) or {}
            last = ages.get("own") if ages.get("own") is not None else ages.get("any")
            if opswait.target_ahead(ages.get("own_target"), now) and last is not None and now - last > LOOK_EVERY_S:
                due.add(n)
    except Exception as exc:  # noqa: BLE001 -- a hint, never a wedge; logged
        sys.stderr.write("stream-wait: looks unreadable (%s: %s)\n" % (type(exc).__name__, exc))
    return due


def closed_blockers(numbers, root):
    """`{W ticket: [blockers]}` that wait on closed tickets only, a date ahead or not:
    what is left then belongs into a new `Waiting-on:` line. Any failure is {} (logged): it never keeps the waiter from starting."""
    import cli_gh_rate_cost
    from gates import ghread
    if not numbers:
        return {}
    try:
        rows = [{"number": n, "comments": w[0]} for n, w in _wait_comments(numbers, root).items()]
        named = named_blockers(rows, ghread.canonical_slug(root))
        refs = sorted({r for v in named.values() for r in v})
        if not refs:
            return {}
        query = "query={rateLimit{cost remaining} %s}" % " ".join(
            'r%d: repository(owner:"%s",name:"%s"){issueOrPullRequest(number:%d)'
            '{... on Issue{state} ... on PullRequest{state}}}'
            % ((i,) + tuple(repo.split("/", 1)) + (n,)) for i, (repo, n) in enumerate(refs))
        # a repository this account may not see makes gh exit non-zero with the rest answered
        rc, out, err = ghread._run(["gh", "api", "graphql", "-f", query], root, 30, None, None)
        payload = json.loads(out or "{}")
        cli_gh_rate_cost.record_query_cost("stream-wait-blockers", payload)
        data = payload.get("data") or {}
        if rc != 0 and not data:
            raise ValueError((err or "no answer").strip()[:120])
        return all_closed(named, {r: ((data.get("r%d" % i) or {}).get("issueOrPullRequest") or {}).get("state")
                                  for i, r in enumerate(refs)})
    except Exception as exc:  # noqa: BLE001 -- a hint, never a wedge; logged
        sys.stderr.write("stream-wait: blockers unreadable (%s: %s)\n" % (type(exc).__name__, exc))
        return {}


def _now():
    return time.time()


def newest_waits(numbers, root):
    """`{W ticket: (time, text)}`, its newest valid `Waiting-on:` line, or None when no ticket could be read."""
    import cli_quals
    from gates import opswait
    out = {}
    try:
        read = _wait_comments(numbers, root)
        if not read:
            raise ValueError("no ticket read")
        for n, (comments, _labels, _partial) in read.items():
            lines = [(cli_quals._parse_iso_ts(c.get("createdAt")), rest) for c in comments or []
                     for rest, problem in opswait.waiting_on_lines(c.get("body")) if not problem]
            lines = [x for x in lines if x[0] is not None]
            if lines:
                text = max(lines, key=lambda x: x[0])[1]
                out[n] = (min(ts for ts, same in lines if same == text), text)    # repeated words are no new wait
    except Exception as exc:  # noqa: BLE001 -- the question comes at the next start; logged
        sys.stderr.write("stream-wait: wait lines unreadable (%s: %s)\n" % (type(exc).__name__, exc))
        return None
    return out


def review(root, core):
    """The W list, one line a ticket, when the owner's question about it is due
    (`opswait.REVIEW`), else []. Due once in REVIEW_EVERY_S, sooner (REVIEW_NEWER_S) when a
    wait was written since. Asked is asked: the next start waits, so it can never wedge a loop."""
    path, now = state_path(root or os.getcwd()) + ".asked", _now()
    try:
        with open(path, encoding="utf-8") as fh:
            asked = float(fh.read())
    except (OSError, ValueError):          # airuleset:script-ok never asked yet
        asked = 0.0
    asked = asked if asked <= now else 0.0  # the clock ran ahead
    if now - asked < REVIEW_NEWER_S or _default_backoff() > 0:
        return []
    rows = [ln.split("\t") for ln in _gate_part({"ops_wait": True}, "ops-wait", core)]
    rows = {int(r[0]): r[4] for r in rows if len(r) >= 5 and r[0].isdigit()
            and not {"tacit-wait", "tacit-close?"} & set(r[3].split())}   # a client's silence has its own end
    waits = newest_waits(set(rows), root) if rows else None
    if waits is None or (now - asked < REVIEW_EVERY_S       # a line of the first hours is the answer to the question
                         and not any(ts > asked + REVIEW_NEWER_S for ts, _text in waits.values())):
        return []
    try:
        os.makedirs(STATE_DIR, exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(repr(now))
    except OSError as exc:
        sys.stderr.write("stream-wait: the question is not asked, its time cannot be kept (%r)\n" % exc)
        return []
    return ["  #%d %s%s" % (n, title[:90], " -- " + waits[n][1][:220] if n in waits else "") for n, title in sorted(rows.items())]


# `--ops-wait` tags that mean "not simply waiting", in the words the loop acts on.
# `converge!` (the ticket's age) and `unpark?` (main has the release, PROD may wait
# for its window) are none: no push clears them. The second one only adds its hint.
_DEBTS = (("stale!", "today's push is due"),
          ("tacit-close?", "no answer came after the last reminder: read it again and close it"))


def wait_debts(root, core):
    """The W tickets that are not simply waiting: `["<n>\\t<title>: <why>"]`."""
    rows = [ln.split("\t") for ln in _gate_part({"ops_wait": True}, "ops-wait", core)]
    rows = {int(r[0]): (r[3].split(), r[4]) for r in rows if len(r) >= 5 and r[0].isdigit()}
    closed, looks = closed_blockers(set(rows), root), looks_due(set(rows), root)
    out = []
    for n, (tags, title) in rows.items():
        why = ["what it waits for is closed (%s): work it, or write what is left as a new line "
               "`Waiting-on: <third party, not a session> — <event> — <check>` without that number" % ", ".join(closed[n])] if n in closed else []
        if n in looks and not {"tacit-wait", "tacit-close?"} & set(tags):   # a comment would end that silence
            why.append("today's look is due: run the check that its `Waiting-on:` line names and comment what "
                       "you saw; nobody has to be asked before its date")
        why += [text for tag, text in _DEBTS if tag in tags]
        if why and "unpark?" in tags:
            why.append("its release may be out: read PROD")
        if why:
            out.append("%d\t%s: %s" % (n, title, "; ".join(why)))
    return out


_TOTAL_RE = re.compile(r"\b(count|I|M|U|W|P|C)=(\d+)")


def explained(root, core):
    """`--explain`, ONE read of every bucket: `(rows, totals)` with `rows` =
    `[(number or "-", bucket, reason, title)]`; `(None, None)` when unreadable."""
    lines = _read_part({"explain": True}, "explain", core, comments=True)
    totals = {k: int(v) for ln in lines or [] if ln.startswith("# explain:") for k, v in _TOTAL_RE.findall(ln)}
    if not {"count", "U", "W", "M"} <= set(totals):
        return None, None
    return [tuple(ln.split("\t", 3)) for ln in lines if ln.count("\t") >= 3], totals


def left(root):
    """`--left`: `I=<n> U=<n> W=<n>` (I with the owed close-outs), plus `P=` / `M=`
    while a PR is in CI or a merged fix is not live; an unreadable count is
    exit 1, never a 0. A question of no ticket is printed: only its text tells
    the loop what keeps U above 0."""
    rows, totals = explained(root, is_core(root))
    if totals and (not totals["count"] and totals.get("M") or any(_READ_AGAIN in r[2] for r in rows)):
        # a line written or ticked since the last reading (#1559)
        _refresh_facts(root)
        rows, totals = explained(root, is_core(root))
    if totals is None:
        print("stream-wait: the counts are unreadable, this is no proof", file=sys.stderr)
        return 1
    print("I=%d U=%d W=%d" % (totals["count"], totals["U"], totals["W"])
          + "".join(" %s=%d" % (k, totals[k]) for k in ("P", "M") if totals.get(k)))
    for number, bucket, reason, text in rows:
        if number == "-":
            print("  %s without a ticket: %s (%s); kept on a ticket by now? "
                  "`airuleset.py stream-wait --track <its number> '<words of the question>'`"
                  % (bucket, text[:120], reason))
    return 0


def open_labels(number, root):
    """The labels of an open ticket, or None when it is closed or unreadable."""
    from gates import ghread
    rc, out, err = ghread._run(["gh", "issue", "view", str(number), "--json", "state,labels"], root, 30, None, None)
    if rc != 0:
        sys.stderr.write("stream-wait: #%s not read (%s)\n" % (number, (err or "").strip()[-160:]))
        return None
    row = json.loads(out)
    return row["labels"] if row["state"] == "OPEN" else None


def track(root, number, words):
    """`--track N TEXT`: the one open question of this project that contains TEXT is
    ticket N's from now on. N must wait for the owner itself, or the question
    would leave U without an answer."""
    import notify
    import question_attribution
    import statusbar
    from cli_ticket_state import owner_question
    number, asked = int(number), notify.load_questions()
    hits = [k for k, v in asked.items() if words and isinstance(v, dict) and not question_attribution.is_notice(v)
            and statusbar._question_same_project(root or os.getcwd(), v.get("cwd"))
            and words in "%s %s" % (v.get("block") or "", v.get("question") or "")]
    if len(hits) != 1:
        raise ValueError("%d open questions of this project contain %r, it must be exactly one" % (len(hits), words))
    if not owner_question(open_labels(number, root) or ()):
        raise ValueError("#%d is not an open ticket that waits for the owner (needs-answer, needs-decision, ...): "
                         "the question would drop out of U unanswered" % number)

    def change(now):
        if now.get(hits[0]) != asked[hits[0]]:       # answered or replaced meanwhile
            return False
        now[hits[0]]["tracked"] = number
    if not notify.change_questions(change):
        raise ValueError("the question map could not be written")
    print("stream-wait: the question counts with #%d now" % number)
    return 0


_READ_AGAIN = "#1559"    # in the reason of a merged ticket with open lines (cli_ticket_state)


def _refresh_facts(root):
    """Rewrite the ticket facts the buckets are read with. A failure is logged and
    leaves the older ones."""
    import subprocess
    r = subprocess.run([sys.executable, os.path.join(os.path.dirname(os.path.abspath(__file__)), "airuleset.py"),
                        "tickets-status", "--refresh", "--cwd", root or os.getcwd()],
                       capture_output=True, text=True, timeout=120)
    if r.returncode != 0:
        sys.stderr.write("stream-wait: facts not refreshed (%s)\n" % (r.stderr or "").strip()[-160:])


def _with_reasons(work, root, core):
    """The workable tickets, each still labelled `ops-wait` or merged in part (#1559)
    with the reason it is work (without it the natural reaction is one more
    comment, which changes nothing), plus a full box's owed close-outs; a stream pays those
    first (`close_owed_rows`)."""
    rows, _totals = explained(root, core)
    why = {n: reason for n, bucket, reason, _t in rows or [] if bucket == "I" and ("ops-wait" in reason or _READ_AGAIN in reason)}
    out = []
    for ln in work:
        num = ln.partition("\t")[0]
        out.append("%s (%s)" % (ln, why[num]) if num in why else ln)
    return out + ["%s\t%s (%s)" % (n, title, reason) for n, bucket, reason, title in rows or []
                  if core and bucket == "C"]


def _cap(totals, core):
    return IN_CI_MAX_S if (totals or {}).get("P") else DEFAULT_MAX_S if core and (totals or {}).get("M") else None


def in_flight(root, core):
    """`(seconds, lines)`: how long to wait at most while a PR is in CI or a merged
    fix is not live, and their names. Neither end changes a ticket."""
    rows, totals = explained(root, core)
    cap = _cap(totals, core)
    return cap, ["#%s %s" % (n, title) for n, bucket, _r, title in rows or []
                 if cap and bucket in ("P", "M")]


def idle_gate(root, backoff_fn=_default_backoff, core=False):
    """(dispatchable lines, unhandled-bounce lines) from the SAME
    `slice-quals --list-dispatchable` / `--bounces --unhandled` derivation the
    IDLE clause names (#1329, never a parallel derivation, #367). The process
    cwd is the repo the waiter serves, exactly as for `slice-quals` itself.
    Under a cached gh-rate backoff the gate is skipped (fail open, logged) so
    a relaunch never spends the shared budget."""
    if backoff_fn() > 0:
        sys.stderr.write("stream-wait: gh-rate backoff, idle gate skipped\n")
        return [], []
    def workable():
        return _with_reasons(_gate_part({"list_dispatchable": True}, "dispatchable", core), root, core)
    work = workable()
    if any("ops-wait" in ln or _READ_AGAIN in ln for ln in work):     # its comment or its lines may be newer than the facts
        _refresh_facts(root)
        work = workable()
    bounces = [] if core else _gate_part({"bounces": True, "unhandled": True}, "bounce")
    return work + wait_debts(root, core), bounces


def own_and_idle(old, new, root, core, max_s):
    """The tickets this session changed itself, or none when the box is not idle any more:
    an own `needs-answer` taken off puts a ticket into I, an own close frees what waited
    for it, an own PR is looked at sooner than `max_s`. Any doubt or failure is none (logged)."""
    try:
        import cli_own_writes
        own = cli_own_writes.own_changes(old, new, root)
        if own != {n for n in set(old) | set(new) if old.get(n) != new.get(n)}:
            return own              # somebody else's change ends the wait anyway
        totals = explained(root, core)[1]
        idle = (totals is not None and _default_backoff() <= 0 and (_cap(totals, core) or max_s) >= max_s
                and not any(idle_gate(root, core=core)))
        return own if idle else set()
    except Exception as exc:  # noqa: BLE001 -- unsure is a wake, never a dead waiter; logged
        sys.stderr.write("stream-wait: own change not checked (%s: %s)\n" % (type(exc).__name__, exc))
        return set()


def _refuse(dispatchable, bounces):
    """#1329: print the waiting work and the refusal; exit code 3."""
    from gates import opswait
    print("stream-wait: REFUSED -- work is waiting, the loop is not "
          "idle; exit 3 is not 'gone', relaunching refuses again until each "
          "ticket below is worked or parked in W/U. Work it now (a priority "
          "order sets ORDER, never SCOPE). A push on a W ticket is a request "
          "sent today to whoever can move it, with its link on the ticket; "
          "\"still waiting\" is not one. A wait whose blocker is closed goes "
          "back to work, or its `Waiting-on:` line names what is left:")
    for ln in dispatchable:
        num, _, title = ln.partition("\t")
        print("  #%s %s" % (num, title))
    if any("ops-wait" in ln for ln in dispatchable):
        print(opswait.QUESTIONS)
    for ln in bounces:
        print("  #%s unhandled gk BOUNCE -- rework it or ask the owner"
              % ln.partition("\t")[0])
    return 3


def close_owed_rows(root):
    """#1428: close the owed C rows (fix on main and live) before idling ->
    `([(number, title)] close-out rows the stream must finish, report lines)`.
    Never raises (a failure only leaves them for the next run)."""
    try:
        import cli_close_released
        res, lines = cli_close_released.run_for(root or os.getcwd(), apply=True)
        titles = {int(ln.split()[0][1:]): ln for ln in lines if ln.startswith("#")}
        return [(n, titles.get(n, "")) for n in res.get("closeout", [])], lines
    except Exception as exc:   # noqa: BLE001  # airuleset:script-ok logged, retried next run
        return [], ["close-released failed: %r" % (exc,)]


def add_arguments(p):
    p.add_argument("--interval", type=int, default=DEFAULT_INTERVAL_S, help="Seconds between polls (default 300)")
    p.add_argument("--max", type=int, help="Heartbeat exit after this many seconds (default 3600, full authority 21600)")
    p.add_argument("--left", action="store_true", help="Only print I=<n> U=<n> W=<n>: what the loop still has open (#1522)")
    p.add_argument("--rest", action="store_true", help="Only wait for the restart the watchdog announced: 20 minutes, asks nothing (#1434)")
    p.add_argument("--track", nargs=2, metavar=("N", "TEXT"),
                   help="The asked question that contains TEXT is kept on ticket N: count the two once (#1522)")


def rest():
    """The window was asked for a rest so that it can be opened again with a smaller file (#1434)."""
    print("stream-wait: resting for the restart of this window, %d minutes at most" % (REST_MAX_S // 60), flush=True)
    time.sleep(REST_MAX_S)
    print("stream-wait: no restart came, go on with your work")
    return 0


def run(args):
    """The `stream-wait` command body -> exit code (0 changed/heartbeat,
    2 refused: invalid bounds, 3 refused: work is dispatchable, a bounce is
    unhandled (#1329), a W ticket is not simply waiting, or the question about the
    whole W list is due (#1522))."""
    if getattr(args, "rest", False) is True:
        return rest()
    interval = getattr(args, "interval", DEFAULT_INTERVAL_S)
    try:
        root = _repo_root()
        core = is_core(root)
        if getattr(args, "left", False) is True:
            return left(root)
        if isinstance(getattr(args, "track", None), list):
            return track(root, *args.track)
        max_s = getattr(args, "max", None)
        # a gatekeeper window also owes reviews within an hour of a push, and no ticket shows one
        max_s = max_s if max_s is not None else CORE_MAX_S if core and not window_role() else DEFAULT_MAX_S
        _check_bounds(interval, max_s)
        # #1428: a stream pays its owed C off first; a full box closes its own by hand
        closeout, lines = ([], []) if core else close_owed_rows(root)
        for line in lines:
            print("stream-wait: " + line)
        if closeout:   # live fixes whose close-out steps are the stream's work
            return _refuse(["%d\tclose-out owed" % n for n, _l in closeout], [])
        dispatchable, bounces = idle_gate(root, core=core)
        if dispatchable or bounces:
            return _refuse(dispatchable, bounces)
        waiting = review(root, core)
        if waiting:
            from gates import opswait
            print(opswait.REVIEW % (len(waiting), "\n".join(waiting)))
            return 3
        cap, lines = in_flight(root, core)
        if lines:
            print("stream-wait: in CI or merged and not live yet, look at them yourself: " + "; ".join(lines))
        max_s = min(max_s, cap or max_s)
        path = state_path(root or os.getcwd())
        verdict, lines, stats = wait_for_change(
            make_fetch(root), interval, max_s, baseline=load_baseline(path),
            record_fn=lambda fp: save_baseline(path, fp),
            own_fn=lambda old, new: own_and_idle(old, new, root, core, max_s))
    except ValueError as exc:
        print("stream-wait: %s" % exc, file=sys.stderr)
        return 2
    tally = "%d polls, %d gh errors, %d rate holds" % (
        stats["polls"], stats["errors"], stats["holds"])
    if verdict == "changed":
        print("stream-wait: CHANGED (%s) -- re-check `%s-quals` and work "
              "what arrived:" % (tally, "core" if core else "slice"))
        for ln in lines:
            print("  " + ln)
    else:
        print("stream-wait: HEARTBEAT -- no change in %ss (%s); relaunch "
              "stream-wait if nothing is dispatchable" % (max_s, tally))
    return 0
