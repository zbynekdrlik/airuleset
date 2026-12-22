"""gates.spec_question -- the Stop-hook Check 10 runner (#1106 spec anchoring).

Reads the ❓ block text on STDIN, resolves the repo slug (a `--cwd` argument,
or the `AIRULESET_SPEC_QUESTION_SLUG` test seam), and checks it against the
per-repo settled-questions cache (`~/.claude/spec-settled/<slug>.json`, refreshed
off the tickets-status refresh -- no gh on this Stop path). A conflict (the
question re-asks a spec's Settled entry) exits 2 with the quoted settled answer
on STDOUT; every other outcome -- no conflict, cache absent, no slug, an empty
block, ANY error -- exits 0 (FAIL-OPEN), the same never-false-block direction
the sibling gates use.
"""
import argparse
import os
import sys
import time


def _slug_via_notify(base):
    """The repo name via notify.repo_name_for, or None (unimportable / no
    remote) -- the first fallback after the test seam."""
    try:
        import notify
        return notify.repo_name_for(base) or None
    except Exception:
        return None


def _slug_via_ghread(base):
    """The repo name via gates.ghread.resolve_slug (last path component), or
    None -- the final fallback."""
    try:
        from gates import ghread
        slug = ghread.resolve_slug(base)
        return slug.rstrip("/").split("/")[-1] if slug else None
    except Exception:
        return None


def _resolve_slug(cwd):
    """The repo NAME (last path component) for `cwd`, or None. The test seam
    `AIRULESET_SPEC_QUESTION_SLUG` wins first; else `notify.repo_name_for`
    (the fleet's cwd->repo-name derivation); else `gates.ghread.resolve_slug`."""
    seam = os.environ.get("AIRULESET_SPEC_QUESTION_SLUG")
    if seam:
        return seam
    base = cwd or os.getcwd()
    return _slug_via_notify(base) or _slug_via_ghread(base)


# --------------------------------------------------------------------------- #
# #1250 -- `--acceptance`: a client acceptance question reads its ticket's
# newest READY-FOR-REVIEW `Spec-trace:` (gates.spec.trace_verdict). ENFORCED
# since 21.12.2026 (the ticket's ROZHODNUTÉ after a 10-day WARN soak): a bad
# verdict exits 2 with the reason on STDOUT and the hook blocks the Stop. Every
# verdict is ONE decision-log line; nothing goes to stderr (a later check's
# exit 2 would carry it to the model). Fail-open on any read error or crash,
# with its cause logged. ENFORCE = False is the kill switch (log only).
#
# The read runs INSIDE the Stop hook, so its budget is measured from the hook's
# own start (`--hook-start`): it must END by hook start + 4 s, the last second of
# the hook's 5 s left for python's exit and the block line (the hook runs this
# check LAST, so no other check waits behind the read). Stop hooks run in
# parallel and notify-discord-pending.sh reads the question gate's block marker
# after its 3 s settle; the hook holds a pending marker while it decides and the
# notifier waits on it, so a block landing after the settle still keeps the
# rejected draft off the phone (a 2.5 s cut alone failed open on a loaded box).
# --------------------------------------------------------------------------- #
ENFORCE = True
_BAD = ("missing", "fail-row", "stale")
_LOG_MAX = 512000
_BUDGET_S = 2.5         # every gh read of one check, at most
# settings/hooks.json timeout of stop-check-question-quality.sh; the env is for tests,
# where a loaded box starts bash and python in more than that
_HOOK_TIMEOUT_S = float(os.environ.get("AIRULESET_QQ_HOOK_TIMEOUT_S") or 5)
_HOOK_TAIL_S = 1.0      # never read in: python's exit + the hook's block line


def _hook_start(value):
    """The hook's start as epoch seconds, or None. bash's $EPOCHREALTIME prints
    the locale's decimal point (a comma under sk_SK), so both are read."""
    try:
        t = float(str(value).strip().replace(",", "."))
    except (TypeError, ValueError):
        return None
    return t if 0 < t < float("inf") else None


def _default_log_path():
    return os.path.join(os.path.expanduser("~"), ".claude", "spec-trace-gate.log")


def _log(path, line):
    """Append one decision line (size-rotated to `.1`); never raises. A peer
    that rotated first (os.replace -> FileNotFoundError) is not a lost line."""
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        if os.path.exists(path) and os.path.getsize(path) > _LOG_MAX:
            try:
                os.replace(path, path + ".1")
            except FileNotFoundError:
                pass
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except OSError as e:
        sys.stderr.write("spec-trace-gate: log write failed: %s\n" % e)


def _read_comments(number, slug, cwd, runner, timeout):
    """(rows, cause): [{id, body, created_at}] of the ticket, or (None, why)."""
    import json
    from gates import ghread
    env = None if runner else ghread._gh_env()
    rc, out, err = ghread._run(
        ["gh", "api", "repos/%s/issues/%d/comments?per_page=100" % (slug, number),
         "--paginate", "-q", ".[] | {id: .id, body: .body, created_at: .created_at}"],
        cwd, timeout, env, runner)
    if rc != 0:
        # the TAIL of the last error line: a subprocess timeout message ends in
        # "timed out after N seconds" after a long argv (review round 2/3)
        tail = [ln for ln in (err or "").splitlines() if ln.strip()]
        return None, "gh rc=%d %s" % (rc, (tail[-1] if tail else "")[-120:])
    rows = []
    lines = out.split("\n")            # splitlines() also cuts at U+0085 inside a comment
    for i, line in enumerate(lines, 1):
        if not line.strip():
            continue
        try:
            obj = json.loads(line)
        except ValueError:
            obj = None
        if not isinstance(obj, dict):
            # a garbled line may be the RFR carrying the trace: judging the
            # rest would turn a read error into a block
            return None, "unparsable gh output (line %d of %d)" % (i, len(lines))
        rows.append(obj)
    return rows, ""


def acceptance_check(msg, cwd, block=None, sid="", runner=None, log_path=None,
                     hook_start=None, capped=False):
    """(rc, message). rc 2 only when ENFORCE and a named ticket's trace is
    bad; a good ticket, or one nobody could read, excuses a missing or stale
    trace beside it (a related older ticket), never a FAIL row. `msg` is the whole final message (a client draft may sit above the
    question head); ticket numbers come from the ❓ `block` first. `hook_start`
    (epoch s) caps the reads at what the hook has left; `capped` = the hook's
    shared retry cap is reached: log the skip, read nothing."""
    import gates.spec as spec
    if not spec.is_acceptance_question(msg):
        return 0, ""
    from gates import audit, ghread
    log_path = log_path or _default_log_path()
    mode = "enforce" if ENFORCE else "warn"
    slug = ghread.canonical_slug(cwd, runner=runner) if cwd else None
    stamp = "%s project=%s slug=%s sid=%s word=%s" % (
        audit.iso_now(), os.path.basename(cwd or "") or "?", slug or "?", sid or "?",
        (spec.acceptance_word(msg) or "?").replace(" ", "_"))
    if capped:
        _log(log_path, "%s #- verdict=skipped mode=%s retry cap" % (stamp, mode))
        return 0, ""
    refs = spec.acceptance_refs(block or "") or spec.acceptance_refs(msg)
    if not refs:
        _log(log_path, "%s #- verdict=no-ticket mode=%s" % (stamp, mode))
        return 0, ""
    bad, failed, excused = [], False, False
    budget = _BUDGET_S
    if hook_start is not None:
        budget = min(budget, hook_start + _HOOK_TIMEOUT_S - _HOOK_TAIL_S - time.time())
    deadline = time.monotonic() + budget
    for n in refs:
        left = deadline - time.monotonic()
        cid = None
        if not slug:
            verdict, detail = "unreadable", "no canonical repo for the session cwd"
        elif left < 0.2:
            verdict, detail = "unreadable", "read budget spent"
        else:
            comments, cause = _read_comments(n, slug, cwd, runner, left)
            if comments is None:
                verdict, detail = "unreadable", cause
            else:
                res = spec.trace_verdict(comments)
                verdict, detail, cid = res[0], res[1], res.comment_id
        _log(log_path, "%s #%d verdict=%s mode=%s comment=%s %s%s"
             % (stamp, n, verdict, mode, cid or "-", detail,
                "" if hook_start is None else " t=+%.2fs" % (time.time() - hook_start)))
        failed = failed or verdict == "fail-row"
        excused = excused or verdict in ("ok", "unreadable")
        if verdict in _BAD:
            bad.append("#%d: %s" % (n, detail))
    if not bad or (excused and not failed):
        return 0, ""
    text = ("Spec-trace (#1250, %s): a client acceptance question waits for a "
            "current passing Spec-trace in the ticket's newest READY-FOR-REVIEW -- "
            "%s. Walk the trace rows in the handover "
            "(skills/odoo-client-messaging/handover-compose.md); no trace or a "
            "FAIL row = no acceptance question yet." % (mode.upper(), "; ".join(bad)))
    return (2 if ENFORCE else 0), text


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--cwd", default=None)
    parser.add_argument("--acceptance", action="store_true")
    parser.add_argument("--sid", default="")
    parser.add_argument("--hook-start", default=None)
    parser.add_argument("--capped", action="store_true")
    args = parser.parse_args(argv)
    try:
        block = sys.stdin.read()
    except Exception:
        return 0        # unreadable stdin -> fail-open (never a false block)
    if not block or not block.strip():
        return 0
    if args.acceptance:
        # stdin = the whole message; the ❓ block rides AIRULESET_QQ_BLOCK.
        try:
            rc, text = acceptance_check(
                block, args.cwd or "", block=os.environ.get("AIRULESET_QQ_BLOCK"),
                sid=args.sid, hook_start=_hook_start(args.hook_start),
                capped=args.capped)
        except Exception as e:  # airuleset:script-ok fail-open Stop gate, logged
            why = " ".join(("%s: %s" % (type(e).__name__, e)).split())[:200]
            _log(_default_log_path(), "%s sid=%s #- verdict=error mode=%s %s" % (
                time.strftime("%Y-%m-%dT%H:%M:%S"), args.sid or "?",
                "enforce" if ENFORCE else "warn", why))
            sys.stderr.write("spec-trace-gate: error (fail-open): %s\n" % why)
            return 0
        if rc == 2 and text:
            sys.stdout.write(text + "\n")
        return rc
    # Cheap short-circuit: on the vast majority of repos there is NO spec cache
    # at all, and resolving the slug costs a git/notify call. If the whole
    # spec-settled dir is absent or empty, skip before any slug resolution.
    settled_dir = os.path.join(os.path.expanduser("~"), ".claude", "spec-settled")
    try:
        if not os.listdir(settled_dir):
            return 0
    except OSError:
        return 0        # dir absent / unreadable -> fail-open
    try:
        import gates.spec as spec
        slug = _resolve_slug(args.cwd)
        if not slug:
            return 0
        blocked, reason = spec.check_question_against_cache(block, slug)
    except Exception:
        return 0        # any error -> fail-open
    if blocked and reason:
        sys.stdout.write(reason + "\n")
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
