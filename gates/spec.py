"""gates.spec -- spec-anchoring core (#1106, owner directive 21.9.2026).

On david1-4 the developer writes a detailed initial plan/spec, tickets are cut
from it, and over weeks the stream drifts -- re-asks questions the spec settled,
implements behaviour the plan excluded -- because no gate ever reads the spec
again. This module is the ONE hermetic home for the durable link ticket -> spec
section, enforced at four existing gates (filing / design / review / question)
plus a per-cycle reconciliation line. The spec ticket stays the truth; a
deviation has exactly one path (owner decision -> `spec-change`).

Every classifier here is a SHAPE check (bilingual token families), the same
contract as gates/design/classifiers.py -- never a proof of correctness. STDLIB
ONLY at import; gates.navody is imported lazily inside the stream reader.
"""
import json
import os
import re
import time
import unicodedata

# --------------------------------------------------------------------------- #
# Markdown structure helpers -- fence-aware header/line iteration (#1106 review
# R1#1/#6, R2#5/#6). A `#`-comment inside a ``` code fence is NOT a header, and a
# `Spec:` line inside a fence is NOT a real anchor -- so every structural scan
# skips fenced regions, and header-finding tracks the ATX level so a sub-header
# (`### Sub`) inside a section is never mistaken for the section's boundary.
# --------------------------------------------------------------------------- #
_FENCE_RE = re.compile(r'^[ \t]*```')
_ATX_HEADER_RE = re.compile(r'^(#{1,6})[ \t]+\S')


def iter_headers(text):
    """Yield `(start_offset, end_of_line_offset, level)` for each ATX header
    line (`#{1,6} <text>`, a space REQUIRED after the hashes) that sits OUTSIDE a
    ``` code fence. `level` is the number of leading `#`. The required space is
    the single header definition shared by every consumer, so a no-space `##§2`
    or a `#`-comment is consistently NOT a header (a filer using the design's
    `## §N` template is unaffected)."""
    fence = False
    offset = 0
    for raw in (text or "").splitlines(keepends=True):
        line = raw.rstrip("\n")
        if _FENCE_RE.match(line):
            fence = not fence
        elif not fence:
            m = _ATX_HEADER_RE.match(line)
            if m:
                yield offset, offset + len(line), len(m.group(1))
        offset += len(raw)


def _iter_content_lines(text):
    """Yield each line of `text` that is OUTSIDE a ``` code fence (fence marker
    lines themselves excluded)."""
    fence = False
    for raw in (text or "").splitlines():
        if _FENCE_RE.match(raw):
            fence = not fence
            continue
        if not fence:
            yield raw


# --------------------------------------------------------------------------- #
# Parsing -- the `Spec:` line on a ticket body
# --------------------------------------------------------------------------- #
# An optional leading bullet is tolerated (R2#6: `- Spec: #N §x` must parse for
# parity with the search-anywhere design tokens -- the filing gate is a hard
# PreToolUse block). Per-LINE (no MULTILINE): the caller feeds only lines
# outside code fences (R1#6).
_SPEC_LINE_RE = re.compile(
    r'^[ \t]*(?:[-*][ \t]+)?Spec[ \t]*:[ \t]*(.+?)[ \t]*$', re.IGNORECASE)
# a `#N` optionally followed by a section token (`§2`, `§ 2`, `s2`, `section 2`).
_SPEC_REF_TOKEN_RE = re.compile(
    r'#(\d+)(?:[ \t]+(§[ \t]*\d+|§\S+|s\d+|section[ \t]+\d+))?', re.IGNORECASE)
_SPEC_NONE_RE = re.compile(r'^\s*none\b', re.IGNORECASE)


def _norm_section(tok):
    return re.sub(r'[ \t]+', '', tok) if tok else ""


def parse_spec_line(body):
    """The `Spec:` line's meaning, or None.

    Returns:
      ("ref", [(number:int, section:str), ...]) -- a real spec reference;
      ("none", reason:str)                      -- `Spec: none -- <why>`;
      None                                      -- no `Spec:` line (or a
          malformed one with neither `#N` nor `none` -- the fail-safe
          "missing spec" direction for the filing gate).

    A `Spec:` line inside a ``` code fence is IGNORED (R1#6): only the first
    real, non-fenced `Spec:` line counts."""
    val = None
    for line in _iter_content_lines(body):
        m = _SPEC_LINE_RE.match(line)
        if m:
            val = (m.group(1) or "").strip()
            break
    if val is None:
        return None
    if _SPEC_NONE_RE.match(val):
        reason = re.sub(r'^\s*none\s*[—–:-]*\s*', '', val, flags=re.IGNORECASE)
        return ("none", reason.strip())
    refs = []
    for rm in _SPEC_REF_TOKEN_RE.finditer(val):
        refs.append((int(rm.group(1)), _norm_section(rm.group(2))))
    if refs:
        return ("ref", refs)
    return None


def ticket_has_spec(body):
    """True iff the ticket carries a REAL `Spec: #N ...` reference (not
    `Spec: none`, not a missing line)."""
    parsed = parse_spec_line(body)
    return bool(parsed and parsed[0] == "ref")


def spec_refs(body):
    """The [(number, section), ...] the ticket's `Spec:` line names, or []."""
    parsed = parse_spec_line(body)
    return list(parsed[1]) if (parsed and parsed[0] == "ref") else []


# --------------------------------------------------------------------------- #
# Stream fact reader -- `specs: #N, #M` in .claude/streams/<stream>.md
# (the same per-stream fact file #1073 uses for `navody_url:`).
# --------------------------------------------------------------------------- #
_SPECS_FACT_RE = re.compile(r'(?im)^[ \t]*specs[ \t]*:[ \t]*(.+?)[ \t]*$')


def specs_for_stream(cwd, stream, *, read_text=None):
    """The list[int] of open spec ticket numbers the stream's
    `.claude/streams/<stream>.md` `specs:` fact names, or [] (no stream, no
    fact, unreadable file). `read_text(path) -> str|None` is injected in
    tests -- reuses gates.navody's fact-file reader (the #1073 pattern)."""
    if not stream:
        return []
    from gates import navody
    text = navody._read_stream_file(cwd, stream, read_text=read_text)
    if not text:
        return []
    m = _SPECS_FACT_RE.search(text)
    if not m:
        return []
    return [int(x) for x in re.findall(r'#(\d+)', m.group(1))]


# --------------------------------------------------------------------------- #
# (a) FILING GATE -- a stream ticket while its stream has an open spec must
# carry a `Spec:` line (the Scope-gate shape).
# --------------------------------------------------------------------------- #
def filing_spec_block_reason(stream_labels, body, cwd, *, read_text=None):
    """A BLOCK-reason string, or None. BLOCK when the filing carries a
    `stream:<x>` label whose stream has an open `spec` ticket (per its
    `specs:` fact) AND the body carries no valid `Spec:` line. `Spec: #N §x`
    OR `Spec: none -- <why>` satisfies it; no `specs:` fact / no stream label
    -> None (unaffected)."""
    if not stream_labels:
        return None
    open_specs = []
    for lb in stream_labels:
        lb = (lb or "").strip().lower()
        if not lb.startswith("stream:"):
            continue
        stream = lb.split(":", 1)[1]
        open_specs.extend(specs_for_stream(cwd, stream, read_text=read_text))
    open_specs = sorted(set(open_specs))
    if not open_specs:
        return None
    if parse_spec_line(body) is not None:
        return None
    names = ", ".join("#%d" % n for n in open_specs)
    return ("spec-anchor-missing (this stream has an open spec ticket: %s -- "
            "add a `Spec: #N §x` line naming the section this ticket "
            "implements, or `Spec: none -- <why>` if it belongs to no "
            "initiative)" % names)


# --------------------------------------------------------------------------- #
# (b) DESIGN GATE -- a `Spec:` ticket's design must cite the spec section.
# --------------------------------------------------------------------------- #
_SPEC_REF_DESIGN_RE = re.compile(r'Spec-ref[ \t]*:[ \t]*#\d+', re.IGNORECASE)
_SPEC_CONFORM_RE = re.compile(r'Spec-conform[ \t]*:[ \t]*yes', re.IGNORECASE)
_SPEC_DEVIATION_RE = re.compile(r'Spec-deviation[ \t]*:[ \t]*\S', re.IGNORECASE)
_NEEDS_DECISION_RE = re.compile(r'needs-decision', re.IGNORECASE)


def classify_spec_design(design_body, ticket_body):
    """(ok, reason) -- when the TICKET carries a `Spec:` ref, the DESIGN comment
    must carry `Spec-ref: #N` AND either `Spec-conform: yes` or
    `Spec-deviation: <what differs and why>`; a deviation additionally requires
    a `needs-decision` question to the owner in the SAME comment (a deviation is
    never silently implemented). No spec on the ticket -> unchanged (pass)."""
    if not ticket_has_spec(ticket_body):
        return True, "no spec on ticket"
    text = design_body or ""
    if not _SPEC_REF_DESIGN_RE.search(text):
        return (False, "missing Spec-ref: (a Spec: ticket's design must cite "
                "the section it implements, e.g. `Spec-ref: #N §x`)")
    conform = _SPEC_CONFORM_RE.search(text)
    deviation = _SPEC_DEVIATION_RE.search(text)
    if not (conform or deviation):
        return (False, "missing Spec-conform: yes / Spec-deviation: <what "
                "differs and why> (the design must state whether it conforms "
                "to the spec section or deviates)")
    # A `Spec-deviation:` ALWAYS demands a needs-decision question -- even when
    # the comment also (contradictorily) carries `Spec-conform: yes` (R1#7): a
    # deviation is decided (owner -> spec-change), never silently implemented.
    if deviation and not _NEEDS_DECISION_RE.search(text):
        return (False, "Spec-deviation: requires a needs-decision question to "
                "the owner in the same comment -- a deviation is decided (owner "
                "-> spec-change), never silently implemented")
    return True, "ok"


# --------------------------------------------------------------------------- #
# (c) REVIEW GATE -- a `Spec:` ticket's review/RFR must carry `Spec-check:`.
# --------------------------------------------------------------------------- #
_SPEC_CHECK_RE = re.compile(
    r'Spec-check[ \t]*:[ \t]*§?[ \t]*\S+[ \t]*[—–-][ \t]*'
    r'(conform|deviation)', re.IGNORECASE)


def classify_spec_check(review_body):
    """(ok, reason) -- does `review_body` carry a `Spec-check: §x -- conform |
    deviation <ref>` line? The review lens for a `Spec:`-bearing ticket."""
    if _SPEC_CHECK_RE.search(review_body or ""):
        return True, "ok"
    return (False, "missing Spec-check: §x -- conform | deviation <ref> "
            "(a Spec: ticket's review must state whether the diff conforms to "
            "the spec section)")


# --------------------------------------------------------------------------- #
# (d) QUESTION GATE -- settled questions are never re-asked (Check 10).
# --------------------------------------------------------------------------- #
# The `$` anchor is DROPPED (R1#2/R2 review): a decorated header
# `## Settled questions (round 2)` must still be found. `\b` keeps it from
# matching `Settled questionsss`. The `#` count is captured for level-aware
# boundary detection.
_SETTLED_HEADER_RE = re.compile(
    r'(?im)^[ \t]*(#{1,6})[ \t]*Settled[ \t]+questions\b')
_SETTLED_ITEM_RE = re.compile(
    r'(?im)^[ \t]*[-*][ \t]*Q[ \t]*:[ \t]*(.+?)[ \t]*'
    r'(?:→|->)[ \t]*A[ \t]*:[ \t]*(.+?)[ \t]*$')

# Content-token stop-words (casefolded). Deliberately small: the overlap check
# is against the SETTLED question's tokens, so a few connectors dropped keeps a
# re-ask matching while a genuinely different question does not.
_STOP_WORDS = frozenset((
    "a an the this that these those and or but if then so to of in on at by for "
    "from with as is are was were be been being do does did done how what which "
    "who whom whose when where why we you i it its our your my me us they them "
    "he she his her can could should would will shall may might must not no yes "
    "have has had need needs want wants make makes get gets go goes about into "
    "again more most some any all each per via").split())


def content_tokens(text):
    """The casefolded, DIACRITIC-FOLDED content-token SET of `text` -- split on
    non-alphanumeric (Latin-1 supplement / extended kept), stop-words + single
    chars removed.

    #1106 live-read (montalu1 v0.1.378): Slovak owners/streams type the SAME
    question with and without diacritics (`tlač` vs `tlac`, `má` vs `ma`), so a
    diacritic-only re-ask dropped shared tokens below the 0.6 threshold and Check
    10 missed it. NFD-decompose then drop combining marks so `tlač`/`tlac` and
    `má`/`ma` collapse to ONE token; both the asked question and the settled
    entry go through here, so both sides fold identically."""
    folded = unicodedata.normalize("NFD", text or "")
    folded = "".join(ch for ch in folded if not unicodedata.combining(ch))
    raw = re.split(r'[^0-9a-zÀ-ɏ]+', folded.casefold())
    return {t for t in raw if len(t) > 1 and t not in _STOP_WORDS}


def parse_settled_questions(spec_body, spec_number=None):
    """The [{q, a, spec}] entries under the spec body's `## Settled questions`
    section (`- Q: ... -> A: ... (date)`), or []. The section runs from its
    header to the next `#`-header (or EOF)."""
    text = spec_body or ""
    m = _SETTLED_HEADER_RE.search(text)
    if not m:
        return []
    hdr_level = len(m.group(1))
    start = m.end()
    # The section ends at the next ATX header (OUTSIDE a code fence) whose level
    # is <= the Settled-questions header's own level -- so a `### Sub` inside the
    # section, or a `#`-comment in a fenced code block, never truncates it
    # (R1#2: a `#`-comment in a code block was dropping later settled Qs).
    end = len(text)
    for hstart, _hend, level in iter_headers(text):
        if hstart >= start and level <= hdr_level:
            end = hstart
            break
    section = text[start:end]
    entries = []
    for im in _SETTLED_ITEM_RE.finditer(section):
        entries.append({"q": im.group(1).strip(),
                        "a": im.group(2).strip(),
                        "spec": spec_number})
    return entries


_SETTLED_MIN_TOKENS = 4
_SETTLED_MIN_SHARED = 3


def settled_conflict(question_text, entries, *, threshold=0.6):
    """The FIRST settled entry whose question shares >= `threshold` of its
    content tokens with `question_text`, or None. Overlap is measured against
    the SETTLED question's tokens (the focused set), so a briefing/options
    preamble in the asked block never dilutes it.

    A short settled question over-matches (R1#3/R2#4: a 3-token settled entry
    re-using common domain nouns wrongly BLOCKED a genuinely-new question at
    2/3=0.67), so an entry needs >= `_SETTLED_MIN_TOKENS` content tokens AND the
    match needs >= `_SETTLED_MIN_SHARED` shared tokens IN ADDITION to the ratio
    -- the two floors together make a false block require a real, substantial
    overlap, while a near-verbatim re-ask of a full question still clears them."""
    block = content_tokens(question_text)
    if not block:
        return None
    for e in entries or []:
        q = content_tokens(e.get("q", ""))
        if len(q) < _SETTLED_MIN_TOKENS:
            continue
        shared = len(q & block)
        if shared >= _SETTLED_MIN_SHARED and shared / len(q) >= threshold:
            return e
    return None


def settled_cache_path(slug, *, home=None):
    """`~/.claude/spec-settled/<slug>.json` -- the per-repo settled-questions
    cache, refreshed off the tickets-status refresh path (no gh on the Stop
    hook path)."""
    base = home or os.path.expanduser("~")
    return os.path.join(base, ".claude", "spec-settled", "%s.json" % slug)


def build_settled_cache(specs):
    """The cache dict written per repo: {ts, specs:[N...], entries:[{q,a,spec}]}.
    `specs` is a list of {"number": N, "body": <spec ticket body>}."""
    entries = []
    numbers = []
    for s in specs or []:
        n = s.get("number")
        numbers.append(n)
        entries.extend(parse_settled_questions(s.get("body", ""),
                                               spec_number=n))
    return {"ts": int(time.time()), "specs": numbers, "entries": entries}


def _load_cache(slug, home=None):
    try:
        with open(settled_cache_path(slug, home=home), encoding="utf-8") as fh:
            d = json.load(fh)
        return d if isinstance(d, dict) else None
    except (OSError, ValueError):
        return None


def check_question_against_cache(block_text, slug, *, home=None, load_cache=None):
    """(block: bool, reason: str|None) for the Stop-hook Check 10. FAIL-OPEN:
    cache absent / unreadable / no conflict -> (False, None). A conflict ->
    (True, "žuž rozhodnuté v spec #N: ...") quoting the settled
    answer. `load_cache()` is injected in tests."""
    try:
        cache = load_cache() if load_cache else _load_cache(slug, home)
    except Exception:
        return False, None
    if not cache:
        return False, None
    hit = settled_conflict(block_text, cache.get("entries") or [])
    if not hit:
        return False, None
    n = hit.get("spec")
    ref = ("#%d" % n) if isinstance(n, int) else "the spec"
    reason = ("už rozhodnuté v spec %s: „%s“ → %s. "
              "Neopakuj už zodpovedanú otázku (footer U N ju "
              "nenesie -- rozhodnutie žije v spec tikete). Ak je to naozaj "
              "NOVÁ otázka, sformuluj ju tak, aby sa netýkala "
              "rozhodnutej odpovede (#1106)." % (ref, hit.get("q", ""),
                                                 hit.get("a", "")))
    return True, reason


# --------------------------------------------------------------------------- #
# (f) RECONCILIATION -- the partition-audit nudge clause (#1137 dropped the
# report's `Spec-status` line and with it its renderer).
# --------------------------------------------------------------------------- #
def spec_partition_audit_clause(spec_open, missing_count, *, max_chars=700):
    """The OPTIONAL partition-audit nudge clause, or None. Fires only when there
    IS an open `spec` ticket AND >= 1 open stream ticket carries no `Spec:`
    reference. Hard-capped at `max_chars`."""
    if not spec_open or not missing_count:
        return None
    names = ", ".join("#%d" % n for n in spec_open)
    clause = ("SPEC-ANCHOR %d (#1106 -- %d otvorených stream tiketov bez "
              "`Spec:` pri otvorenom spec %s: dopln `Spec: #N §x` alebo "
              "`Spec: none -- <why>`)." % (missing_count, missing_count, names))
    if len(clause) > max_chars:
        clause = clause[:max_chars - 1].rstrip() + "…"
    return clause


# --------------------------------------------------------------------------- #
# (g) ACCEPTANCE GATE (#1250) -- a client acceptance question waits for a
# current, passing `Spec-trace:` on its ticket. The grammar is odoo-erp's
# (`scripts/handoff_gate/checks_spec_trace.py`, contract §"Spec-trace (#9249)"),
# the ROWS half only: the shape notes (sources line, evidence cell) stay that
# hand-off check's job. Each line keeps its raw leading indent and has every
# later space/tab run collapsed before any regex, and the indent-reading
# patterns use one `[ \t]*` run each, so no pattern below backtracks on a long
# space run (review: the original's `^[ \t]*…[ \t]*` took 20 s on ten 10 k-space
# lines).
# --------------------------------------------------------------------------- #
_TR_FENCE_RE = re.compile(r"^[ \t]*(?:```|~~~)")
_TR_LIST = r"(?:(?:[-*]|\d+[.)]) )?"
_TR_BLOCK_RE = re.compile(
    r"^" + _TR_LIST + r"(#{1,6})? ?\**Spec-trace(?![\w-])"
    r"(?: ?\([^)\n]*\))?\** ?(:)?\** ?(.*)$", re.IGNORECASE)
_TR_SOURCES_RE = re.compile(
    r"^" + _TR_LIST + r"\**(?:Zdroje|Zdroj|Sources|Source)\** ?:", re.IGNORECASE)
_TR_ITEM_RE = re.compile(r"^([ \t]*)(?:[-*]|\d+[.)]) ")
_TR_FIELD_RE = re.compile(r"^\**[A-Za-z][\w-]*\** ?:(?!//)")
_TR_HEADING_RE = re.compile(r"^[ \t]*#{1,6} ")
_TR_NA_RE = re.compile(
    r"^[`*]*(?:n/a|n\.a\.|(?-i:NA))[`*]*(?![\w/]) ?(?:[-—–:] ?)?(.*)$",
    re.IGNORECASE)
_TR_SEP_RE = re.compile(r"^[ |:\-]+$")
_TR_RESULT_HDR_RE = re.compile(r"(?i)^[*`_ ]*(?:výsledok|vysledok|result|stav|status)\b")
_TR_EVID_HDR_RE = re.compile(r"(?i)^[*`_ ]*(?:dôkaz|dokaz|evidence)\b")
_TR_REQ_HDR_RE = re.compile(
    r"(?i)^[*`_ ]*(?:požiadavka|poziadavka|requirement|citát|citat|quote)\b")
_TR_MARK = r"[*`_ ]*(?:[✅❌➖⏭]️? ?)?"
_TR_RESULT_RE = re.compile(r"^" + _TR_MARK + r"(PASS|FAIL|OUT)(?![\w-])", re.IGNORECASE)
_TR_RESULT_WHOLE_RE = re.compile(
    r"^" + _TR_MARK + r"(PASS|FAIL|OUT)(?![\w-])[*`_]*(?: ?[✅❌➖⏭]️?)?"
    r"(?: ?(?:#\d+\b.*|[(—–:,/→-].*))? ?$")
_TR_TICKET_RE = re.compile(r"(?<![\w/&])#\d+\b")
_TR_CROSS_REF_RE = re.compile(r"(?<![\w./-])[\w.-]+/[\w.-]+#\d+\b")
_TR_MIN_REASON = 10
_TR_WS_RE = re.compile(r"[ \t]+")


def _trace_lines(text):
    """Lines outside ``` / ~~~ fences: the raw leading indent kept (list
    nesting depth), every later space/tab run collapsed to one space."""
    fence = False
    for raw in (text or "").splitlines():
        body = raw.lstrip(" \t")
        line = raw[:len(raw) - len(body)] + _TR_WS_RE.sub(" ", body)
        if _TR_FENCE_RE.match(line):
            fence = not fence
            continue
        if not fence:
            yield line


def _cells(row):
    return [c.strip() for c in row.strip().strip("|").split("|")]


def _captions_at(lines, nb, k):
    """The first two non-blank lines from `k` (via the `nb` next-non-blank
    table) open a table whose header names a requirement, a result AND an
    evidence column (odoo-erp `_next_starts_trace_table`)."""
    i1 = nb[k] if k < len(nb) else None
    i2 = nb[i1 + 1] if i1 is not None else None
    if i2 is None:
        return False
    a, b = lines[i1].strip(), lines[i2].strip()
    if not a.startswith("|") or not _TR_SEP_RE.match(b):
        return False
    cells = _cells(a)
    return (any(_TR_REQ_HDR_RE.match(c) for c in cells)
            and any(_TR_RESULT_HDR_RE.match(c) for c in cells)
            and any(_TR_EVID_HDR_RE.match(c) for c in cells))


def _trace_block(text):
    """`(inline, body_lines)` of the block odoo-erp's `_block` picks (the first
    n/a or table-bearing one, else the first), or None.

    As in the original, a block's body runs to the first heading or non-sources
    top-level `Field:` line that does not caption a trace table (a list-item
    block also ends at a blank line or a sibling item); a later block start does
    NOT end it, so chained `**Spec-trace (A):**` / `(B)` bodies join. Linear: the
    non-list end and the next table line are precomputed from the end; list
    blocks share one whole-comment scan budget."""
    lines = list(_trace_lines(text))
    n = len(lines)
    nb = [None] * (n + 1)          # next non-blank index >= k
    term = [n] * (n + 1)           # first non-list body terminator >= k
    pipe = [n] * (n + 1)           # next table line >= k
    for k in range(n - 1, -1, -1):
        nb[k] = k if lines[k].strip() else nb[k + 1]
    for k in range(n - 1, -1, -1):
        ln = lines[k]
        pipe[k] = k if ln.strip().startswith("|") else pipe[k + 1]
        ends = _TR_HEADING_RE.match(ln) or (
            _TR_FIELD_RE.match(ln) and not _TR_SOURCES_RE.match(ln)
            and not _captions_at(lines, nb, k + 1))
        term[k] = k if ends else term[k + 1]
    budget = 20 * n + 1000
    first = None
    for i in range(n):
        if "spec-trace" not in lines[i].lower():
            continue
        m = _TR_BLOCK_RE.match(lines[i].lstrip(" \t"))
        if not m or not (m.group(1) or m.group(2)):
            continue
        stop = term[i + 1]
        item = None if m.group(1) else _TR_ITEM_RE.match(lines[i])
        if item is not None:
            j = i + 1
            while j < stop and budget > 0:
                budget -= 1
                sib = _TR_ITEM_RE.match(lines[j])
                if not lines[j].strip() or (sib and len(sib.group(1)) <= len(item.group(1))):
                    stop = j
                    break
                j += 1
            # a spent budget keeps the non-list end (the body only grows, so a
            # later table is never hidden; only pathological nesting gets here)
        inline = m.group(3).strip()
        if _TR_NA_RE.match(inline) or pipe[i + 1] < stop:
            return inline, lines[i + 1:stop]
        if first is None:
            first = (inline, lines[i + 1:stop])
    return first


def _row_result(cells, col):
    """PASS / FAIL / OUT of one data row (an OUT naming no `#N` or
    `owner/repo#N` follow-up reads FAIL, as odoo-erp's FAIL-ROW note does)."""
    at = None
    if col is not None:
        m = _TR_RESULT_RE.match(cells[col] if col < len(cells) else "")
        res, at = (m.group(1).upper(), col) if m else (None, None)
    else:
        res = None
        for j, cell in enumerate(cells[1:], start=1):
            m = _TR_RESULT_WHOLE_RE.match(cell)
            if m:
                res, at = m.group(1).upper(), j
                break
    if res == "OUT":
        tail = " | ".join(cells[at:])
        if not (_TR_TICKET_RE.search(tail) or _TR_CROSS_REF_RE.search(tail)):
            return "FAIL"
    return res


def _trace_results(lines):
    """PASS/FAIL/OUT per data row of every table in `lines`. As odoo-erp `_rows`
    does, the result column is the first header cell (of any header row of the
    table) naming it, applied to every data row of that table."""
    results = []
    tables, cur = [], []
    for ln in lines:
        if ln.strip().startswith("|"):
            cur.append(ln.strip())
        elif cur:
            tables.append(cur)
            cur = []
    if cur:
        tables.append(cur)
    for table in tables:
        col, data = None, []
        for i, row in enumerate(table):
            if _TR_SEP_RE.match(row):
                continue
            cells = _cells(row)
            if i + 1 < len(table) and _TR_SEP_RE.match(table[i + 1]):
                if col is None:
                    col = next((j for j, c in enumerate(cells)
                                if _TR_RESULT_HDR_RE.match(c)), None)
                continue
            data.append(cells)
        for cells in data:
            res = _row_result(cells, col)
            if res:
                results.append(res)
    return results


def spec_trace_rows(body):
    """`("na", reason)`, `("rows", [PASS|FAIL|OUT, ...])` or None (no
    line-anchored `Spec-trace:` block outside a fence)."""
    found = _trace_block(body or "")
    if found is None:
        return None
    inline, lines = found
    na = _TR_NA_RE.match(inline)
    if na:
        return "na", na.group(1).strip()
    return "rows", _trace_results(lines)


def _iso_epoch(value):
    import datetime
    try:
        return datetime.datetime.strptime(
            (value or "").replace("Z", "+0000"), "%Y-%m-%dT%H:%M:%S%z").timestamp()
    except (TypeError, ValueError):
        return None


# odoo-erp `scripts/handoff_gate/readiness_marker.py::is_readiness_comment`,
# verbatim rules (case-sensitive; a `> READY-FOR-REVIEW` quote is no hand-off).
_READY_MARKER_RE = re.compile(
    r"(?m)^[ \t\v\f\r]*([#*_-]+[ \t\v\f\r]*)?READY-FOR-REVIEW")
_READY_PHRASE_RE = re.compile(
    r"(?m)Ready for gatekeeper cross-fork review[.!]?[ \t\v\f\r]*$")
_GK_FIRST_LINE_RE = re.compile(r"^[ \t\v\f\r]*\*\*GATEKEEPER(?:[^-]|$)")
_GK_ACTION_FIRST_LINE_RE = re.compile(
    r"^[ \t\v\f\r]*([#*_-]+[ \t\v\f\r]*)?GATEKEEPER-ACTION:")
_POINTER_RE = re.compile(r"issuecomment-(\d+)")


def _is_rfr(body):
    body = body or ""
    first = body.split("\n", 1)[0]
    if _GK_FIRST_LINE_RE.match(first) or _GK_ACTION_FIRST_LINE_RE.match(first):
        return False
    return bool(_READY_MARKER_RE.search(body) or _READY_PHRASE_RE.search(body))


def _judge(parsed):
    kind, payload = parsed
    if kind == "na" and len(payload) < _TR_MIN_REASON:
        return "missing", "`Spec-trace: n/a` without a reason"
    if kind == "rows" and not payload:
        return "missing", "the `Spec-trace:` block has no PASS/FAIL/OUT row"
    if kind == "rows" and "FAIL" in payload:
        return "fail-row", ("%d FAIL row(s) (or OUT with no #N follow-up) in the "
                            "Spec-trace" % payload.count("FAIL"))
    return "ok", ""


TRACE_RULE_SINCE = 1797030000          # 12.12.2026: handover-compose.md asks for a trace


def trace_verdict(comments):
    """`(verdict, detail, comment_id)` -> read as `(verdict, detail)` too.

    Only READY-FOR-REVIEW comments count (a gk verdict quoting a trace line is
    no trace). The NEWEST RFR decides: its own block, or -- for a follow-up
    `Spec-trace: n/a — … issuecomment-<id>` pointer -- that earlier RFR's
    block (one hop). A newest RFR without a block while an older RFR has one
    is `stale` (the trace predates the last hand-off round); no block at all is
    `missing`. No RFR is `no-rfr`: nothing was delivered, so a question there is
    a clarification, not an acceptance."""
    rfrs = []
    for c in comments or []:
        c = c or {}
        ts = _iso_epoch(c.get("created_at"))
        if ts is not None and _is_rfr(c.get("body")):
            rfrs.append((ts, c))
    if not rfrs:
        return _Verdict("no-rfr", "no READY-FOR-REVIEW comment on the ticket", None)
    rfrs.sort(key=lambda x: x[0])
    newest = rfrs[-1][1]
    parsed = spec_trace_rows(newest.get("body"))
    cid = newest.get("id")
    if parsed and parsed[0] == "na":
        ids = _POINTER_RE.findall(parsed[1])
        target = next((c for i in ids for _ts, c in rfrs
                       if str(c.get("id")) == i), None)
        if target is not None and target is not newest:
            followed = spec_trace_rows(target.get("body"))
            if followed is not None:
                parsed, cid = followed, target.get("id")
    if parsed is None:
        if any(spec_trace_rows(c.get("body")) for _ts, c in rfrs[:-1]):
            return _Verdict("stale", "the newest READY-FOR-REVIEW carries no "
                            "Spec-trace (an older round's trace only)", cid)
        if rfrs[-1][0] < TRACE_RULE_SINCE:
            return _Verdict("before-rule", "delivered before the handover asked for a trace", cid)
        return _Verdict("missing", "no `Spec-trace:` block in the newest "
                        "READY-FOR-REVIEW", cid)
    verdict, detail = _judge(parsed)
    return _Verdict(verdict, detail, cid)


class _Verdict(tuple):
    """A `(verdict, detail)` pair that also carries `.comment_id`."""

    def __new__(cls, verdict, detail, comment_id):
        obj = super().__new__(cls, (verdict, detail))
        obj.comment_id = comment_id
        return obj


def _fold(text):
    t = unicodedata.normalize("NFD", text or "")
    return "".join(ch for ch in t if not unicodedata.combining(ch)).casefold()


# An acceptance word (diacritics folded) AND our own SIGNED draft quoted in the
# message: the owner's approval question for a client acceptance text quotes
# that text inline (#977) and every client message ends with the stream
# signature (#598/#641), which an incoming client quote never carries.
_ACCEPT_RE = re.compile(
    r"akceptac|akceptova[tť]\b|akceptuj|needs-acceptance|odovzdavac"
    r"|\bsedi\s+to\b|staci\s*👍|\bpotvrd|vyhovuj")
_QUOTED_SIG_RE = re.compile(
    r"(?m)^[ \t]*>[ \t]*(?:[-–—][ \t]*)?[*_]*(?:ZbynekAI|MarekAI)\b")
_BACKTICK_RE = re.compile(r"`[^`\n]*`")
_REF_RE = re.compile(r"(?<![\w&#])#(\d{2,6})\b")
_NOT_TICKET_WORD_RE = re.compile(r"(?i)\b(?:pr|prs|pull|request|pulls)\W{0,3}$")


def acceptance_word(text):
    """The acceptance stem that matched (diacritics folded), or None -- logged
    so the soak can split the verdicts by trigger word."""
    m = _ACCEPT_RE.search(_fold(text))
    return " ".join(m.group(0).split()) if m else None


def is_acceptance_question(text):
    """True when the message quotes our signed client draft (`> ZbynekAI N`)
    and carries an acceptance word (diacritics folded)."""
    return bool(_QUOTED_SIG_RE.search(text or "")
                and _ACCEPT_RE.search(_fold(text)))


def acceptance_refs(text, limit=3):
    """The first `limit` bare same-repo `#N` of `text` (no `owner/repo#N`, no
    URL fragment, no `PR #N` / `PRs #N` / `pull #N`, nothing inside
    backticks), in order, deduplicated."""
    clean = _BACKTICK_RE.sub(" ", text or "")
    out = []
    for m in _REF_RE.finditer(clean):
        if _NOT_TICKET_WORD_RE.search(clean[max(0, m.start() - 12):m.start()]):
            continue
        n = int(m.group(1))
        if n not in out:
            out.append(n)
        if len(out) >= limit:
            break
    return out
