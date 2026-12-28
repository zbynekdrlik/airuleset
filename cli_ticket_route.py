"""cli_ticket_route — the ONE route from fetched ticket rows to the counted
buckets (#1141 slice 3).

Before slice 3 each of the four counters (footer core + slice path,
`core-quals`, `slice-quals`) ran its own partition → role filter → M split →
gk count, so every new fact would have been implemented four times. Now each
calls one function here, and the buckets come from ONE `bucketize()`:

- `footer()` — `tickets-status --refresh` (the detached footer refresher):
  reads the machine facts (`cli_ticket_facts.refresh`, the one place that
  calls gh for them), then the fail-SAFE footer role filter, then bucketize.
- `quals()` — `core-quals` / `slice-quals`: the fail-CLOSED `--role` filter,
  the CACHED facts (`cli_ticket_facts.load`, zero gh), then bucketize.
- `record()` — the M / P / C count + number fields of the footer cache, and
  the `conflicts` fields (slice 4: counted, never a footer segment).

The role filter is a per-row PRE-filter on all paths (the footer and the
quals commands narrow every bucket the same way, #998/#1065).
"""

import dataclasses
import functools
import sys

import cli_ticket_facts
import cli_ticket_state as ts

ROLES = ("review", "infra", "quality")   # the --role windows (#998/#1074)


def footer(rows, root, slug, merged, own_stream=None, *, handed=None,
           role_filter=None, gh_fn=None):
    """The footer refresher's buckets and facts. The facts are read over the
    WHOLE row set (so the cache the quals commands read serves every role
    window of this repo), then `role_filter(rows) -> rows` narrows the rows.
    A facts failure is logged and read as "unknown" (the old buckets), and
    the cached facts are dropped so the quals commands read "unknown" too."""
    wait = [n for n, row in (rows or {}).items()   # #1298: W evidence rows
            if ts.plain_ops_wait(row, ts.Box(own_stream=own_stream))]
    try:
        facts = cli_ticket_facts.refresh(root, slug, rows, merged=merged,
                                         handed=handed, gh_fn=gh_fn,
                                         wait=wait, own_stream=own_stream)
    except Exception as e:  # noqa: BLE001 — never break the footer refresh
        sys.stderr.write("tickets-status: ticket facts skipped (%s)\n" % e)
        cli_ticket_facts.forget(root)
        facts = ts.TicketFacts(merged=frozenset(int(n) for n in merged or ()),
                               open_work={int(n): cli_ticket_facts.UNREAD for n in merged or ()},   # #1559
                               handed=dict(handed or {}))
    box = ts.Box(own_stream=own_stream,   # #1218: cover BEFORE the role filter
                 asked=asked_refs(root, question_cover(rows, own_stream, root)))
    if role_filter is not None:
        rows = role_filter(rows)
    buckets = ts.bucketize(rows, facts, box)
    mark_rows(buckets, facts)
    return buckets, facts


@functools.lru_cache(maxsize=8)
def repo_name(root):
    """The name of `root`'s repository in lower case, from the local `origin` (no network), or None."""
    import cli_release_state
    return (cli_release_state._slug_from_git_remote(root) or "").rpartition("/")[2].lower() or None


def pairable(rows):
    """#1571: the members `rows` of a U that can take a ❓ ping naming no ticket: those the owner
    is asked something on. A bare acceptance is not one: while it is `queued` the owner has not
    seen its draft. Take the U where the result is shown, not the box's: with role windows the
    ticket may stand in the other one, and the question would be in neither."""
    return {int(n) for n, row in rows.items()
            if ts.owner_question(row.get("labels") if isinstance(row, dict) else None) != "acceptance"}


def question_cover(rows, own_stream=None, root=None):
    """#1218: the `question_attribution.QuestionCover` of `rows`: the numbers
    that are U members BY THEIR OWN LABELS on this box (`classify` with no
    asked refs; rule 2 — a ❓ entry naming one is covered by it and adds
    nothing to U) plus every row number (`.rows`; rule 3 — a sole ref is that
    ticket's only when this box counts it) and the repository of `root` (an
    address in it is a ref, #1571). Take it over the rows BEFORE any role filter, so a ping naming another window's labelled ticket never
    counts twice (#1065)."""
    import question_attribution
    box = ts.Box(own_stream=own_stream)
    label_u, numbers = set(), set()
    for number, row in (rows or {}).items():
        try:
            n = int(number)
        except (TypeError, ValueError):
            continue
        numbers.add(n)
        if ts.classify(row, None, box)[0] == "U":
            label_u.add(n)
    return question_attribution.QuestionCover(label_u, rows=numbers, repo=repo_name(root) if root else None)


def record_cover(entry, rows, own_stream=None):
    """#1218: the footer cache fields `question_cover_numbers` (label-U),
    `question_cover_rows` and `question_cover_repo` of the UNFILTERED rows (+ the
    slice box's #948 supplement), so the render attributes the live ❓ pings exactly as the
    quals `--waiting` listing does (ONE derivation, #367)."""
    cover = question_cover(rows, own_stream, entry.get("root"))
    entry["question_cover_numbers"] = sorted(cover)
    entry["question_cover_rows"] = sorted(cover.rows)
    entry["question_cover_repo"] = cover.repo


def asked_refs(root, cover=None):
    """#1213: the tickets this box's own unanswered ❓ pings are attributed to
    (#1218: a tracked entry's ticket, a covered entry's label-U tickets, a
    sole counted ref; `cover` = `question_cover`), scoped to `root`'s
    project (`statusbar.question_map_ticket_refs`, the #539/#948 reader). Any
    read problem is an empty set: today's routing."""
    try:
        import statusbar
        refs = statusbar.question_map_ticket_refs(root, cover=cover)
    except Exception as e:  # noqa: BLE001 — never break a count
        sys.stderr.write("tickets-status: question map unreadable (%s)\n" % e)
        return frozenset()
    return frozenset(refs or ())


def quals(rows, root, box, *, extra=None, role=None, slug=None, handed=None):
    """`core-quals` / `slice-quals` buckets and facts. `--role` narrows the
    rows first (fail-CLOSED on an unresolvable slug, `_apply_role_filter`).
    A `--extra` (bounce-seed) query is a different axis: no partition and no
    facts, its whole set is I (a handed row is gk on the slice box)."""
    import cli_quals_cmd
    if not box.asked and not extra:   # #1213/#1218: cover BEFORE the role filter
        box = dataclasses.replace(box, asked=asked_refs(
            root, question_cover(rows, box.own_stream, root)))
    if role in ROLES:
        rows = cli_quals_cmd._apply_role_filter(rows, root, role, slug=slug)
    handed = handed or {}
    if extra:
        out = {b: {} for b in ts.BUCKETS + (ts.HIDDEN,)}
        for number, row in rows.items():
            slot = "gk" if handed.get(number) and box.kind == "slice" else "I"
            out[slot][number] = row
        return out, ts.TicketFacts(handed=dict(handed))
    facts = cli_ticket_facts.load(
        root, merged=cli_quals_cmd._merged_unreleased(root), handed=handed)
    try:   # ruling 3: --explain says when the M sweep was truncated
        import cli_release_state
        note = cli_release_state.merged_unreleased_partial(root)
    except Exception as e:  # noqa: BLE001 — a display note, never a count
        note = "unknown (%s)" % type(e).__name__
    facts = dataclasses.replace(facts, m_note=note)
    buckets = ts.bucketize(rows, facts, box)
    mark_rows(buckets, facts)
    return buckets, facts


def mark_rows(buckets, facts):
    """Tag each ROT row of I with its rank + idle days (`_rot`, #1435
    reopened): `slice-quals --list` prints them first, `record` counts them.
    `_merged` (#1559): part of it is merged and waits for the release, so a
    session that picks from the list does not build that part again;
    `_unread`: only because nobody has read its lines yet. `_back` (#1522): its wait is
    over or due for the question, a short reading that comes before new work."""
    for n, row in buckets.get("I", {}).items():
        fact = facts.of(n)
        if isinstance(row, dict) and (fact.merged or fact.on_main == ts.PENDING):
            row["_merged"], row["_unread"] = True, fact.open_work == cli_ticket_facts.UNREAD
        if isinstance(row, dict) and fact.wait_unbacked:
            row["_back"] = fact.wait_unbacked
    for rank, n in enumerate(ts.rot_order(buckets, facts)):
        row = buckets["I"][n]
        if isinstance(row, dict):
            row["_rot"] = {"rank": rank, "days": facts.rot[int(n)].get("days", 0)}


count = ts.stop_count   # the `--count` / `/goal` stop-proof number (I + C)


def record(entry, buckets):
    """The footer cache fields of the fact buckets: `merged_unreleased` (M,
    #1083), `pipeline` (P) and `done` (C), each with its `_numbers` list,
    `open_numbers` (I, #1342: the loop-question Stop gate tells the asked
    ticket from other work), `rot` + `rot_numbers` (the ROT rows of I,
    oldest idle first, #1435), `ops_wait_numbers` (W, #1404: the triage notice
    reads its scope from here) and `conflicts` + `conflicts_numbers`."""
    entry["open_numbers"] = sorted(int(n) for n in buckets["I"])
    entry["ops_wait_numbers"] = sorted(int(n) for n in buckets["W"])
    rot = sorted((r["_rot"]["rank"], int(n)) for n, r in buckets["I"].items()
                 if isinstance(r, dict) and isinstance(r.get("_rot"), dict))
    entry["rot"], entry["rot_numbers"] = len(rot), [n for _, n in rot]   # #1435
    for key, bucket in (("merged_unreleased", "M"), ("pipeline", "P"),
                        ("done", "C")):
        entry[key] = len(buckets[bucket])
        entry[key + "_numbers"] = sorted(int(n) for n in buckets[bucket])
    record_conflicts(entry, buckets)


def record_conflicts(entry, buckets):
    """The footer cache fields `conflicts` + `conflicts_numbers` (#1141 slice
    4): the contradictory label pairs over every counted row, HIDDEN
    included. The slice footer calls it again once the #948 supplement is in
    U, so the cache counts the rows `--conflicts` prints. The gatekeeper's
    diagnostic, never a footer segment (the footer stays six)."""
    entry["conflicts"], entry["conflicts_numbers"] = ts.conflict_tally(buckets)
