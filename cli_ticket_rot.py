"""cli_ticket_rot — the ROT fact: a live fix whose open lines nobody touches (#1435).

Rounds 1-2 of #1435 only moved a live-fix-with-open-lines row between buckets
(C, then I). This leaf makes the number say what ROTS and gives the stream the
worksheet to finish it:

- `read_detail` (called by `cli_ticket_facts.refresh`, the one detached
  refresher, only when live rows with open work exist): ONE batched GraphQL
  call for each row's last activity (`lastEditedAt`, `createdAt`, the newest
  comment) and ONE for the state of every `#N` its open lines cite
  (`issueOrPullRequest`). Each open line is `done` (it cites refs and every
  one is CLOSED / MERGED: the proof exists, tick it), `linked` (`- [ ] #N` to an
  OPEN ticket: the work lives there) or `open`. An unreadable activity read =
  unknown, no rot claimed; an unreadable ref read = every cited line `open`.
- `rot_of`: ROT = open work, no activity for more than ROT_IDLE_S, and at
  least one `open` / `done` line (a row whose open lines are all links to open
  children waits on them, it does not rot).
- `nudge_clause` (Job 20, from the footer cache, zero gh) and `worksheet_lines`
  (`close-released --rot`) name the rows and the six dispositions a stream may
  give an open line.

Pure except `read_detail` / `worksheet`, which take a `gh_fn(args) -> stdout`.
"""

import calendar
import json
import re
import time

ROT_IDLE_S = 2 * 86400          # "no stream action for > 2 days" (owner, #1435)
ROW_MAX = 100                   # one batched activity call
REF_MAX = 150                   # one batched ref-state call; more = unknown
_REF = re.compile(r"(?<![\w/.#-])#(\d+)\b")
_LINK = re.compile(r"^[ \t>]*[-*] \[ \]\s*#(\d+)\b")
_DONE_STATES = ("CLOSED", "MERGED")
DISPOSITIONS = (
    "tick it with its proof (`- [x] … — <PR / closed #N / read-back>`)",
    "do it now",
    "gk owes it (PROD write / check) → `needs-gatekeeper` + a `Gk-owes:` line",
    "the owner or client owes it → `needs-answer` / `needs-decision` / "
    "`needs-owner-action` (U)",
    "a named third party owes it → `ops-wait` + `Waiting-on: <who> — <event> — <check>` (W)",
    "moved to another ticket → replace the text with `- [ ] #N`",
)


def open_lines(body):
    from cli_close_released import open_box_lines
    return list(open_box_lines(body or ""))


def line_refs(line):
    """Same-repo `#N` refs of one line (never `owner/repo#N`)."""
    return [int(n) for n in _REF.findall(line or "")]


def line_kind(line, states):
    """`linked` / `done` / `open` for one open line, `states` = {ref: STATE}."""
    states = states or {}
    link = _LINK.match(line or "")
    refs = line_refs(line)
    if link and states.get(int(link.group(1))) == "OPEN":
        return "linked"
    if refs and all(states.get(r) in _DONE_STATES for r in refs):
        return "done"
    return "open"


def line_counts(body, states):
    out = {"open": 0, "done": 0, "linked": 0}
    for line in open_lines(body):
        out[line_kind(line, states)] += 1
    return out


def _epoch(stamp):
    try:
        return float(calendar.timegm(time.strptime(stamp, "%Y-%m-%dT%H:%M:%SZ")))
    except (TypeError, ValueError):
        return None


def _query(gh_fn, slug, fields, label):
    owner, _, name = (slug or "").partition("/")
    if not owner or not name or not fields:
        return None
    query = ("query($owner:String!,$name:String!){repository(owner:$owner,"
             "name:$name){%s} rateLimit{cost remaining}}" % " ".join(fields))
    try:
        payload = json.loads(gh_fn(["api", "graphql", "-f", "query=" + query,
                                    "-f", "owner=" + owner, "-f", "name=" + name]))
    except (TypeError, ValueError):
        return None
    import cli_gh_rate_cost
    cli_gh_rate_cost.record_query_cost(label, payload)
    repo = (payload.get("data") or {}).get("repository") if isinstance(payload, dict) else None
    return repo if isinstance(repo, dict) else None


def read_ref_states(slug, gh_fn, refs):
    """{ref: STATE} for the cited refs (one call), or {} when unknown."""
    refs = sorted({int(r) for r in refs})
    if not refs or len(refs) > REF_MAX:
        return {}
    repo = _query(gh_fn, slug, ["r%d:issueOrPullRequest(number:%d){__typename "
                                "... on Issue{state} ... on PullRequest{state}}" % (r, r)
                                for r in refs], "ticket-facts-rot-refs")
    out = {}
    for r in refs:
        node = (repo or {}).get("r%d" % r)
        if isinstance(node, dict) and isinstance(node.get("state"), str):
            out[r] = node["state"]
    return out


def read_detail(slug, gh_fn, bodies):
    """{number: {"since", "open", "done", "linked"}} for the open-work rows
    `bodies` ({number: body}), or None (unknown: no rot claimed)."""
    numbers = sorted(int(n) for n in bodies or ())
    if not numbers:
        return {}
    if len(numbers) > ROW_MAX:
        return None
    repo = _query(gh_fn, slug, ["i%d:issue(number:%d){createdAt lastEditedAt "
                                "comments(last:1){nodes{createdAt}}}" % (n, n)
                                for n in numbers], "ticket-facts-rot")
    if repo is None:
        return None
    refs = {r for n in numbers for line in open_lines(bodies[n]) for r in line_refs(line)}
    states = read_ref_states(slug, gh_fn, refs)
    out = {}
    for n in numbers:
        node = repo.get("i%d" % n)
        if not isinstance(node, dict):
            return None
        comments = ((node.get("comments") or {}).get("nodes") or [])
        stamps = [_epoch(node.get("createdAt")), _epoch(node.get("lastEditedAt"))]
        stamps += [_epoch(c.get("createdAt")) for c in comments if isinstance(c, dict)]
        stamps = [s for s in stamps if s is not None]
        if not stamps:
            return None
        out[n] = dict(line_counts(bodies[n], states), since=max(stamps))
    return out


def rot_of(detail, open_work, now):
    """The ROT rows: {number: entry + "days"} (see the module docstring)."""
    out = {}
    for n, entry in (detail or {}).items():
        if not isinstance(entry, dict) or n not in (open_work or {}):
            continue
        since = entry.get("since")
        if not isinstance(since, (int, float)) or isinstance(since, bool):
            continue
        idle = now - since
        actionable = (entry.get("open") or 0) + (entry.get("done") or 0)
        if idle > ROT_IDLE_S and actionable > 0:
            out[n] = dict(entry, days=int(idle // 86400))
    return out


def describe(entry):
    """The `--explain` reason tail of a rot row."""
    return ("no action for %d d, %d open line(s) + %d whose cited ref is closed "
            "(tick it); `close-released --rot` lists them (#1435)"
            % (entry.get("days", 0), entry.get("open", 0), entry.get("done", 0)))


def nudge_clause(cache):
    """The Job 20 ROT clause from the footer cache entry, or None."""
    n = (cache or {}).get("rot")
    nums = [x for x in ((cache or {}).get("rot_numbers") or []) if isinstance(x, int)]
    if not isinstance(n, int) or isinstance(n, bool) or n <= 0 or not nums:
        return None
    # short (~140 chars): it must fit beside the worst-case Job 20 core (#1197)
    return ("ROT %d #1435 (%s): `close-released --rot` PRED novou prácou; "
            "riadok: odškrtni s dôkazom/sprav/gk/U/W/`- [ ] #N`."
            % (n, " ".join("#%d" % x for x in nums[:3])))


def worksheet_lines(numbers, rot, bodies, titles, states):
    """The `close-released --rot` worksheet, oldest rot first."""
    out = ["# ROT worksheet (#1435): the fix is live, these lines saw no action "
           "for > 2 days. Give EVERY open line one disposition:"]
    out += ["#   %d. %s" % (i, d) for i, d in enumerate(DISPOSITIONS, 1)]
    for n in numbers:
        out.append("#%d (%d d idle) %s" % (n, (rot.get(n) or {}).get("days", 0),
                                           titles.get(n, "")))
        for line in open_lines(bodies.get(n, "")):
            kind = line_kind(line, states)
            hint = {"done": "cited ref closed/merged: tick it if that is its proof",
                    "linked": "linked to an open ticket: it carries the work",
                    "open": "give it a disposition"}[kind]
            out.append("  [%s] %s  — %s" % (kind, line.strip(), hint))
    return out


def worksheet(root, slug, gh_fn):
    """Read the footer cache's rot rows + their bodies (on demand) -> lines."""
    import statusbar
    import cli_ticket_facts
    cache = statusbar._load(statusbar.cache_dir() / (statusbar.cwd_key(root) + ".json"))
    numbers = [x for x in ((cache or {}).get("rot_numbers") or []) if isinstance(x, int)]
    if not numbers:
        return ["close-released --rot: no rot rows in the footer cache (run "
                "`tickets-status --refresh` first if it is older than 10 min)"]
    facts = cli_ticket_facts.load(root)
    repo = _query(gh_fn, slug, ["i%d:issue(number:%d){title body}" % (n, n)
                                for n in numbers[:ROW_MAX]], "ticket-rot-worksheet") or {}
    bodies = {n: (repo.get("i%d" % n) or {}).get("body") or "" for n in numbers}
    titles = {n: (repo.get("i%d" % n) or {}).get("title") or "" for n in numbers}
    refs = {r for b in bodies.values() for line in open_lines(b) for r in line_refs(line)}
    return worksheet_lines(numbers, facts.rot, bodies, titles,
                           read_ref_states(slug, gh_fn, refs))
