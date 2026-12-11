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
# newest `Spec-trace:` (gates.spec.trace_verdict). WARN during the 7-day soak:
# every verdict is a decision-log line, nothing blocks while ENFORCE is False
# (the enforce flip is a dated checklist line on the ticket). Fail-open on any
# read error (verdict `unreadable`).
# --------------------------------------------------------------------------- #
ENFORCE = False
_BAD = ("missing", "fail-row", "stale")
_LOG_MAX = 512000
_BUDGET_S = 2.5         # all gh reads of one check (the hook's timeout is 5 s)


def _default_log_path():
    return os.path.join(os.path.expanduser("~"), ".claude", "spec-trace-gate.log")


def _log(path, line):
    """Append one decision line (size-rotated to `.1`); never raises."""
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        if os.path.exists(path) and os.path.getsize(path) > _LOG_MAX:
            os.replace(path, path + ".1")
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except OSError as e:
        sys.stderr.write("spec-trace-gate: log write failed: %s\n" % e)


def _read_comments(number, slug, cwd, runner, timeout=_BUDGET_S):
    """[{body, created_at}] of the ticket, or None on any read failure."""
    import json
    from gates import ghread
    env = None if runner else ghread._gh_env()
    rc, out, _err = ghread._run(
        ["gh", "api", "repos/%s/issues/%d/comments" % (slug, number), "--paginate",
         "-q", ".[] | {body: .body, created_at: .created_at}"], cwd, timeout, env, runner)
    if rc != 0:
        return None
    rows = []
    for line in out.splitlines():
        try:
            obj = json.loads(line)
        except ValueError:
            continue
        if isinstance(obj, dict):
            rows.append(obj)
    return rows


def _last_commit_ts(number, cwd, runner):
    """Epoch of the newest local commit citing `#N` / `issue N`, or None."""
    from gates import ghread
    rc, out, _err = ghread._run(
        ["git", "-C", cwd, "log", "--all", "-1", "--format=%ct", "-E",
         "--grep=(#|issue )%d([^0-9]|$)" % number], cwd, 2, None, runner)
    try:
        return float(out.split()[0]) if rc == 0 and out.strip() else None
    except (ValueError, IndexError):
        return None


def acceptance_check(block, cwd, runner=None, log_path=None):
    """(rc, message). rc 2 only when ENFORCE and a ticket's trace is bad."""
    import gates.spec as spec
    if not spec.is_acceptance_question(block):
        return 0, ""
    log_path = log_path or _default_log_path()
    mode = "enforce" if ENFORCE else "warn"
    from gates import audit
    stamp = "%s project=%s" % (audit.iso_now(), os.path.basename(cwd or "") or "?")
    refs = spec.acceptance_refs(block)
    if not refs:
        _log(log_path, "%s #- verdict=no-ticket mode=%s" % (stamp, mode))
        return 0, ""
    from gates import ghread
    slug = ghread.canonical_slug(cwd, runner=runner)
    bad = []
    deadline = time.monotonic() + _BUDGET_S
    for n in refs:
        left = deadline - time.monotonic()
        comments = (_read_comments(n, slug, cwd, runner, timeout=left)
                    if slug and left > 0.2 else None)
        if comments is None:
            verdict, detail = "unreadable", "comments not readable (fail-open)"
        else:
            verdict, detail = spec.trace_verdict(comments, _last_commit_ts(n, cwd, runner))
        _log(log_path, "%s #%d verdict=%s mode=%s %s" % (stamp, n, verdict, mode, detail))
        if verdict in _BAD:
            bad.append("#%d: %s" % (n, detail))
    if not bad:
        return 0, ""
    msg = ("Spec-trace (#1250, %s): a client acceptance question waits for a "
           "current passing Spec-trace on its ticket -- %s. Walk the trace rows "
           "in the handover (skills/odoo-client-messaging/handover-compose.md); "
           "no trace or a FAIL row = no acceptance question yet."
           % (mode.upper(), "; ".join(bad)))
    return (2 if ENFORCE else 0), msg


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--cwd", default=None)
    parser.add_argument("--acceptance", action="store_true")
    args = parser.parse_args(argv)
    try:
        block = sys.stdin.read()
    except Exception:
        return 0        # unreadable stdin -> fail-open (never a false block)
    if not block or not block.strip():
        return 0
    if args.acceptance:
        try:
            rc, msg = acceptance_check(block, args.cwd or os.getcwd())
        except Exception as e:  # airuleset:script-ok fail-open Stop gate, reported
            sys.stderr.write("spec-trace-gate: error (fail-open): %s\n" % e)
            return 0
        if msg:
            sys.stdout.write(msg + "\n")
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
