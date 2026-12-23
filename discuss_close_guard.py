#!/usr/bin/env python3
"""Close-time Odoo Discuss closing-note gate — the PURE decision (#627,
owner directive 2026-08-22).

THE RULE. A ticket that binds an Odoo Discuss thread — recognised by a
line-anchored `Discuss-thread: <channel-id>` marker on the ticket (its body
OR any comment), OR (#695) by a `discuss.channel_<N>` deep-link token in that
same text (the #657-mandated URL form, read so a ticket whose stream forgot
the manual mark still binds — see `_DEEP_URL_RE`) — may be CLOSED only once
it ALSO carries a disposition line:

  * `Discuss-closed: <message-id>`  — the closing note ("všetko vyriešené,
    tému uzatvárame") was posted into the thread; this is the LAST ticket
    bound to that thread, so the LAST message in the thread is now the
    sub-dev's; OR
  * `Discuss-defer: <reason — siblings #A #B still open>` — the closing note
    is DEFERRED to the LAST ticket because sibling tickets bound to the same
    thread are still open (the note goes once, at the last close, never N
    times).
  * `Acceptance-cited: … msg <id>` / `Acceptance-defer: <reason>` (#891; the
    cited value needs `msg <id>`, `meeting <recording id>` or an owner
    `issuecomment-<id>` the hook verifies online, #1185).
#1185 also binds a ticket with the `needs-acceptance` label.

Target property (owner): the LAST message in the thread is ALWAYS from the
sub-dev, written when the LAST ticket bound to the thread closes. WHO writes
it falls out of ownership at that moment — the obligation FOLLOWS THE TICKET
to its CURRENT owner / the closing hand, NEVER the author of the thread or
the ticket (the 2026-08-22 owner correction on #627: tickets move between
streams by topic; binding the obligation to the author would park it on a
stream that no longer owns the topic). This module never looks at authorship
— it reads only the ticket's own text at close time, so a ticket that moved
between streams is handled natively (the new owner's close faces the same
gate; the `Discuss-thread:` binding is a durable comment, orthogonal to the
mutable `stream:` label, so it survives the move — airuleset #627 STEP-0).

WHY a structured marker and not the free-text real convention ("vlákno 257 /
msg 1731437", airuleset #627 STEP-0): a free-text scan would be GUESSING
(false positives/negatives), which the ticket forbids ("bez hádania"). The
structured `Discuss-thread:` marker is the deterministic recognition, and it
is a COMMENT (not a label): a comment works at read/collaborator role where a
fork-derived stream cannot add a label (403 — airuleset #589), and it is
untouched by a cross-stream move.

WHAT THE GATE ACTUALLY KEYS ON (precise — the channel id is NOT consumed by
the code). This decision is PER TICKET: `is_thread_bound(text) and not
has_disposition(text)`. The gate reads only whether a binding signal is
PRESENT (the `Discuss-thread:` marker OR, #695, the deep-URL token —
`_DEEP_URL_RE`) and whether a disposition is present — it
never parses, groups, or compares the channel-id VALUE. The channel id inside
the marker is the HUMAN-READABLE correlation key: it lets a reviewer / the
owner see at a glance which tickets belong to the same thread and validate a
`Discuss-defer:`'s named siblings — it is not a machine group key. So the two
load-bearing properties rest on per-ticket text + a human-declared claim, NOT
on any code-level grouping: (a) cross-stream-move survival works because the
binding is a durable comment that no `stream:` re-label touches and the gate is
authorship-blind; (b) note-once (one thread, many tickets) works because the
CLOSER self-declares last-vs-non-last via `Discuss-closed:` (I am last, note
posted) vs `Discuss-defer:` (siblings remain), a falsifiable claim a human
reviews (the #516 model) — the gate never queries GitHub for sibling states
(that would be the forbidden heuristic layer).

FAIL DIRECTION. This gate's DEFAULT is ALLOW (most closes are not
thread-bound). So anything UNVERIFIABLE — malformed JSON, a non-object
payload, a missing field — ALLOWS, never blocks (`evaluate_close` returns
None). Recognition itself over-fires SAFE: a bound ticket with no disposition
BLOCKS (fail toward more scrutiny, airuleset #514). This is symmetric to the
sibling authority guard whose default is BLOCK: each keeps its own safe
default when it cannot verify. The `.sh` half applies the same direction to a
gh-fetch error and an unextractable issue number (fall through = allow).

INTERFACE. `evaluate_close(issue_json_text) -> None | str` — None ALLOWS the
close, a short reason string BLOCKS it. `issue_json_text` is the raw output
of `gh issue view <N> --json body,comments,labels`. The CLI (`python3
discuss_close_guard.py`, stdin → stdout) prints "OK", "BLOCK" or (#1185)
"BLOCK-CITED", which the hook branches on. Stdlib only (this repo's convention).
"""

import json
import re
import sys

# Line-anchored markers. The leading class `[ \t>*#-]*` mirrors design_gate's
# own header regexes: it tolerates a marker indented under a bullet / block
# quote (`  - Discuss-thread: 257`) while a MID-SENTENCE mention ("see the
# Discuss-thread: convention") never matches (the sentence's leading words are
# not in the class, so `^…` fails). The trailing `[ \t]*\S` REQUIRES a real,
# non-empty value after the colon, so a bare `Discuss-thread:` (or one with
# only trailing spaces) is NOT a binding / NOT a disposition. Case-insensitive
# so a lower-cased marker still counts (recognition fails toward MORE scrutiny;
# a lower-cased disposition still satisfies the gate — the goal is to force the
# claim to be MADE, its truth is a review/falsifiability matter, #516). The
# `[ \t*]*` before the colon tolerates the common markdown bold-label form
# `**Discuss-thread**: 257` (colon OUTSIDE the emphasis), which the open-class
# alone would miss — again the over-recognition (safe) direction.
_MARK_OPEN = r"(?im)^[ \t>*#-]*"
_MARK_TAIL = r"[ \t*]*:[ \t]*\S"

_THREAD_RE = re.compile(_MARK_OPEN + r"Discuss-thread" + _MARK_TAIL)
_CLOSED_RE = re.compile(_MARK_OPEN + r"Discuss-closed" + _MARK_TAIL)
_DEFER_RE = re.compile(_MARK_OPEN + r"Discuss-defer" + _MARK_TAIL)

# #891 — channel-agnostic acceptance markers. airuleset owns the STATE
# MACHINE (labels, U/W partition, tacit/stale), the project owns the CHANNEL
# (task chatter, Discuss, etc.). Both Discuss messages and task-chatter
# messages are Odoo `mail.message` records, so `Acceptance-cited: msg <id>`
# is channel-invariant. Legacy `Discuss-*` markers are kept forever (existing
# closed tickets must stay valid).
_ACC_THREAD_RE = re.compile(_MARK_OPEN + r"Acceptance-thread" + _MARK_TAIL)
_ACC_CITED_RE = re.compile(_MARK_OPEN + r"Acceptance-cited" + _MARK_TAIL)
_ACC_DEFER_RE = re.compile(_MARK_OPEN + r"Acceptance-defer" + _MARK_TAIL)

# #1185 — a stage a STREAM set is never acceptance; acceptance is always an Odoo
# `mail.message` (client msg/reaction, owner/client move, odoo-erp#8507 note),
# so a cited value needs `msg <id>` (also `msg #N`, `message_id=N`, `mail.message
# **N**`); a placeholder or a date (`msg 29.9.`) never counts.
_ACC_CITED_VALUE_RE = re.compile(_MARK_OPEN + r"Acceptance-cited[ \t*]*:[ \t]*(\S[^\n]*)")
# #1185 ROZHODNUTÉ (issuecomment-5894541407 + -5894862095): a recorded call counts
# with its recording named (`meeting mdq-bvtq-aku`, the meet-code shape); an owner
# ruling cited by its GitHub comment counts only once the HOOK has verified the
# author online (`owner_refs` → CLI `OWNER-CHECK`); `needs-acceptance` binds.
OWNER_LOGIN = "zbynekdrlik"  # == airuleset.MAINTAINER_GH_LOGIN (test-locked)
# final ROZHODNUTÉ (issuecomment-5895570572): a Discord message URL is durable,
# linkable evidence; a session-only confirmation / bot comment / payment is not,
# except the one the owner allowed on 23.12.2026 (#1537, `ceo_session_fault`).
_DISCORD_REF_RE = re.compile(
    r"(?<![\w./-])https://(?:discord|discordapp)\.com/channels/[0-9]+/[0-9]+/[0-9]+(?![\w/])")
_MEETING_REF_RE = re.compile(
    r"(?i)(?:\bmeeting|nahr[áa]vk[ay])[ \t:]+`?[a-z]{3}-[a-z]{4}-[a-z]{3}(?![\w-])")
_OWNER_REF_RE = re.compile(
    r"(?i)(?:github\.com/([\w.-]+/[\w.-]+)/(?:issues|pull)/[0-9]+)?#?"
    r"\bissuecomment-([0-9]+)(?![\w-])")
_MSG_REF_RE = re.compile(
    r"(?i)(?<![\w.])(?:msgs?|messages?|mail[._]message)(?:[ \t]*_?ids?)?"
    r"[ \t\u00a0*#:=.(-]*[0-9]+(?!\w|\.[0-9])"
)

# #695 — SECOND binding recognition: the `discuss.channel_<N>` deep-link token.
# The manual `Discuss-thread:` mark is opt-in, and the exact stream that forgot
# the #627 doctrine forgets the mark too — so four odoo-erp tickets closed
# silently past this gate while their client threads rotted (montalu5,
# 2026-08-25). But the deep URL `…?active_id=discuss.channel_<N>` is MANDATORY
# on every owner-facing thread mention (#657, prose-hook-enforced), so the
# durable binding signal already exists on the ticket text; this regex reads
# it. The `active_id=…` form CONTAINS the bare token as a substring, so one
# pattern covers both ticket-named shapes. `_[0-9]+` requires digits right
# after the underscore, so model FIELD names (`discuss.channel_id`,
# `discuss.channel_member`) never match. Case-insensitive: recognition
# over-fires SAFE (#514 — a bound ticket blocks toward MORE scrutiny), and the
# remedy for a prose-only mention is cheap (`Discuss-defer:`/`Discuss-closed:`
# or the hook's `airuleset:discuss-close-ok` bypass). The odoo-erp repo scope
# lives in the .sh half, so meta tickets in OTHER repos (like airuleset's own
# #657/#695, whose prose names this very token) never engage the gate.
_DEEP_URL_RE = re.compile(r"(?i)discuss\.channel_[0-9]+")


def collect_text(data):
    """Concatenate the issue body + every comment body into one newline-joined
    blob. Line-anchored markers are preserved because the join keeps line
    boundaries. Defensive against a non-dict comment / non-str body."""
    parts = []
    body = data.get("body")
    if isinstance(body, str):
        parts.append(body)
    comments = data.get("comments")
    if isinstance(comments, list):
        for c in comments:
            if isinstance(c, dict):
                cb = c.get("body")
                if isinstance(cb, str):
                    parts.append(cb)
    return "\n".join(parts)


def is_thread_bound(text):
    """True iff the ticket carries a binding: the line-anchored
    `Discuss-thread: <value>` or `Acceptance-thread: <value>` mark, OR (#695)
    a `discuss.channel_<N>` deep-link token anywhere in the ticket text — the
    #657-mandated form owner-facing prose must already carry, so a ticket whose
    stream forgot the manual mark is still recognised."""
    return bool(
        _THREAD_RE.search(text)
        or _ACC_THREAD_RE.search(text)
        or _DEEP_URL_RE.search(text)
    )


def is_acceptance_bound(data):
    """#1185: thread-bound OR the `needs-acceptance` label (a task link alone
    does not bind). Malformed `labels` fall back to the text signal."""
    labels = data.get("labels")
    names = [x.get("name") for x in labels if isinstance(x, dict)] if isinstance(labels, list) else []
    return is_thread_bound(collect_text(data)) or "needs-acceptance" in names


def has_cited_evidence(text):
    """True iff SOME `Acceptance-cited:` line carries offline-checkable evidence
    — `msg <id>`, `meeting <recording id>` or a Discord message URL (#1185)."""
    return any(_MSG_REF_RE.search(v) or _MEETING_REF_RE.search(v) or _DISCORD_REF_RE.search(v)
               for v in _ACC_CITED_VALUE_RE.findall(text))


def owner_refs(issue_json_text):
    """`<owner/repo|>:<comment id>` for every owner `issuecomment-<id>` on an
    `Acceptance-cited:` line (repo empty = the closing ticket's repo)."""
    data = json.loads(issue_json_text)
    return [f"{m.group(1) or ''}:{m.group(2)}"
            for v in _ACC_CITED_VALUE_RE.findall(collect_text(data))
            for m in _OWNER_REF_RE.finditer(v)]


_DATE = r"(?:[0-9]{1,2}\. ?[0-9]{1,2}\. ?20[0-9]{2}|20[0-9]{2}-[0-9]{2}-[0-9]{2})"
_NOTHING_YET = r"(?i)(?:none|nothing|no answer|pending|missing|not yet|n/a|žiadn|chýba|čaká)"
_ANSWER_RE = re.compile(r"(?i)\b(?:answers?|odpove(?:[ďd]|de))\b[^:\n]{0,40}:([^:]{1,120})")
_CEO_PARTS = (      # #1537: what the stream's record of the confirmation has to hold
    ("`CEO David, <stream> session`", re.compile(r"(?i)\bCEO David\b[^\n]{0,60}\b(?:session|rel[áa]ci|sede)")),
    ("its date (6.11.2026)", re.compile(r"(?<![0-9])" + _DATE)),
    ("the question as asked (`Question as asked: …`)",
     re.compile(r"(?i)\b(?:questions?|ot[áa]zk[ay])\b[^:\n]{0,40}:\W{0,12}\w")))
_PROD_READ_RE = re.compile(r"(?im)^[ \t*_•-]{0,12}PROD[- ]read\b[^:\n]{0,80}" + _DATE + r"[^:\n]{0,80}:[ \t*_]*(\S[^\n]{0,40})")


def _is_answer(text):
    """A word or a sign the CEO gave, not an empty quote and not "none yet"."""
    text = text.strip(" \t\n*_`|>\"„“”'‘’«».,-—")
    return bool(text) and not re.match(_NOTHING_YET, text)


def ceo_session_fault(issue, comment, ticket, owner=OWNER_LOGIN):
    """#1537 (owner, 23.12.2026, odoo-erp#11636): the CEO's confirmation from a david stream's session, written
    on this ``ticket`` (``owner/repo/issues/N``) by that stream, is acceptance once gk has read the use on PROD.
    None, or what is missing."""
    if not re.fullmatch(r"odoo-erp-stream-tokens(-[0-9]+)?\[bot\]", str((comment.get("user") or {}).get("login"))):
        return "is written by neither %s nor a stream" % owner
    if not str(comment.get("issue_url")).endswith("/" + ticket):
        return "stands on another ticket"
    if not any(str(x.get("name")).startswith("stream:david") for x in issue.get("labels") or []):
        return "is a session confirmation, which counts only on a ticket of a david stream"
    body = str(comment.get("body"))
    missing = [name for name, rx in _CEO_PARTS if not rx.search(body)]
    if not any(_is_answer(a) for a in _ANSWER_RE.findall(body)):
        missing.append("the answer verbatim (`Answer verbatim: …`)")
    if missing:
        return "does not hold " + ", ".join(missing)
    if not any((c.get("author") or {}).get("login") == owner and any(
            _is_answer(v) for v in _PROD_READ_RE.findall(str(c.get("body")))) for c in issue.get("comments") or []):
        return "needs gk's own read of the use on PROD beside it: a line `PROD read, <date>: <values>` in a gk comment"
    return None


def has_disposition(text):
    """True iff the ticket carries a disposition line with a real value —
    either the legacy `Discuss-closed:`/`Discuss-defer:` OR the
    channel-agnostic `Acceptance-defer:` (#891), each value-blind, OR an
    `Acceptance-cited:` whose value carries evidence (#1185)."""
    return bool(
        _CLOSED_RE.search(text)
        or _DEFER_RE.search(text)
        or _ACC_DEFER_RE.search(text)
        or has_cited_evidence(text)
    )


def evaluate_close(issue_json_text, force_bound=False):
    """Return None to ALLOW the close, or a short reason string to BLOCK it.

    Blocks IFF the ticket is acceptance-bound AND has no disposition (reason
    `acceptance-cited-without-msg` when only evidence-less citations exist;
    `owner-check` when an owner `issuecomment-` must be verified online, #1185).
    Every unverifiable input (bad JSON, non-object payload) returns None
    (ALLOW) — the gate's safe default. `force_bound` = the hook found a
    `needs-acceptance` `labeled` event in the issue history (#1185)."""
    try:
        data = json.loads(issue_json_text)
    except Exception:
        return None
    if not isinstance(data, dict):
        return None
    text = collect_text(data)
    if (force_bound or is_acceptance_bound(data)) and not has_disposition(text):
        if owner_refs(issue_json_text):
            return "owner-check"
        if _ACC_CITED_RE.search(text):
            return "acceptance-cited-without-msg"
        return "thread-bound-no-closing-note"
    return None


def main(argv=()):
    """`--bound`: the label history binds it; `--report-unbound`: print
    UNBOUND for a parseable ticket that is not bound (the hook then reads the
    label history). `--ceo <owner/repo/issues/N>`: that ticket and the cited comment on stdin, prints
    what is missing (#1537). Default output (OK/BLOCK/...) is unchanged."""
    if "--ceo" in argv:
        issue, end = json.JSONDecoder().raw_decode(raw := sys.stdin.read())
        print(ceo_session_fault(issue, json.loads(raw[end:]), argv[argv.index("--ceo") + 1]) or "")
        return 0
    try:
        raw = sys.stdin.read()
        reason = evaluate_close(raw, force_bound="--bound" in argv)
        if (reason is None and "--report-unbound" in argv
                and not is_acceptance_bound(json.loads(raw))):
            print("UNBOUND")
            return 0
        if reason == "owner-check":
            print(" ".join(["OWNER-CHECK", OWNER_LOGIN] + owner_refs(raw)))
            return 0
    except Exception:
        reason = None
    print({None: "OK", "acceptance-cited-without-msg": "BLOCK-CITED"}.get(reason, "BLOCK"))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
