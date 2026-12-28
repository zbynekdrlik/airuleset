"""cli_ticket_facts — the machine facts behind the #1141 P / M / C buckets.

Facts no label can give (#1141 slice 3), read into a
`cli_ticket_state.TicketFacts` for `bucketize`:

- `open_pr` / `pipeline` (P): the tickets an OPEN pull request is linked to,
  and the subset whose PR is in CI — PENDING checks on a non-draft PR whose
  head commit is at most PIPELINE_MAX_AGE_S old (an EXPECTED check that never
  reports, or a stuck run, is not "in CI": the ticket stays I). A GraphQL
  query over the repo's open PRs (pages of 50, at most 100; more = unknown —
  #1188 cost cap: 1 point per 50-PR page vs 2 for one 100-PR page). A PR is
  linked the same way M links a merged PR (`cli_release_state._issue_refs`: a
  `#N` in the title, a closing keyword or an `Issue: #N` line in the body),
  plus GitHub's own `closingIssuesReferences`. Any open linked PR keeps C open.
- `on_main`: the OPEN tickets whose fix commit is already on main
  (`cli_release_state.merged_released_oids` — 3-branch repos only: only their
  PR cache records the fix commit), split by the deploy state the repo
  declares (`watchdog/deploy_state.deploy_declaration`): DEPLOYED when every
  declared PROD instance runs at least the version of the first main commit
  that contains the fix (the release merge — a bump-at-cut repo such as
  odoo-erp carries the PREVIOUS release at the fix commit itself), PENDING
  when one does not yet (M), RELEASED when the repo declares no deploy state
  (C). An unreadable registry, a partial PROD read, an unreadable PROD
  version or an unparseable release version leaves the ticket out (unknown).
- `wait_unbacked` (#1298, and #1522: nobody asked for three days whether it has to wait): for the PLAIN `ops-wait` W rows only
  (`cli_ticket_state.plain_ops_wait`), why the row has no valid third-party
  wait (`gates.opswait.unbacked_reason`: no `Waiting-on:` line, one older
  than 3 days with no newer cited push, or a passed own `Ops-wait-target:`
  date, #1404) — such a row counts in I. Read from
  the SAME batched W comment prefetch the `--ops-wait` stale tags use
  (`cli_quals._ops_wait_prefetch_comments`, O(quals) GraphQL pages, no
  per-row call); a row missing from it (>100 comments, a failed page) is
  unknown and keeps W. Reused for WAIT_REUSE_S only while the W set AND every
  W issue's `updatedAt` (ETag-cached REST snapshot, 304 = free) are
  unchanged, so a re-arm comment moves the row back to W on the next refresh
  (#1441; unreadable stamps keep the old time-only reuse).
- `reopened` (ruling 1): for the live (C) candidates only, ONE batched
  GraphQL call reads `stateReason` on every refresh (never reused); REOPENED
  keeps C open, and an unreadable answer is unknown (no C). The quals path
  sees a reopen at the next footer refresh (its cache is at most 10 min old).
- `open_work` (#1435, #1559): the same call reads the description of the live
  tickets and of the merged ones that are not live. An epic or an open
  `- [ ]` line keeps the first out of C and the second out of M. The last
  reading (`waiting`: when, which, what) is good for 2 hours, also over a
  failed one; a merged ticket it does not cover counts as not all done.
- `rot` (#1435 reopened): for the live rows with open work, when the
  open-line set last changed (`cli_ticket_rot.read_detail` + `carry`: one
  edit-time call + one ref-state call, the `since` carried in this cache); a
  live row unchanged > 2 days with an actionable line ROTS.

The #1067 lesson: no blocking gh call on the watchdog / footer render /
`--count` path. Only `refresh()` reads the facts, and only the detached footer
refresher (`tickets-status --refresh`, via `cli_ticket_route.footer`) calls
it. It writes one cache file per repo, which `load()` reads with zero gh, so
`core-quals`/`slice-quals` count the same buckets as the footer. Every failure
is "unknown", never a guess: the PR facts None, an `on_main` ticket left out,
a stale / missing / corrupt cache → empty facts → the ticket keeps the bucket
the labels give it (the pre-slice-3 number).
"""

import calendar
import dataclasses
import hashlib
import json
import os
import re
import subprocess
import time

import cli_release_state
import cli_ticket_rot
import cli_ticket_state as ts
import statusbar
from gates import opswait

FACTS_MAX_AGE_S = 600       # the quals commands trust a cache at most this old
ROT_STALE_MAX_S = 2 * 3600   # #1435: rot (days-scale, --list order/tag only) reads a cache this old
DEPLOY_TTL_S = 600          # a deploy-state read (HTTP to PROD) is reused this long
PR_REUSE_S = 60             # panes of one repo share one PR read this long
PIPELINE_MAX_AGE_S = 3 * 3600   # a head commit older than this is stuck, not P
WAIT_REUSE_S = 600          # a W comment read (#1298) is reused this long

UNREAD = "its open lines are not read yet"   # #1559: a merged ticket after the push
_ON_MAIN_STATES = (ts.DEPLOYED, ts.RELEASED, ts.PENDING)
_OID_RE = re.compile(r"[0-9a-f]{7,40}")
# #1188: GraphQL bills a connection by its PARENTS' page size (/100): dryRun on
# odoo-erp measured 2 points at pullRequests(first:100) and 1 at first:<=60,
# and the leaf limits change nothing. So page PR_PAGE_SIZE PRs at a time, up to
# PR_MAX_PAGES (the same 100-PR horizon as before: more = unknown), ordered by
# the immutable CREATED_AT so a PR updated mid-read cannot shift pages.
PR_PAGE_SIZE = 50
PR_MAX_PAGES = 2
_PR_QUERY = (
    "query($owner:String!,$name:String!,$cursor:String){repository(owner:"
    "$owner,name:$name){pullRequests(states:OPEN,first:%d,after:$cursor,"
    "orderBy:{field:CREATED_AT,direction:ASC}){pageInfo{hasNextPage endCursor}"
    " nodes{number title body isDraft "
    "closingIssuesReferences(first:20){nodes{number repository{nameWithOwner}}}"
    " commits(last:1){nodes{commit{committedDate statusCheckRollup{state}}}}}}}"
    " rateLimit{cost remaining}}" % PR_PAGE_SIZE)
# #1399: a stream App token gets FORBIDDEN on statusCheckRollup (no checks
# permission) and gh exits 1; the same list without it still proves C's veto.
_PR_QUERY_NO_CHECKS = _PR_QUERY.replace(" statusCheckRollup{state}", "")


def cache_path(root, home=None):
    """`~/.claude/tickets-status/facts-<hash of the repo root>.json` — keyed on
    the project's root, also from a worktree (the footer writes it for the project, the
    quals commands read it, #1613; slugs can differ on a fork clone, #1141 slice 1). The #689 cache
    sweep drops it once its `root` is gone or its `ts` is a week old."""
    key = hashlib.sha1(os.path.realpath(statusbar.ticket_home(root)).encode()).hexdigest()[:16]
    return statusbar.cache_dir(home) / ("facts-%s.json" % key)


def forget(root, home=None):
    """Drop the cached facts (a failed refresh): the quals commands then read
    "unknown" instead of facts that no longer match the footer."""
    path = cache_path(root, home)
    data = _read(path)   # the rot clock (#1435) and the open lines (#1559) outlive a failure
    keep = {k: data[k] for k in ("rot_clock", "waiting") if isinstance(data.get(k), dict) and data[k]}
    try:
        if keep:
            _write(path, keep)
        else:
            path.unlink()
    except OSError:
        pass   # already gone / unwritable: load() ages it out anyway


def _dig(obj, *keys):
    for key in keys:
        if not isinstance(obj, dict):
            return None
        obj = obj.get(key)
    return obj


def _epoch(stamp):
    try:
        return calendar.timegm(time.strptime(stamp, "%Y-%m-%dT%H:%M:%SZ"))
    except (TypeError, ValueError):
        return None


def open_pr_states(payload, now=None, slug=None):
    """`{ticket: in_ci}` for every ticket an open PR in `payload` (the parsed
    `_PR_QUERY` answer) is linked to; `in_ci` is True when one such PR's head
    commit has PENDING checks, is not a draft and is at most
    PIPELINE_MAX_AGE_S old (no date = fresh). A `closingIssuesReferences`
    entry of another repo than `slug` is ignored. None when the payload is not
    a readable answer or more open PRs exist than one page holds (unknown,
    never an empty "no PR")."""
    now = time.time() if now is None else now
    prs = _dig(payload, "data", "repository", "pullRequests")
    nodes = _dig(prs, "nodes")
    if not isinstance(nodes, list) or _dig(prs, "pageInfo", "hasNextPage"):
        return None
    out = {}
    for pr in nodes:
        number = pr.get("number") if isinstance(pr, dict) else None
        if not isinstance(number, int) or isinstance(number, bool):
            continue
        commits = _dig(pr, "commits", "nodes")
        head = _dig(commits[-1] if isinstance(commits, list) and commits
                    else None, "commit")
        born = _epoch(_dig(head, "committedDate"))
        in_ci = (_dig(head, "statusCheckRollup", "state") == "PENDING"
                 and pr.get("isDraft") is not True
                 and (born is None or now - born <= PIPELINE_MAX_AGE_S))
        linked = cli_release_state._issue_refs(pr.get("title"), pr.get("body"),
                                               number)
        closes = _dig(pr, "closingIssuesReferences", "nodes")
        linked |= {_dig(c, "number") for c in (closes or [])
                   if isinstance(_dig(c, "number"), int) and _same_repo(c, slug)}
        for ticket in linked:
            out[ticket] = out.get(ticket, False) or in_ci
    return out


def _same_repo(ref, slug):
    other = _dig(ref, "repository", "nameWithOwner")
    return not (slug and isinstance(other, str)
                and other.lower() != slug.lower())


def pipeline_numbers(payload, now=None):
    """The P tickets of `payload` (linked to an open PR in CI); None when the
    payload is unreadable."""
    states = open_pr_states(payload, now)
    return None if states is None else frozenset(
        n for n, in_ci in states.items() if in_ci)


def read_prs(slug, gh_fn, now=None):
    """`_read_prs` with the full query, else without check runs (#1399: P is
    then never shown, an open linked PR still keeps C open)."""
    got = _read_prs(slug, gh_fn, now, _PR_QUERY)
    if got is _GH_FAILED:   # only a refused answer is retried, never a cap
        got = _read_prs(slug, gh_fn, now, _PR_QUERY_NO_CHECKS)
    return None if got is _GH_FAILED else got


_GH_FAILED = object()


def _read_prs(slug, gh_fn, now, query):
    """The open PRs in pages of PR_PAGE_SIZE (`gh_fn(args) -> stdout`, "" on
    any error), merged into one payload → the `open_pr_states` map. None when
    the slug or any page is unusable, or more than PR_MAX_PAGES pages exist
    (unknown, exactly as the former single 100-PR page). Each page's GraphQL
    cost is recorded (#1188)."""
    import cli_gh_rate_cost
    owner, _, name = (slug or "").partition("/")
    if not owner or not name:
        return None
    nodes, cursor, more = [], None, False
    for _page in range(PR_MAX_PAGES):
        args = ["api", "graphql", "-f", "query=" + query,
                "-f", "owner=" + owner, "-f", "name=" + name]
        raw = gh_fn(args + (["-f", "cursor=" + cursor] if cursor else []))
        try:
            payload = json.loads(raw)
        except (TypeError, ValueError):
            return _GH_FAILED if _page == 0 else None
        cli_gh_rate_cost.record_query_cost("ticket-facts-prs", payload)
        prs = _dig(payload, "data", "repository", "pullRequests")
        if not isinstance(_dig(prs, "nodes"), list):
            return None                     # an unreadable page: unknown
        nodes += prs["nodes"]
        more = bool(_dig(prs, "pageInfo", "hasNextPage"))
        cursor = _dig(prs, "pageInfo", "endCursor")
        if not more or not cursor:
            break
    return open_pr_states({"data": {"repository": {"pullRequests": {
        "pageInfo": {"hasNextPage": more}, "nodes": nodes}}}}, now, slug)


REOPENED_MAX = 100   # one batched stateReason call; more candidates = unknown


def read_live(slug, gh_fn, numbers, bodies_out=None):
    """ONE batched GraphQL call (`iN:issue(number:N){stateReason title body}`
    aliases, ruling 1) over the live candidates: `(reopened, open_work)` =
    the REOPENED subset and `{number: why}` for an epic or a body with an
    open `- [ ]` line (#1435: work remains, so never C). `(None, None)`
    (unknown) on a bad slug, more than REOPENED_MAX numbers, any gh error or
    a missing issue.
    `bodies_out` (a dict) receives `{number: body}` of the open-work rows, so
    the #1435 rot read needs no second body read."""
    owner, _, name = (slug or "").partition("/")
    numbers = sorted({int(n) for n in numbers or ()})
    if not numbers:
        return frozenset(), {}
    if not owner or not name or len(numbers) > REOPENED_MAX:
        return None, None
    query = ("query($owner:String!,$name:String!){repository(owner:$owner,"
             "name:$name){%s} rateLimit{cost remaining}}" % " ".join(
                 "i%d:issue(number:%d){stateReason title body}" % (n, n)
                 for n in numbers))
    raw = gh_fn(["api", "graphql", "-f", "query=" + query,
                 "-f", "owner=" + owner, "-f", "name=" + name])
    try:
        payload = json.loads(raw)
    except (TypeError, ValueError):
        return None, None
    import cli_gh_rate_cost
    cli_gh_rate_cost.record_query_cost("ticket-facts-reopened", payload)
    repo = _dig(payload, "data", "repository")
    nodes = [_dig(repo, "i%d" % n) for n in numbers]
    if not all(isinstance(node, dict) for node in nodes):
        return None, None
    from cli_close_released import keep_reason
    reopened = frozenset(n for n, node in zip(numbers, nodes)
                         if node.get("stateReason") == "REOPENED")
    open_work = {}
    for n, node in zip(numbers, nodes):
        why = keep_reason(node.get("title") or "", node.get("body") or "")
        if why:
            open_work[n] = why
            if bodies_out is not None:
                bodies_out[n] = node.get("body") or ""
    return reopened, open_work


def read_reopened(slug, gh_fn, numbers):
    """The REOPENED subset of `numbers` (None = unknown), via `read_live`."""
    return read_live(slug, gh_fn, numbers)[0]


def on_main_states(oids, instances, version_at):
    """`{ticket: DEPLOYED|RELEASED|PENDING}` for the tickets whose fix is on
    main. `oids` maps a ticket to its fix commit (or a list of them: every
    one must be live); `instances` is None when the repo declares no deploy
    state, else the `fetch_deploy_state` rows (`main_version`/`prod_version`);
    `version_at(oid)` reads the version that shipped the commit (None =
    unknown). An unreadable PROD version makes every one PENDING (#1399); a
    ticket whose own version cannot be told is left out (its label bucket)."""
    if not oids:
        return {}
    if instances is None:
        return {int(n): ts.RELEASED for n in oids}
    rows = [i for i in instances if isinstance(i, dict)
            and i.get("configured", True)]   # #1399: no key here = not judged here
    prods = [i.get("prod_version") for i in rows]
    if not prods or not all(prods):   # #1399: on main, live state not told = M
        return {int(n): ts.PENDING for n in oids}
    from watchdog import release_watch

    def ahead(version):
        return [release_watch.main_ahead_of_prod(version, p) for p in prods]

    main = next((i.get("main_version") for i in rows
                 if i.get("main_version")), None)
    if main and all(a is False for a in ahead(main)):
        return {int(n): ts.DEPLOYED for n in oids}   # PROD runs main itself
    out = {}
    for number, commits in oids.items():
        commits = [commits] if isinstance(commits, str) else list(commits or ())
        versions = [version_at(c) for c in commits]
        if not versions or not all(versions):
            continue
        verdicts = [a for v in versions for a in ahead(v)]
        if any(a is None for a in verdicts):
            continue
        out[int(number)] = ts.PENDING if any(verdicts) else ts.DEPLOYED
    return out


def _read(path):
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _write(path, data):
    # airuleset:script-ok never-raise: a failed write only makes the quals
    # commands read "unknown" (the old buckets); the footer refresh goes on.
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = "%s.%d.tmp" % (path, os.getpid())
        with open(tmp, "w") as fh:
            fh.write(json.dumps(data))
        os.replace(tmp, path)
    except OSError:
        pass


def _ints(values):
    return [n for n in values if isinstance(n, int) and not isinstance(n, bool)
            ] if isinstance(values, list) else []


def read_wait(numbers, ages_of, now):
    """`{ticket: reason}` for the plain ops-wait `numbers` PROVEN to have no
    valid third-party wait (#1298). `ages_of(n)` gives the comment ages
    (`cli_quals._ages_from_comments`) or None (not read: unknown, keeps W)."""
    out = {}
    for n in sorted(numbers):
        reason = opswait.unbacked_reason(ages_of(n), now)
        if reason:
            out[n] = reason
    return out


def _default_wait_ages(root, own_stream, numbers):
    """`ages_of(n)` over ONE batched comment prefetch of the box's W members
    (the quals that produced them: the stream's slice or the full box's
    obligation union). A row absent from the prefetch reads None (unknown):
    no per-row gh call is ever made here. A thread over the comment cap is judged
    by its newest comments (`partial`, #1522)."""
    import cli_quals
    quals = (cli_quals._slice_quals(own_stream, root) if own_stream
             else cli_quals._obligation_quals())
    waits = {}
    cli_quals._ops_wait_prefetch_comments(quals, root, waits=waits)
    login = cli_quals._stream_self_login()

    def ages_of(n):
        if n not in waits:
            return None
        comments, labels, partial = waits[n]
        ages = cli_quals._ages_from_comments(comments, login, labels)
        return ages and dict(ages, partial=partial)
    return ages_of


def _default_wait_stamps(root, slug, numbers):
    """#1441: `{ticket: updatedAt}` of the W `numbers` from the ETag-cached
    REST open-issue snapshot (`gates.ghread.list_open_issues_cached`, the
    one `_union_open_issues` just read in this refresh: a 304 re-poll is
    budget-free). A new comment bumps an issue's `updatedAt`, so a changed
    stamp means the cached W verdict may be stale. None = unknown (no slug,
    the `AIRULESET_QUALS_NO_SNAPSHOT=1` kill-switch, a snapshot error)."""
    if not slug or os.environ.get("AIRULESET_QUALS_NO_SNAPSHOT") == "1":
        return None
    from gates import ghread
    try:
        rows, err = ghread.list_open_issues_cached(slug, cwd=root, timeout=20)
    except Exception as e:  # noqa: BLE001 — unknown, never break the refresh
        import sys
        sys.stderr.write("tickets-status: W stamp read skipped (%s)\n" % e)
        return None
    if err or not isinstance(rows, list):
        return None
    return {r["number"]: r["updatedAt"] for r in rows
            if isinstance(r, dict) and r.get("number") in numbers
            and isinstance(r.get("updatedAt"), str)}


def _stamps_match(entry, stamps, numbers):
    """True when the cached W read may be reused against the current
    `stamps` (#1441): unknown stamps (None) keep the time-only reuse; known
    stamps must name every W number with the value the cached read saw."""
    if stamps is None:
        return True
    seen = entry.get("stamps")
    if not isinstance(seen, dict):
        return False
    return all(stamps.get(n) is not None and seen.get(str(n)) == stamps.get(n)
               for n in numbers)


def _wait_facts(prev, numbers, now, root, own_stream, wait_fn, slug=None,
                stamp_fn=None):
    """`(cache entry, {ticket: reason})`: the previous read when it is fresh,
    covers every W number now and no W issue changed since (#1441: its
    `updatedAt` stamp, so a re-arm comment is seen on the next refresh), else
    a new read. A failed read is logged and unknown (an empty map, not
    cached). The stamps are read BEFORE the comments: a comment landing in
    between leaves an older stamp, so the next refresh re-reads."""
    if not numbers:
        return {"ts": now, "members": [], "unbacked": {}}, {}
    stamps = (stamp_fn or _default_wait_stamps)(root, slug, numbers)
    entry = prev.get("wait")
    if (isinstance(entry, dict) and _fresh(entry.get("ts"), now, WAIT_REUSE_S)
            and numbers <= set(_ints(entry.get("members")))
            and _stamps_match(entry, stamps, numbers)):
        raw = entry.get("unbacked")
        raw = raw if isinstance(raw, dict) else {}
        return entry, {int(k): v for k, v in raw.items() if str(k).isdecimal()
                       and int(k) in numbers and isinstance(v, str) and v}
    try:
        unbacked = read_wait(numbers, (wait_fn or _default_wait_ages)(
            root, own_stream, numbers), now)
    except Exception as e:  # noqa: BLE001 — never break the footer refresh
        import sys
        sys.stderr.write("tickets-status: W comment read skipped (%s)\n" % e)
        return None, {}
    return ({"ts": now, "members": sorted(numbers),
             "unbacked": {str(n): r for n, r in unbacked.items()},
             "stamps": None if stamps is None else {
                 str(n): s for n, s in sorted(stamps.items())}}, unbacked)


def _wait_from_cache(data, now):
    """The cached `{ticket: reason}` (load path), {} when absent or stale."""
    entry = data.get("wait")
    if not (isinstance(entry, dict)
            and _fresh(entry.get("ts"), now, FACTS_MAX_AGE_S + WAIT_REUSE_S)):
        return {}
    raw = entry.get("unbacked")
    return {int(k): v for k, v in (raw.items() if isinstance(raw, dict) else ())
            if str(k).isdecimal() and isinstance(v, str) and v}


def _facts(merged, handed, prs, on_main, reopened=frozenset(), wait=None,
           open_work=(), rot_detail=None, now=None, waiting=None):
    """The TicketFacts. `prs` or `reopened` None = UNKNOWN, so no ticket can
    be proven done: a live (DEPLOYED/RELEASED) state is dropped and the
    ticket keeps its label bucket (review round 2, ruling 1). `open_work`
    None = unknown too (a gh error, or a cache written before #1435).
    `waiting` (#1559): the cache entry with the open lines of the merged
    tickets; one it has not read has work left, for all we know. None = the
    caller has no reading at all and judges by the merge alone.
    `rot_detail` (#1435 reopened): the per-row open-line clock + counts; ROT
    is judged against `now` here (a cached detail ages on load), only for the
    rows whose live state survived the vetoes above, never a reopened one."""
    if prs is None or reopened is None or open_work is None:
        on_main = {n: s for n, s in (on_main or {}).items() if s == ts.PENDING}
    prs, now = prs or {}, time.time() if now is None else now
    merged_numbers = frozenset(int(n) for n in (merged or ()))
    waiting_work = {} if waiting is None else _waiting_work(
        merged_numbers | {n for n, s in (on_main or {}).items() if s == ts.PENDING}, waiting, now)
    return ts.TicketFacts(merged=merged_numbers,
                          merged_docs=frozenset(   # #1228: keeps C open
                              int(n) for n in getattr(merged, "docs", ())),
                          handed=dict(handed or {}),
                          pipeline=frozenset(n for n, c in prs.items() if c),
                          on_main=dict(on_main or {}),
                          open_pr=frozenset(prs),
                          reopened=frozenset(reopened or ()),
                          wait_unbacked=dict(wait or {}),
                          open_work={**waiting_work, **dict(open_work or ())},
                          rot=cli_ticket_rot.rot_of(
                              rot_detail, open_work, now,
                              live={n for n, s in (on_main or {}).items()
                                    if s in (ts.DEPLOYED, ts.RELEASED)},
                              reopened=reopened or ()))


def _fresh(stamp, now, ttl):
    return (isinstance(stamp, (int, float)) and not isinstance(stamp, bool)
            and 0 <= now - stamp <= ttl)


def refresh(root, slug, numbers, *, gh_fn, merged=(), handed=None, home=None,
            now=None, released_fn=None, deploy_fn=None, version_at_fn=None,
            wait=(), own_stream=None, wait_fn=None, stamp_fn=None):
    """Read the facts for the open `numbers` of the repo at `root`, cache them
    for the quals commands, and return the `TicketFacts` (with the given
    `merged` numbers and `handed` map). Seams: `gh_fn(args) -> stdout`,
    `released_fn(root, numbers, slug) -> {ticket: commits}`, `deploy_fn(root,
    slug) -> None | {"instances", "version_file"}`, `version_at_fn(root,
    file, oid)`. The PR read is shared by the panes of one repo for
    PR_REUSE_S; the deploy read (HTTP to PROD) runs only when a released
    ticket exists and is reused for DEPLOY_TTL_S. `wait` = the plain
    ops-wait numbers (#1298), `wait_fn(root, own_stream, numbers) -> ages_of`
    the comment seam, `stamp_fn(root, slug, numbers) -> {n: updatedAt} | None`
    the W change-stamp seam (#1441)."""
    now = time.time() if now is None else now
    numbers = {int(n) for n in (numbers or ())}
    path = cache_path(root, home)
    prev = _read(path)
    if (_fresh(prev.get("pr_ts"), now, PR_REUSE_S)
            and isinstance(prev.get("open_pr"), list)):
        running = set(_ints(prev.get("pipeline")))
        prs = {n: n in running for n in _ints(prev.get("open_pr"))}
        pr_ts = prev["pr_ts"]
    else:
        prs = read_prs(slug, gh_fn, now) if numbers else {}
        pr_ts = now if numbers else None   # an empty row set is never reused
    oids = (released_fn or _default_released)(root, numbers, slug) or {}
    deploy = prev.get("deploy")
    if oids and not (isinstance(deploy, dict)
                     and _fresh(deploy.get("ts"), now, DEPLOY_TTL_S)):
        deploy = {"ts": now, "decl": (deploy_fn or _default_deploy)(root, slug)}
    decl = deploy.get("decl") if isinstance(deploy, dict) else None
    states = on_main_states(
        oids, None if decl is None else (decl.get("instances") or []),
        lambda oid: version_at_fn(root, (decl or {}).get("version_file"), oid)
        if version_at_fn else _default_version_at(
            root, (decl or {}).get("version_file"), oid,
            main_ref=(decl or {}).get("main_ref") or "origin/main"))
    # Read every refresh, never reused: a close+reopen by the self-close guard
    # inside any reuse window would read C again (delta re-review). It runs
    # only when a live (C) candidate exists, or a merged one (#1559: its open
    # lines keep it out of M). Too many for one call: the live ones alone.
    live = {n for n, st in states.items() if st in (ts.DEPLOYED, ts.RELEASED)}
    asked = live | {n for n, st in states.items() if st == ts.PENDING}
    more = asked | {int(n) for n in merged or ()} & numbers
    asked = more if len(more) <= REOPENED_MAX else asked
    bodies = {}
    reopened, open_work = read_live(slug, gh_fn, asked, bodies_out=bodies)
    waiting = prev.get("waiting") if open_work is None else {
        "ts": now, "read": sorted(asked), "open": {str(n): why for n, why in sorted(open_work.items())}}
    bodies = {n: body for n, body in bodies.items() if n in live}   # only a live row can rot
    rot_detail = cli_ticket_rot.carry(prev.get("rot_clock"), cli_ticket_rot.read_detail(
        slug, gh_fn, bodies)) if bodies else {}
    wait_entry, unbacked = _wait_facts(
        prev, {int(n) for n in (wait or ()) if str(n).isdecimal()}, now,
        root, own_stream, wait_fn, slug=slug, stamp_fn=stamp_fn)
    _write(path, {
        "ts": now, "root": statusbar.ticket_home(root), "pr_ts": pr_ts,
        "pipeline": None if prs is None else sorted(n for n, c in prs.items()
                                                    if c),
        "open_pr": None if prs is None else sorted(prs),
        "on_main": {str(n): s for n, s in sorted(states.items())},
        "reopened": None if reopened is None else sorted(reopened),
        "open_work": None if open_work is None else {
            str(n): w for n, w in sorted(open_work.items())},
        "waiting": waiting,
        "rot_detail": None if rot_detail is None else {
            str(n): d for n, d in sorted(rot_detail.items())},
        "rot_clock": cli_ticket_rot.clock(prev.get("rot_clock"), rot_detail, now),
        "deploy": deploy if isinstance(deploy, dict) else None,
        "wait": wait_entry})
    return _facts(merged, handed, None if prs is None else {
        n: c for n, c in prs.items() if n in numbers}, states, reopened,
        wait=unbacked, open_work=open_work, rot_detail=rot_detail, now=now, waiting=waiting or {})


def _work_map(raw):
    """`{number: why}` from the cache, without what is no such pair."""
    return {int(k): v for k, v in (raw.items() if isinstance(raw, dict) else ())
            if str(k).isdecimal() and isinstance(v, str)}


def _waiting_work(numbers, entry, now):
    """`{number: why}` of the merged `numbers` that are not known to be all
    done (#1559), from the last reading `{ts, read, open}` when it is no older
    than ROT_STALE_MAX_S. Right after a push the merge is known from git and
    the lines are not read yet."""
    entry = entry if isinstance(entry, dict) and _fresh(entry.get("ts"), now, ROT_STALE_MAX_S) else {}
    read, open_ = set(_ints(entry.get("read"))), _work_map(entry.get("open"))
    return {n: open_.get(n, UNREAD) for n in numbers if n in open_ or n not in read}


def load(root, *, merged=(), handed=None, home=None, now=None):
    """The cached facts for the repo at `root` (zero gh), when the footer
    refresher wrote them at most FACTS_MAX_AGE_S ago; otherwise only the
    given `merged` numbers and `handed` map (P and C unknown: old buckets).
    A corrupt value is skipped, never raised into a count."""
    now = time.time() if now is None else now
    data = _read(cache_path(root, home))
    stamp = data.get("ts")
    if not (isinstance(stamp, (int, float)) and not isinstance(stamp, bool)
            and -60 <= now - stamp <= FACTS_MAX_AGE_S):
        bare = _facts(merged, handed, {}, {}, now=now, waiting=data.get("waiting") or {})
        if _fresh(stamp, now, ROT_STALE_MAX_S):   # #1435: P/C unknown, rot still read
            return dataclasses.replace(bare, rot=_cached_rot(data, now))
        return bare
    running = set(_ints(data.get("pipeline")))
    prs = ({n: n in running for n in _ints(data.get("open_pr")) + list(running)}
           if isinstance(data.get("open_pr"), list) else None)
    on_main = {}
    raw = data.get("on_main")
    for key, state in (raw.items() if isinstance(raw, dict) else ()):
        if str(key).isdecimal() and state in _ON_MAIN_STATES:
            try:
                on_main[int(key)] = state
            except ValueError:
                continue
    reopened = data.get("reopened")
    raw_work = data.get("open_work")   # missing (a pre-#1435 cache) = unknown
    open_work = _work_map(raw_work) if isinstance(raw_work, dict) else None
    raw_rot = data.get("rot_detail")
    rot_detail = {int(k): v for k, v in raw_rot.items() if str(k).isdecimal()
                  and isinstance(v, dict)} if isinstance(raw_rot, dict) else None
    return _facts(merged, handed, prs, on_main, frozenset(_ints(reopened))
                  if isinstance(reopened, list) else None,
                  wait=_wait_from_cache(data, now), open_work=open_work,
                  rot_detail=rot_detail, now=now, waiting=data.get("waiting") or {})


def _cached_rot(data, now):
    """The rot rows of a cache too old for P/C (#1435, 9.12.): judged by the
    same `rot_of` against `now`, live = the cached DEPLOYED/RELEASED rows."""
    raw_work, raw_rot = data.get("open_work"), data.get("rot_detail")
    if not (isinstance(raw_work, dict) and isinstance(raw_rot, dict)   # unknown = no live claim,
            and isinstance(data.get("open_pr"), list)                  # as `_facts` vetoes it
            and isinstance(data.get("reopened"), list)):
        return {}
    work = {int(k): v for k, v in raw_work.items() if str(k).isdecimal() and isinstance(v, str)}
    detail = {int(k): v for k, v in raw_rot.items() if str(k).isdecimal() and isinstance(v, dict)}
    raw_main = data.get("on_main")
    live = {int(k) for k, v in (raw_main.items() if isinstance(raw_main, dict) else ())
            if str(k).isdecimal() and v in (ts.DEPLOYED, ts.RELEASED)}
    return cli_ticket_rot.rot_of(detail, work, now, live=live, reopened=_ints(data["reopened"]))


def _default_released(root, numbers, slug):
    return cli_release_state.merged_released_oids(root, numbers,
                                                  slug=slug or None)


def _default_deploy(root, slug):
    """None when the repo declares no deploy state (a local registry read, no
    network); else the per-instance PROD read + the declared version file.
    An unreadable registry, or fewer PROD reads than declared instances
    (the 20 s fetch budget, a fork clone the reader cannot place), gives no
    instances: unknown, never a partial "every instance runs it"."""
    import cli_release_backfill
    from watchdog import deploy_state as ds
    decl, known = ds.deploy_declaration(root, slug=slug or None)
    if not known:
        return {"instances": [], "version_file": None}
    if decl is None:
        return None
    main_ref = cli_release_backfill.canonical_main_ref(root, slug) if slug else None
    if main_ref is None:      # no slug, or a fork without canonical refs
        return {"instances": [], "version_file": None}
    declared = [i for i in decl.get("instances") or [] if isinstance(i, dict)]
    instances = ds.fetch_deploy_state(root, main_ref=main_ref) or []
    return {"instances": instances if len(instances) >= len(declared) else [],
            "version_file": decl.get("main_version_file"), "main_ref": main_ref}


def _default_version_at(root, version_file, oid, main_ref="origin/main"):
    """The version that SHIPPED commit `oid`: the version file at the first
    commit on origin/main's first-parent chain that contains it (the release
    merge). None (unknown) when the fix sits ON that chain (a bump-at-cut
    repo may have shipped it in a later fast-forwarded release), is not on
    main, is not a commit hash, or git cannot tell (review round 2)."""
    if not version_file or not isinstance(oid, str) or not _OID_RE.fullmatch(oid):
        return None
    rng = "%s..%s" % (oid, main_ref)   # #1399: a fork's canonical main
    chain = _git_lines(root, "log", "--first-parent", "--reverse",
                       "--format=%H %P", rng)
    after = _git_lines(root, "rev-list", "--ancestry-path", rng)
    if chain is None or after is None:
        return None
    descendants = set(after)
    shipped = None
    for line in chain:
        commit, *parents = line.split()
        if parents and parents[0].startswith(oid):
            break     # ON the chain: a later ff release may have shipped it
        if commit in descendants:
            shipped = commit         # the first main commit that contains it
            break
    if shipped is None:
        return None   # on the chain, main's tip, or not on main: unknown
    from watchdog import deploy_state as ds
    return ds.read_main_version(root, version_file, ref=shipped)


def _git_lines(root, *args):
    """The stdout lines of a bounded local git read, None on any failure."""
    try:
        r = subprocess.run(["git", "-C", str(root), *args],
                           capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return None
    return r.stdout.splitlines() if r.returncode == 0 else None
