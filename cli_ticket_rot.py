"""cli_ticket_rot — the ROT fact: a live fix whose open lines nobody touches (#1435).

Rounds 1-2 of #1435 only moved a live-fix-with-open-lines row between buckets
(C, then I). This leaf makes the number say what ROTS and gives the stream the
worksheet to finish it:

- The CLOCK is the last change of the row's OPEN-LINE SET, never a comment
  (a gk prompt, a bot, a bulk sweep or a bare "working on it" would reset it,
  review round 1): `read_detail` (called by `cli_ticket_facts.refresh`, the one
  detached refresher, only when live rows with open work exist) reads each
  row's `lastEditedAt` / `createdAt` in ONE batched GraphQL call and hashes its
  open lines; `carry` keeps the previous cached `since` while the hash is the
  same, so a body edit that ticks nothing changes nothing.
- ONE more call reads the state of every `#N` the open lines cite
  (`issueOrPullRequest`). A line is `ref-closed` (every cited ref CLOSED /
  MERGED: a CHECK, tick it only if that ref is its proof), `linked` (`- [ ] #N`
  to an OPEN other ticket: the work lives there) or `open`. Odoo task numbers
  (`úloha #2029`), step numbers and ints over GraphQL's Int are not refs.
- `rot_of`: ROT = a LIVE (DEPLOYED/RELEASED, not reopened) row with open work,
  its open-line set unchanged for more than ROT_IDLE_S, and at least one
  `open` / `ref-closed` line. Every unknown claims no rot: an unreadable edit
  read drops the detail, an unreadable ref read marks every row with a
  link-shaped line `unknown`.
- `nudge_clause` (Job 20, from the footer cache, zero gh) and the
  `close-released --rot` worksheet name the rows and the dispositions.

Pure except `read_detail` / `worksheet`, which take a `gh_fn(args) -> stdout`.
"""

import calendar
import hashlib
import json
import re
import time

ROT_IDLE_S = 2 * 86400          # "no stream action for > 2 days" (owner, #1435)
ROW_MAX = 100                   # one batched edit-time call
REF_MAX = 150                   # one batched ref-state call; more = unknown
REF_CALLS_MAX = 12              # bisection budget when one bad `#N` fails a call
CLOCK_KEEP_S = 7 * 86400        # a clock entry unseen this long is pruned
MISSING = "MISSING"             # a `#N` GraphQL cannot resolve (typo, Odoo id): no link
INT_MAX = 2 ** 31 - 1           # a bigger `#N` is a GraphQL Int error, never a ref
FOOTER_MAX_AGE_S = 3600         # a footer entry the worksheet still trusts
_REF = re.compile(r"(?<![\w/.#-])#(\d+)\b")
_NOT_REF_BEFORE = re.compile(
    r"\b(task\w*|úloh\w*|krok\w*|step\w*|bod(?:u|e|om|och)?|odoo)(\s+č\.)?\W{0,3}$", re.I)
_LINK = re.compile(r"^[ \t>]*[-*] \[ \]\s*#(\d+)\b")
_DONE_STATES = ("CLOSED", "MERGED")
DISPOSITIONS = (
    "do it now, then tick it with its proof (`- [x] … — <PR / closed #N / read-back>`)",
    "already done: tick it with its proof",
    "gk owes it (PROD write / check / cron): `airuleset.py gk-request` (gk's own "
    "ticket), then replace the line with `- [ ] #N` to it",
    "the owner owes it: `needs-answer` / `needs-decision` / `needs-owner-action` (U)",
    "the client owes it: not yet asked → `needs-acceptance` (U); asked → `ops-wait` "
    "+ `Waiting-on: <client> — <event> — <check>` (W, #1298)",
    "another third party owes it: `ops-wait` + `Waiting-on: <who> — <event> — <check>` (W)",
    "already moved to an existing ticket: replace the text with `- [ ] #N`; never "
    "open a new ticket to clear rot (#1378: do it, or drop it with one line)",
)


def open_lines(body):
    from cli_close_released import open_box_lines
    return list(open_box_lines(body or ""))


def line_refs(line):
    """Same-repo GitHub `#N` refs of one line (never `owner/repo#N`, an Odoo
    task / step number, or an int GraphQL cannot take)."""
    out = []
    for m in _REF.finditer(line or ""):
        n = int(m.group(1))
        if n <= INT_MAX and not _NOT_REF_BEFORE.search(line[:m.start()]):
            out.append(n)
    return out


def line_kind(line, states, own=None):
    """`linked` / `ref-closed` / `open` for one open line; `states` =
    {ref: STATE}, None = unknown (a link-shaped line is then `unknown`)."""
    link = _LINK.match(line or "")
    target = int(link.group(1)) if link else None
    if link and target != own:
        if states is None or target not in states:
            return "unknown"
        if states[target] == "OPEN":
            return "linked"
    refs = [r for r in line_refs(line) if r != own]
    if states and refs and all(states.get(r) in _DONE_STATES for r in refs):
        return "ref-closed"
    return "open"


def line_counts(body, states, own=None):
    out = {"open": 0, "ref_closed": 0, "linked": 0}
    for line in open_lines(body):
        kind = line_kind(line, states, own)
        if kind == "unknown":
            out["unknown"] = True
        else:
            out[kind.replace("-", "_")] += 1
    return out


def lines_hash(body):
    """The open-line SET (whitespace-normalised, order-free): only a tick, a
    new / removed / rewritten line moves the clock."""
    text = "\n".join(sorted(" ".join(line.split()) for line in open_lines(body)))
    return hashlib.sha1(text.encode()).hexdigest()[:16]


def sort_rank(row):
    """The leading `--list` sort key: ROT rows first, oldest idle first, then what came
    back from W (#1522), then the rest."""
    row = row if isinstance(row, dict) else {}
    rot = row.get("_rot")
    return (0, rot.get("rank", 0)) if isinstance(rot, dict) else (1, 0) if row.get("_back") else (2, 0)


def asked_back(rows):
    """What `--list` prints under its legend when a wait came back: the questions (#1522)."""
    from gates.opswait import QUESTIONS
    return "\n# [back from W]: " + QUESTIONS if any(r.get("_back") for r in rows.values()) else ""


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


def _ref_chunk(slug, gh_fn, refs, budget):
    """States of `refs`, bisecting a failed call (one NOT_FOUND `#N` fails the
    whole call: the footer's gh_fn returns "" on a non-zero exit) until the bad
    ref is alone (-> MISSING) or the call budget is spent (-> absent)."""
    if budget[0] <= 0:
        return {}
    budget[0] -= 1
    repo = _query(gh_fn, slug, ["r%d:issueOrPullRequest(number:%d){__typename "
                                "... on Issue{state} ... on PullRequest{state}}" % (r, r)
                                for r in refs], "ticket-facts-rot-refs")
    if repo is not None:
        return {r: repo["r%d" % r]["state"] if isinstance(repo.get("r%d" % r), dict)
                and isinstance(repo["r%d" % r].get("state"), str) else MISSING for r in refs}
    if len(refs) == 1:
        return {refs[0]: MISSING}
    half = len(refs) // 2
    return {**_ref_chunk(slug, gh_fn, refs[:half], budget),
            **_ref_chunk(slug, gh_fn, refs[half:], budget)}


def read_ref_states(slug, gh_fn, refs):
    """{ref: STATE or MISSING} for the cited refs, {} when none is cited, None
    when unknown (every ref failed: a gh / network error, or too many refs).
    A ref left out (bisection budget spent) is unknown for its line."""
    refs = sorted({int(r) for r in refs})
    if not refs:
        return {}
    if len(refs) > REF_MAX:
        return None
    import sys
    states = _ref_chunk(slug, gh_fn, refs, [REF_CALLS_MAX])
    if not states or all(v == MISSING for v in states.values()):
        sys.stderr.write("ticket-rot: ref states unreadable (%d cited #N): link rows "
                         "claim no rot\n" % len(refs))
        return None
    bad = sorted(r for r, v in states.items() if v == MISSING) + sorted(set(refs) - set(states))
    if bad:
        sys.stderr.write("ticket-rot: %d cited #N unreadable or missing: %s\n" % (
            len(bad), " ".join("#%d" % r for r in bad[:10])))
    return states


def read_detail(slug, gh_fn, bodies):
    """{number: {"edited", "hash", "open", "ref_closed", "linked"[, "unknown"]}}
    for the open-work rows `bodies` ({number: body}), or None (unknown)."""
    numbers = sorted(int(n) for n in bodies or ())
    if not numbers:
        return {}
    if len(numbers) > ROW_MAX:
        return None
    repo = _query(gh_fn, slug, ["i%d:issue(number:%d){createdAt lastEditedAt}" % (n, n)
                                for n in numbers], "ticket-facts-rot")
    if repo is None:
        return None
    refs = {r for n in numbers for line in open_lines(bodies[n]) for r in line_refs(line)
            if r != n}
    states = read_ref_states(slug, gh_fn, refs)
    out = {}
    for n in numbers:
        node = repo.get("i%d" % n)
        edited = _epoch((node or {}).get("lastEditedAt")) or _epoch((node or {}).get("createdAt"))
        if edited is None:
            return None
        out[n] = dict(line_counts(bodies[n], states, own=n), edited=edited,
                      hash=lines_hash(bodies[n]))
    return out


def carry(clock_map, detail):
    """`detail` with `since` = when its open-line set last changed: the
    clock's `since` while the hash is the same, else the body's last edit (a
    changed set was changed by an edit, at the latest that one)."""
    if detail is None:
        return None
    clock_map = clock_map if isinstance(clock_map, dict) else {}
    out = {}
    for n, entry in detail.items():
        old = clock_map.get(str(n)) or clock_map.get(n)
        since = old.get("since") if isinstance(old, dict) else None
        keep = (isinstance(old, dict) and old.get("hash") == entry.get("hash")
                and isinstance(since, (int, float)) and not isinstance(since, bool))
        out[n] = dict(entry, since=since if keep else entry["edited"])
    return out


def clock(clock_map, detail, now):
    """The next `rot_clock` cache map {"n": {hash, since, seen}}: rows read in
    `detail` (already `carry`-ed) are updated, every other entry is KEPT (a
    failed or empty refresh must not restart the clock), pruned only once
    unseen for CLOCK_KEEP_S."""
    out = {}
    for key, entry in (clock_map if isinstance(clock_map, dict) else {}).items():
        seen = entry.get("seen") if isinstance(entry, dict) else None
        if isinstance(seen, (int, float)) and now - seen <= CLOCK_KEEP_S:
            out[str(key)] = entry
    for n, entry in (detail or {}).items():
        out[str(n)] = {"hash": entry.get("hash"), "since": entry.get("since"), "seen": now}
    return out


def rot_of(detail, open_work, now, live=None, reopened=()):
    """The ROT rows: {number: entry + "days"} (see the module docstring).
    `live` = the rows whose DEPLOYED/RELEASED state survived the unknown
    vetoes (None = every open-work row)."""
    out = {}
    for n, entry in (detail or {}).items():
        if (not isinstance(entry, dict) or n not in (open_work or {}) or entry.get("unknown")
                or (live is not None and n not in live) or n in set(reopened or ())):
            continue
        since = entry.get("since")
        if not isinstance(since, (int, float)) or isinstance(since, bool):
            continue
        idle = now - since
        if idle > ROT_IDLE_S and (entry.get("open") or 0) + (entry.get("ref_closed") or 0) > 0:
            out[n] = dict(entry, days=int(idle // 86400))
    return out


def describe(entry):
    """The `--explain` reason tail of a rot row."""
    return ("open lines unchanged for %d d: %d open, %d citing a closed ref (a check); "
            "`close-released --rot` lists them (#1435)"
            % (entry.get("days", 0), entry.get("open", 0), entry.get("ref_closed", 0)))


def nudge_clause(cache):
    """The Job 20 ROT clause from the footer cache entry, or None."""
    n = (cache or {}).get("rot")
    nums = [x for x in ((cache or {}).get("rot_numbers") or []) if isinstance(x, int)]
    if not isinstance(n, int) or isinstance(n, bool) or n <= 0 or not nums:
        return None
    # short (~170 chars): it must fit beside the worst-case Job 20 core (#1197)
    return ("ROT %d #1435 (%s): DNES PRED novou prácou `airuleset.py close-released --rot`; "
            "riadok: sprav/odškrtni s dôkazom/gk-request/U/W/`- [ ] #N`."
            % (n, " ".join("#%d" % x for x in nums[:3])))


def worksheet_lines(numbers, rot, bodies, titles, states):
    """The `close-released --rot` worksheet, oldest rot first."""
    out = ["# ROT worksheet (#1435): the fix is live, these open lines have not "
           "changed for > 2 days (a comment does not count). Give EVERY line one:"]
    out += ["#   %d. %s" % (i, d) for i, d in enumerate(DISPOSITIONS, 1)]
    hints = {"ref-closed": "cited ref is closed: tick ONLY if it is this line's proof",
             "linked": "linked to an open ticket: it carries the work",
             "unknown": "ref states unreadable", "open": "give it a disposition"}
    for n in numbers:
        out.append("#%d (%d d unchanged) %s" % (
            n, (rot.get(n) or {}).get("days", 0), titles.get(n, "")))
        for line in open_lines(bodies.get(n, "")):
            kind = line_kind(line, states, own=n)
            out.append("  [%s] %s  — %s" % (kind, line.strip(), hints[kind]))
    return out


def rot_numbers_for(root, home=None):
    """The ROT rows of I for the repo at `root`, oldest first: the union of
    every fresh footer entry whose `root` is it (the footer cache is keyed by
    the SESSION cwd, which can be a parent or a subdir of the repo)."""
    import statusbar
    seen, found = [], False
    for path in sorted(statusbar.cache_dir(home).glob("*.json")):
        entry = statusbar._load(path)
        if not isinstance(entry, dict) or entry.get("root") != statusbar.ticket_home(root):
            continue
        stamp = entry.get("ts")
        if not isinstance(stamp, (int, float)) or time.time() - stamp > FOOTER_MAX_AGE_S:
            continue
        found = True
        seen += [x for x in entry.get("rot_numbers") or [] if isinstance(x, int) and x not in seen]
    return seen if found else None   # None: no fresh footer entry for this root


def worksheet(root, slug, gh_fn):
    """Read the repo's rot rows + their bodies (on demand) -> worksheet lines."""
    import cli_ticket_facts
    facts = cli_ticket_facts.load(root)
    numbers, head = rot_numbers_for(root), []
    if numbers is None:   # no fresh footer entry: every live rot row, any bucket
        numbers = sorted(facts.rot, key=lambda n: facts.rot[n]["since"])
        head = ["# no fresh footer entry for this repo: listing every live rot row "
                "(also U / W / gk ones); `tickets-status --refresh` gives the I set"]
    if not numbers:
        return head + ["close-released --rot: no rot rows"]
    repo = _query(gh_fn, slug, ["i%d:issue(number:%d){title body}" % (n, n)
                                for n in numbers[:ROW_MAX]], "ticket-rot-worksheet")
    if repo is None:
        return head + ["# the ticket bodies could not be read (gh): rows " +
                       " ".join("#%d" % n for n in numbers)]
    bodies = {n: (repo.get("i%d" % n) or {}).get("body") or "" for n in numbers}
    titles = {n: (repo.get("i%d" % n) or {}).get("title") or "" for n in numbers}
    refs = {r for n in numbers for line in open_lines(bodies[n]) for r in line_refs(line) if r != n}
    return head + worksheet_lines(numbers, facts.rot, bodies, titles,
                                  read_ref_states(slug, gh_fn, refs))
