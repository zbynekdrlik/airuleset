"""cli_ticket_state — ONE total classifier for the footer buckets (#1141).

`classify(row, facts, box) -> (bucket, reason)` puts every open ticket in this
box's scope into EXACTLY one bucket and says WHY in one line. `bucketize(rows,
facts, box)` runs it over a row set: the ONE route behind the footer, both
quals commands (I/O wiring: `cli_ticket_route`) and `_partition_workable`
(I/U/W, a thin wrapper). The `--explain` surfaces (`cli_ticket_explain`) print
it per ticket, so "why is I 5" is answered by the tool, not by a session
decoding labels. This module stays pure: no I/O, no process state.

Slice 1 was a ZERO-behaviour-change refactor of the pre-#1141 label
partition (locked by `tests/test_ticket_state_classify_1141.py`, a frozen-oracle
parity test over every label combination). Slice 2 changed exactly two
precedences (the oracle there lists the moved cases): an owner question beats a
hand-off label, and a FOREIGN stream's owner question is `HIDDEN` on the
full-authority box (`_question_route`). A contradictory label set is also
REPORTED (`conflicts()`). Slice 3 added the machine facts (`Facts`, read by
`cli_ticket_facts`): P, M extended to "on main, not on PROD yet", C, and it
dropped the M step's own U veto (an owner question is decided first).
Slice 4 declared the contradictions (`CONFLICT_PAIRS`): `conflicts()` names
each one a row carries with the verdict `classify()` gives it, and
`--explain`, `--conflicts` and the footer cache report and count them.

Buckets (`BUCKETS`): `I` workable, `P` an open linked PR in CI, `M` merged but
not yet released/deployed, `C` done (the fix is on main and live): close it,
`U` the owner's court, `W` a third party, `gk` handed off to the gatekeeper (a
reduced-authority box only). `HIDDEN` is the one verdict outside BUCKETS: the
row is counted in NO bucket on this box (it counts on the box of the stream
that owns it).
"""

from dataclasses import dataclass, field
from typing import Optional, Union

# The label predicates still live in cli_quals (re-exported by the airuleset
# facade and used across the repo). cli_quals imports THIS module lazily inside
# `_partition_workable`, so there is no import-time cycle.
import cli_quals
from gates import opswait

BUCKETS = ("I", "P", "M", "C", "U", "W", "gk")
HIDDEN = "hidden"   # #1141 slice 2: counted on the owning stream's box, not here
# `--explain` always totals these; P, C and HIDDEN only when > 0 (the footer
# shows P and C only then too).
_ALWAYS_TOTALED = ("I", "M", "U", "W", "gk")

# `Facts.on_main` (#1141 slice 3): the fix is on main and ...
DEPLOYED = "deployed"   # ... every declared PROD instance runs it → C
RELEASED = "released"   # ... the repo declares no deploy state → C
PENDING = "pending"     # ... a declared PROD instance does not run it yet → M

# The owner-question labels (everything user-waiting except needs-acceptance,
# which is a client-message approval with its own #526/#622 routing).
_OWNER_QUESTION_LABELS = ("needs-answer", "needs-decision", "needs-owner-action")
_BOUNCE = cli_quals._PARTITION_BOUNCE_LABEL

_U_REASON = {
    "answer": "needs-answer: waiting for the owner's answer (#468)",
    "decision": "needs-decision: waiting for the owner's decision (#468)",
    "acceptance": ("needs-acceptance: the client message waits for the "
                   "owner's approval (#622)"),
    "action": "needs-owner-action: waiting for the owner's manual step (#601)",
}
_U_LABEL = {"answer": "needs-answer", "decision": "needs-decision",
            "acceptance": "needs-acceptance", "action": "needs-owner-action"}
_U_KIND = {label: kind for kind, label in _U_LABEL.items()}

# C ("done, close me") is kept open by these labels (#1141 slice 3): a
# returned bounce (the gatekeeper asked for rework), any needs-acceptance (the
# close waits for the client's confirmation, #627/#891 close hook),
# verify-on-copy (the post-deploy check on a PROD copy is owed, #1053) and a
# hand-off label (a fork-no-merge hand-off of a SECOND fix has no PR, so the
# label is its only sign; C would hide it from the gatekeeper's I, #943).
# `_c_veto` adds the facts that keep it open: another fix still pending.
_C_VETO = ((_BOUNCE, "needs-acceptance")
           + tuple(cli_quals.SUBDEV_ACTION_LABELS)
           + tuple(cli_quals.MAINTAINER_ACTION_LABELS))
_C_REASON = {
    DEPLOYED: ("the fix is on main and every PROD instance runs it: done, "
               "close it (#1141)"),
    RELEASED: ("the fix is on main and the repo declares no deploy state: "
               "done, close it (#1141)"),
}
_M_MERGED = ("fix merged to the integration branch, not yet on main: waits "
             "for the release cut (#1083)")
_M_PENDING = ("the fix is on main but a PROD instance does not run it yet: "
              "waits for the deploy (#1141)")
# The plain `ops-wait` W verdict (#510). Only THIS verdict needs a
# `Waiting-on:` line (#1298); a sent acceptance + ops-wait keeps its own W.
_W_OPS_REASON = "ops-wait: parked on an external event or evidence (#510)"
# #1559: one commit that names a ticket is not all of it. The way out is another one per
# box: a stream makes no release, and the label gate refuses "gatekeeper" as the party.
_M_WORK = "; merged, not released, but work remains: %s (%s, #1559)"
_M_WAY_OUT = {
    "core": "tick what is done; when only the release is left, make the release",
    "slice": ("tick what is done; when only the release is left, hand it off, or set ops-wait "
              "with the release by its name in `Waiting-on:`"),
}
_M_DOCS = ("the fix is live, and a docs/chore change naming it is merged but "
           "not released: waits for the release cut (#1228)")


@dataclass(frozen=True)
class Box:
    """Which box is counting. `own_stream` is the box's OWN reduced-authority
    stream (its canonical AUTHORITY_BY_USER key), or None for a full-authority
    (core / gatekeeper) box — the same value `_partition_workable` takes.
    `asked` (#1213): the ticket numbers THIS box's own unanswered ❓ pings name
    (its question map); a foreign owner question it asked is counted here."""
    own_stream: Optional[str] = None
    asked: frozenset = frozenset()

    @property
    def kind(self):
        return "slice" if self.own_stream else "core"


@dataclass(frozen=True)
class Facts:
    """Non-label facts about one ticket. `merged`: its fix is merged into the
    integration branch but not yet on main (#1083, git-derived by
    `cli_release_state`). `handed`: the `_slice_mine_and_handed` state (#391) —
    False, True (handed off to the gatekeeper) or the truthy "released" (merged
    and released, done for the stream, #1009); read it TRUTHY, never `is True`.
    `pipeline`: an open linked PR's checks are still running (#1141 slice 3).
    `open_pr`: any open linked PR, in any state (it keeps C open).
    `reopened`: GitHub stateReason REOPENED (it keeps C open, ruling 1).
    `on_main`: "" (not on main, or unknown), DEPLOYED, RELEASED or PENDING.
    `merged_docs`: only a docs/chore/style/ci change named it merged, not
    released — never M, but it keeps C open (#1228).
    `wait_unbacked`: why a plain `ops-wait` row has no valid third-party
    wait (no `Waiting-on:` line, or a stale one), "" = backed or unknown
    (#1298); a non-empty value moves the row from W to I.
    All defaults = the facts are unknown: the label route and nothing else."""
    merged: bool = False
    handed: Union[bool, str] = False
    pipeline: bool = False
    on_main: str = ""
    open_pr: bool = False
    reopened: bool = False
    merged_docs: bool = False
    wait_unbacked: str = ""
    open_work: str = ""   # an epic / an open `- [ ]` line: neither C (#1435) nor M (#1559)
    rot: str = ""         # #1435 reopened: why this live row ROTS ("" = it does not)


@dataclass(frozen=True)
class TicketFacts:
    """The facts of a whole row set, as `bucketize` reads them (#1141 slice
    3): the merged numbers, the `handed` map (keyed like the rows), the numbers
    with a linked PR in CI, with any open linked PR, and the on-main state by
    number, the REOPENED numbers, `m_note` (why the M set is partial, or "";
    ruling 3), `merged_docs` (named only by a merged docs change, #1228) and
    `wait_unbacked` ({number: reason}, the plain ops-wait rows with no valid
    `Waiting-on:` line, #1298).
    Empty = unknown: the label buckets (+ gk) of the earlier slices."""
    merged: frozenset = frozenset()
    handed: dict = field(default_factory=dict)
    pipeline: frozenset = frozenset()
    on_main: dict = field(default_factory=dict)
    open_pr: frozenset = frozenset()
    reopened: frozenset = frozenset()
    m_note: str = ""
    merged_docs: frozenset = frozenset()   # #1228
    wait_unbacked: dict = field(default_factory=dict)   # #1298
    open_work: dict = field(default_factory=dict)   # #1435 {number: why}
    rot: dict = field(default_factory=dict)   # #1435 reopened {number: entry}

    def of(self, number):
        """The `Facts` of ticket `number` (a non-numeric key has none)."""
        try:
            n = int(number)
        except (TypeError, ValueError):
            return Facts()
        return Facts(merged=n in self.merged,
                     handed=self.handed.get(number) or False,
                     pipeline=n in self.pipeline,
                     on_main=self.on_main.get(n, ""),
                     open_pr=n in self.open_pr,
                     reopened=n in self.reopened,
                     open_work=self.open_work.get(n, ""),
                     rot=_rot_reason(self.rot.get(n)),
                     merged_docs=n in self.merged_docs,
                     wait_unbacked=self.wait_unbacked.get(n, ""))


def _rot_reason(entry):
    if not entry:
        return ""
    import cli_ticket_rot
    return cli_ticket_rot.describe(entry)


def rot_order(buckets, facts):
    """The I rows that ROT, oldest idle first (#1435 reopened): the footer
    `· N rot` count, the `--list` rank and the Job 20 nudge's names."""
    rot = getattr(facts, "rot", None) or {}
    hits = [n for n in buckets.get("I", {}) if rot.get(_num(n))]
    return sorted(hits, key=lambda n: (rot[_num(n)].get("since", 0), _num(n)))


def _num(n):
    try:
        return int(n)
    except (TypeError, ValueError):
        return None


def _names(labels):
    return {(lb or {}).get("name") for lb in (labels or [])
            if isinstance(lb, dict)}


def _labels_of(row):
    return row.get("labels") if isinstance(row, dict) else None


def owner_question(labels):
    """The owner question a row carries, or "" (#1141 slice 2) — the ONE
    predicate the partition, the `--waiting` reason tag, the `queued` /
    `no-question!` display flags and (via `classify`) the #948 question-map
    supplement share.

    Found by the row's OWN labels, answer > decision > action first, so a
    co-present `needs-acceptance` can never turn an owner question into a
    "sent acceptance" (W). Then `acceptance` for an UNSENT `needs-acceptance`
    (no `ops-wait`, no `prio:bounce`): the owner still has to approve the
    client message, and that beats every hand-off label (owner ruling in the
    #1141 design comment). `prio:bounce` still overrides it (the stream's own
    rework, #507/#313); a SENT acceptance is a third party's (`_partition`)."""
    names = _names(labels)
    for label in _OWNER_QUESTION_LABELS:
        if label in names:
            return _U_KIND[label]
    if ("needs-acceptance" in names and _BOUNCE not in names
            and not cli_quals._row_is_ops_wait(labels)):
        return "acceptance"
    return ""


def _stream_has_live_box(owner):
    """True when stream `owner` runs a box that counts its own U (fleet
    data): not a webterm observer account, and at least one host entry that
    is not paused. A stream with no entry yet (or only paused ones) is not
    live, so its question is never hidden and counted nowhere."""
    import cli_fleet
    return (owner not in cli_fleet.WEBTERM_OBSERVER_USERS
            and any(h.get("user") == owner and not cli_fleet.is_paused(h)
                    for h in cli_fleet.REMOTE_HOSTS))


def _others(labels, box):
    """The row belongs to another stream than this box's own."""
    owner = cli_quals._stream_owner_of(labels)
    return bool(owner) and owner != (box.own_stream or "")


def _question_route(labels, kind, box):
    """Route a row carrying owner question `kind` (#1141 slice 2).
    - Reduced-authority box, FOREIGN row: its slice-1 route. Rule 2 is scoped
      to the full-authority box, and rule 1 puts a question in U on the box
      of the stream that OWNS it: a foreign answer/decision/action is #654
      action-only I; a foreign acceptance in a hand-off state stays in the
      hand-off flow (I, counted gk when handed); a bare one stays U. One
      consequence of reading the question by its own labels: a foreign
      needs-owner-action + needs-acceptance is now #654 I here (slice 1 read
      it as an acceptance, which #654 exempted).
    - Full-authority box, FOREIGN row: HIDDEN — counted in U on the owning
      stream's box (reverses #654 for questions). If that stream has no live
      box (paused, observer), nothing else would count it, so it stays U here.
    - Everything else is the owner's court here: U, naming the hand-off label
      the question beats."""
    names = _names(labels)
    owner = cli_quals._stream_owner_of(labels)
    foreign = bool(owner) and owner != (box.own_stream or "")
    beaten = [lb for lb in cli_quals.MAINTAINER_ACTION_LABELS if lb in names]
    if foreign and box.kind == "slice":
        if kind != "acceptance":
            return ("I", "%s belongs to stream %s, whose own box asks the "
                         "owner; here it is action-only work (#654)"
                    % (_U_LABEL[kind], owner))
        if beaten:
            return ("I", "needs-acceptance of stream %s in the hand-off state "
                         "%s: on this box it stays in the hand-off flow "
                         "(#507/#1130)" % (owner, beaten[0]))
    elif foreign and _stream_has_live_box(owner):
        return (HIDDEN, "%s is stream %s's owner question: counted in U on "
                        "that stream's box, not on this full-authority box "
                        "(#1141)" % (_U_LABEL[kind], owner))
    elif foreign:
        return ("U", "%s; stream %s has no live box to count it, so it is "
                     "counted here (#1141)" % (_U_REASON[kind], owner))
    if beaten:
        return ("U", "%s; the owner question beats the hand-off label %s "
                     "(#1141)" % (_U_REASON[kind], beaten[0]))
    return "U", _U_REASON[kind]


def _partition(labels, box):
    """The label partition, one branch per rule, each with its reason. Its
    precedence documentation below is the former
    `cli_quals._partition_workable` docstring, moved VERBATIM (#1141) —
    that function is now a thin wrapper over `classify()`.

    #1141 slice 2 SUPERSEDES two parts of that history (owner ruling in the
    #1141 design comment; live cases odoo-erp 8058 and 8180):
    - The #507/#1130 hand-off override no longer takes an UNSENT
      needs-acceptance out of U: an owner question beats every hand-off label
      (`owner_question`, which also ranks answer/decision/action above a
      co-present acceptance). `prio:bounce` still overrides an acceptance,
      and a sent acceptance with a hand-off keeps the #943 route.
    - The #654 paragraph at the end: on the FULL-authority box a foreign
      stream's owner question (answer/decision/action AND an unsent
      acceptance) is now `HIDDEN` — neither I nor U — because it counts in U
      on that stream's own box (a stream with no live box keeps it in U
      here). On a reduced-authority box #654 is unchanged.
    - The "PATHOLOGICAL row" paragraph: an answer/decision/action is now found
      by its own label before a co-present acceptance (`owner_question`), so
      needs-acceptance + needs-owner-action + ops-wait is U, not W.
    See `_question_route`.

    --- moved verbatim from `_partition_workable` ---

    Split a `_union_open_issues`/`_slice_mine_and_handed` rows dict
    (`{number: {"number","title","createdAt","labels"}}`) THREE ways:
    `(workable, user_waiting, ops_wait)`. Both the user-waiting (#468) and the
    ops-wait (#510) buckets LEAVE `workable` — they are parked (on the user's
    answer / on an external event) and surface as the footer's `U N` / `W N`
    buckets and `--waiting` / `--ops-wait`, never in the workable count.

    ONE derivation, never independent queries: all three halves come from the
    SAME already-fetched rows, so the footer's `I N`/`U N`/`W N`, the /goal
    stop-proof's workable count, and the lane guard (which runs `core-quals`/
    `slice-quals --count`) cannot silently drift (#367/#468 lesson — the exact
    reason a search-exclusion + separate positive query was rejected). Extends
    the repo's own established client-side-partition pattern — no new mechanism.

    PRECEDENCE (#526, ROZHODNUTÉ v3): a row carrying BOTH a user-waiting AND an
    ops-wait label normally goes to `user_waiting` (a pending owner answer is the
    more actionable of the two) — EXCEPT a `needs-acceptance`-ONLY user-waiting
    row (reason == "acceptance": no needs-answer/needs-decision), which routes to
    `ops_wait` (W) instead. Once the stream has SENT the client acceptance thread
    and added `ops-wait`, the ticket is waiting on a THIRD PARTY, not a question
    for the owner — U is "čo sa ťa Claude pýta / čo máš schváliť", W is
    "odoslané, čaká tretia strana". needs-answer/needs-decision + ops-wait STAY
    in U (a pending owner answer beats a sent thread), so the override is
    acceptance-scoped. Both buckets leave `workable`, so the COUNT is identical
    either way; the precedence only decides which DISPLAY bucket (U vs W) the row
    lands in.

    #622 (owner directive 2026-08-22): a BARE `needs-acceptance` (no `ops-wait`,
    no gk-override) → U UNCONDITIONALLY. The code is merged and its only next step
    is an owner-approved client message, so it is never dispatchable-now code work
    (I = only that). This REVERSED #539's chained-I branch, which routed a bare
    needs-acceptance with no DELIVERED draft to `workable` (I) using "no delivered
    ping" as a proxy for "the stream's own chained work". #606 (2026-08-21) made
    that proxy wrong for the common case: with owner-questions delivered ONE AT A
    TIME, "no delivered ping" overwhelmingly means QUEUED-behind-others = waiting
    on the owner (→ U). The genuinely-chained case collapses into "queued in U"
    honestly (its dispatchable sibling work is its OWN ticket, still in I, so the
    loop never falsely disarms). The delivered-vs-queued distinction is now a
    DISPLAY tag only, computed on the on-demand `--waiting` path from
    `_acceptance_present_set` (delivered → `acceptance`, undelivered → `queued`) —
    it no longer routes, so this function is a PURE label partition again (no
    question-map read on the hot footer/count path).

    `needs-owner-action` (#601, the owner's own physical/manual step) routes to U
    via the `else` branch below WHEN it is the HIGHEST-precedence user-waiting
    label on the row — i.e. `_user_waiting_reason` reads `action` (no co-present
    needs-answer/needs-decision/needs-acceptance, all of which outrank it). In
    that normal case: (1) an owner-action + `ops-wait` row still lands in U
    (owner beats third-party framing — the owner is not a third party); and (2)
    it never enters the `ops_wait` bucket, so the #570 stale! W-freshness path can
    never touch it. (Since #622 a bare needs-acceptance is ALSO always U, so
    owner-action no longer differs from it on the I-vs-U axis — both are the
    owner's court.)

    Because `action` is the LOWEST precedence (deliberately, so needs-answer/
    needs-decision/needs-acceptance stay byte-exact per #507/#526), a
    PATHOLOGICAL row that ALSO carries a higher-precedence user-waiting label
    follows THAT label's routing, not action's: e.g. `needs-acceptance` +
    `needs-owner-action` + `ops-wait` reads reason `acceptance` and routes to W
    by the acceptance-scoped override (and the #507 gk-override a co-present
    `needs-acceptance` triggers applies too). Such a contradictory combo does not
    occur in practice — the byte-exact preservation of the co-present label's
    established semantics is the intended design, and a genuine owner-only-blocked
    ticket never carries a competing acceptance/answer label. The
    labelled-but-not-yet-announced defect is surfaced by the `no-action!` display
    flag (`_no_question_flagged` + `_print_issue_rows`), not by a routing gate.

    #943 (owner escalation 2026-09-08, odoo-erp #6294 APK): a NON-user-waiting
    row carrying BOTH ops-wait AND a MAINTAINER_ACTION_LABELS label
    (`needs-gatekeeper` / `ready-for-review`) routes to `workable` (action-only
    I), NOT `ops_wait` (W). Only the full-authority box can action a hand-off,
    so the hand-off label keeps the row visible in I — the #589/#636
    over-count-safe direction. The `_gk_handoff_ops_wait_flagged` function (#636)
    already DETECTED this contradictory shape and tagged it `gk_handoff!` in the
    nudge text, but the partition itself routed it to W, making it invisible to
    the gatekeeper's I count for 2 days. The override is unconditional (not
    authority-gated) because this function is a pure label partition (#622),
    and on a reduced-authority box these rows are structurally absent.

    `own_stream` (#654): the box's OWN reduced-authority stream (its canonical
    AUTHORITY_BY_USER key, `_current_user()`), or None for a full-authority box.
    An ANSWER/DECISION/ACTION row owned by a FOREIGN stream (`_stream_owner_of`
    != own_stream) is routed to `workable` (action-only), NOT `user_waiting` —
    STREAM OWNERSHIP WINS for U routing (the ROZHODNUTÉ decision): a full-authority
    (gk) box never fields another stream's owner-question, its owning box does.
    Checked FIRST, so it beats the acceptance→W / U splits. A full box
    (own_stream=None) drops every such foreign row into I; a slice box keeps its
    OWN stream rows in its own U (owner == own_stream). SCOPED to answer/decision/
    action (the enumerated ROZHODNUTÉ reasons): needs-acceptance keeps its own
    #526/#622 routing (bare → U, sent-thread+ops-wait → W) — a foreign acceptance
    is search-excluded from the obligation set anyway, so it never reaches this
    branch on the gk box (the real leak path is answer/decision/action carrying a
    gk queue label, which have no gk-override). `stream:core`/bare/unreadable →
    `_stream_owner_of` == "" → not foreign → stays U (the box's own court)."""
    kind = owner_question(labels)
    if kind:   # #1141 slice 2: the question is decided before any hand-off
        return _question_route(labels, kind, box)
    names = _names(labels)
    handoff = [lb for lb in cli_quals.MAINTAINER_ACTION_LABELS if lb in names]
    verify = [lb for lb in cli_quals.SUBDEV_ACTION_LABELS if lb in names]
    if cli_quals._row_is_ops_wait(labels):
        if _BOUNCE in names:
            return ("I", "prio:bounce beats ops-wait: a returned bounce is the "
                         "stream's own rework (#1056)")
        if handoff:
            return ("I", "%s beats ops-wait: only the gatekeeper box can act "
                         "on a hand-off (#943)" % handoff[0])
        if "needs-acceptance" in names:
            return ("W", "needs-acceptance + ops-wait: the client thread was "
                         "sent; waiting on the client (#526)")
        if verify:
            return ("I", "%s beats ops-wait: only the owning stream can verify "
                         "the deployed change (#1053)" % verify[0])
        return "W", _W_OPS_REASON
    if not isinstance(labels, (list, tuple)):
        return "I", "labels unreadable: kept workable (the safe side)"
    if "needs-acceptance" in names:
        # Not an owner question and not ops-wait ⇒ prio:bounce overrides it
        # (#1141 slice 2: the hand-off labels no longer do).
        return ("I", "needs-acceptance is overridden by prio:bounce: "
                     "returned for the stream's rework (#507/#313)")
    if _BOUNCE in names:
        return "I", "prio:bounce: returned by the gatekeeper for rework (#313)"
    if handoff:
        return ("I", "%s: a hand-off the gatekeeper box acts on (#181/#1053)"
                % handoff[0])
    if verify:
        return ("I", "%s: verify the deployed change on a fresh PROD copy "
                     "(#1053)" % verify[0])
    return "I", "no parking label: workable"


def _c_veto(labels, names, facts):
    """What keeps a live fix from reading "done, close it", or "" (#1141
    slice 3, review round 1): unreadable labels (the vetoes cannot be
    checked), a `_C_VETO` label, a reopened ticket (ruling 1), or another fix
    still pending — merged but not released (a docs/chore change too, #1228),
    in CI, or any open linked PR."""
    if not isinstance(labels, (list, tuple)):
        return "unreadable labels"
    for label in _C_VETO:
        if label in names:
            return label
    if facts.open_work:
        return ("work remains: %s (the C set is only what close-released "
                "can close, #1435)" % facts.open_work)
    if facts.reopened:
        return ("stateReason REOPENED (the ticket was reopened; GitHub keeps "
                "that flag while it is open)")
    if facts.merged:
        return "another fix merged, not yet released"
    if facts.merged_docs:
        return "a docs/chore change merged, not yet released (#1228)"
    if facts.pipeline or facts.open_pr:
        return "an open linked PR"
    return ""


def classify(row, facts=None, box=None, number=None):
    """Return `(bucket, reason)` for ONE ticket row (a gh `--json` dict with a
    `labels` list; any other shape is handled on the safe side). Total: every
    input gets exactly one verdict — a bucket from BUCKETS, or `HIDDEN` (a
    foreign stream's owner question on the full-authority box, counted on that
    stream's box, #1141 slice 2) — and a one-line reason.

    Order (first match wins, the #1141 design order):
    1. the label partition (`_partition`): an owner question is decided here
       FIRST (U, or HIDDEN on the full-authority box) and no fact moves it;
       a plain `ops-wait` W row with `facts.wait_unbacked` is I (#1298: W
       needs a valid `Waiting-on:` line no older than 3 days);
    2. C — the fix is on main and live (`facts.on_main` DEPLOYED, or RELEASED
       when the repo declares no deploy state), unless `_c_veto` keeps it
       open: a `_C_VETO` label, unreadable labels, or another fix still
       pending (merged, in CI, or any open linked PR) (#1141 slice 3);
    3. P — an open linked PR's checks are still running;
    4. M — merged to the integration branch (#1083), on main but not on
       PROD yet (PENDING), or live with only a docs change pending (#1228);
       `prio:bounce` keeps it in I (rework was asked for), and so do an open
       `- [ ]` line or an epic (`facts.open_work`, #1559): one commit that
       names a ticket is not all of it. Another stream's ticket stays M: its
       lines are work on that stream's box;
       The old U-label veto is gone: step 1 already took every question;
    5. on a reduced-authority box `facts.handed` moves a remaining I row to gk
       (#391; a handed row parked in W stays there, as the footer counts it;
       an unbacked ops-wait row is I by step 1, so a handed one is gk).
    `facts=None` stops after the label partition — the `_partition_workable`
    contract. `Facts()` (all unknown) reproduces the label buckets + gk.
    #1213: a row whose `number` is in `box.asked` is U, whatever its labels
    say (HIDDEN, I, W): this box asked the owner about it and is waiting, and
    an owner question beats a hand-off (#1141)."""
    box = box or Box()
    labels = _labels_of(row)
    bucket, reason = _partition(labels, box)
    if bucket != "U" and _asked_here(number, box):
        return "U", ("this box asked the owner about it (a ❓ ping on #%s), so "
                     "it is waiting here (#1213; the labels said %s)"
                     % (number, bucket))
    if facts is None or bucket in ("U", HIDDEN):
        return bucket, reason
    if bucket == "W" and reason == _W_OPS_REASON and facts.wait_unbacked:
        asked = opswait.ASK in facts.wait_unbacked      # #1522: the wait is written, but nobody questioned it
        bucket, reason = "I", ("ops-wait%s: %s, so it is workable here (#1298)"
                               % ("" if asked else " with no third-party wait", facts.wait_unbacked))
    names = _names(labels)
    if facts.on_main in (DEPLOYED, RELEASED):
        veto = _c_veto(labels, names, facts)
        if not veto:
            return "C", _C_REASON[facts.on_main]
        reason += ("; the fix is on main and live, but %s keeps it open "
                   "(#1141)" % veto)
    if facts.pipeline:
        return ("P", "an open linked PR is in CI: waits for its checks "
                     "(#1141)")
    docs_wait = facts.merged_docs and facts.on_main in (DEPLOYED, RELEASED)
    if facts.merged or facts.on_main == PENDING or docs_wait:
        if facts.reopened and facts.on_main == PENDING:   # #1399 review
            reason += "; on main, but reopened: more work is owed (#1399)"
        elif _BOUNCE in names:
            reason += "; merged, but prio:bounce keeps it here (#1083)"
        elif not facts.open_work or _others(labels, box):
            return "M", (_M_MERGED if facts.merged else
                         _M_DOCS if docs_wait else _M_PENDING)
        elif facts.open_work not in reason:   # else the C veto has said it
            reason += _M_WORK % (facts.open_work, _M_WAY_OUT[box.kind])
    if facts.handed and bucket == "I" and box.kind == "slice":
        if facts.handed == "released":
            return "gk", "released: done for the stream, counted in gk (#1009)"
        return "gk", "handed off to the gatekeeper: waiting on its review (#391)"
    if bucket == "I" and facts.rot:
        reason += "; ROT: %s" % facts.rot
    return bucket, reason


def bucketize(rows, facts=None, box=None):
    """Classify a whole `{number: row}` set: `{bucket: {number: row}}` with a
    key for every name in BUCKETS and for HIDDEN, each row in EXACTLY one.
    The ONE route (#1141 slice 3) the footer, `core-quals` and `slice-quals`
    count from (via `cli_ticket_route`), so a new fact is added in `classify`
    once and every count moves with it. `facts` is a `TicketFacts`; None =
    the label partition only (the `_partition_workable` contract)."""
    box = box or Box()
    out = {b: {} for b in BUCKETS + (HIDDEN,)}
    for number, row in rows.items():
        one = None if facts is None else facts.of(number)
        out[classify(row, one, box, number=number)[0]][number] = row
    return out


def plain_ops_wait(row, box=None):
    """True when the label partition puts `row` in W as a PLAIN `ops-wait`
    park (#510), the only W verdict that needs a `Waiting-on:` line (#1298).
    `cli_ticket_facts` reads the comments of exactly these rows."""
    return _partition(_labels_of(row), box or Box()) == ("W", _W_OPS_REASON)


def _asked_here(number, box):
    """True when ticket `number` is in `box.asked` (ints; a str key too)."""
    try:
        return number is not None and int(number) in box.asked
    except (TypeError, ValueError):
        return False


@dataclass(frozen=True)
class ConflictPair:
    """One declared contradiction (#1141 slice 4): a ticket that carries a
    `left` label AND a `right` label (each a key of `_SIDES`) sends two
    opposite signals. It names no winner: `classify()` decides that."""
    name: str
    left: str
    right: str
    meaning: str


def _question_side(names, labels):
    """The owner-question labels on the row: answer/decision/action, else an
    UNSENT needs-acceptance (`owner_question`, #1141 slice 2)."""
    got = [lb for lb in _OWNER_QUESTION_LABELS if lb in names]
    if not got and owner_question(labels) == "acceptance":
        got = ["needs-acceptance"]
    return got


_SIDES = {
    "question": _question_side,
    "handoff": lambda names, _l: [lb for lb in cli_quals.MAINTAINER_ACTION_LABELS
                                  if lb in names],
    "ops-wait": lambda names, _l: [lb for lb in cli_quals.OPS_WAIT_LABELS
                                   if lb in names],
    "verify": lambda names, _l: [lb for lb in cli_quals.SUBDEV_ACTION_LABELS
                                 if lb in names],
    "bounce": lambda names, _l: [_BOUNCE] if _BOUNCE in names else [],
}

# The contradictions the #1141 analysis measured open for hours (7 days,
# open >= 3 h: question+hand-off 7, ops-wait+hand-off 23, verify+hand-off 24,
# ops-wait+question 6), plus prio:bounce + a hand-off (slice 4 design).
CONFLICT_PAIRS = (
    ConflictPair("question+handoff", "question", "handoff",
                 "an owner question AND a gatekeeper hand-off"),
    ConflictPair("ops-wait+handoff", "ops-wait", "handoff",
                 "waiting on a third party AND handed to the gatekeeper"),
    ConflictPair("verify+handoff", "verify", "handoff",
                 "returned to the stream to verify AND handed to the "
                 "gatekeeper"),
    ConflictPair("ops-wait+question", "ops-wait", "question",
                 "waiting on a third party AND on the owner"),
    ConflictPair("bounce+handoff", "bounce", "handoff",
                 "returned for rework AND handed to the gatekeeper"),
)


@dataclass(frozen=True)
class Conflict:
    """A declared pair (`name`) found on one row, with the row's `labels` of
    that pair and the verdict `classify()` gives the row: `bucket` and `why`
    (the rule that won)."""
    name: str
    labels: tuple
    bucket: str
    why: str

    def line(self, number):
        return "conflict: #%s %s → %s (%s)" % (
            number, "+".join(self.labels), self.bucket, self.why)


def _conflict_hits(labels):
    """`[(pair, labels on the row)]` for every declared pair the row carries —
    detection only, no verdict. Unreadable labels carry none."""
    if not isinstance(labels, (list, tuple)):
        return []
    names = _names(labels)
    hits = []
    for pair in CONFLICT_PAIRS:
        left = _SIDES[pair.left](names, labels)
        right = _SIDES[pair.right](names, labels)
        if left and right:
            hits.append((pair, tuple(left + right)))
    return hits


def conflicts(labels, box=None, facts=None):
    """The contradictory label pairs on one ticket (#1141 slice 4), one
    `Conflict` per `CONFLICT_PAIRS` entry it carries. REPORTED by `--explain`,
    `--conflicts` and the footer cache, never used to re-classify: each names
    the bucket and reason `classify(row, facts, box)` gives this row, so there
    is no second precedence to drift from the first."""
    hits = _conflict_hits(labels)
    if not hits:
        return []
    bucket, why = classify({"labels": labels}, facts, box)
    return [Conflict(pair.name, found, bucket, why)
            for pair, found in hits]


def conflict_tally(buckets):
    """`(count, numbers)` of the conflicts across every row of a `bucketize`
    result (HIDDEN included): the footer cache fields (`cli_ticket_route
    .record_conflicts`). `count` counts conflicts (a row can carry several),
    the number of `conflict_lines` over the same buckets; `numbers` the
    distinct tickets. The caller passes the rows it counted, the #948
    supplement included."""
    count, numbers = 0, set()
    for rows in buckets.values():
        for number, row in (rows or {}).items():
            hits = len(_conflict_hits(_labels_of(row)))
            if hits:
                count += hits
                numbers.add(int(number))
    return count, sorted(numbers)


def conflict_lines(buckets, box, facts=None):
    """The `conflict:` lines of a counted bucket set, by ticket number: what
    `--explain` prints after its row list and what `--conflicts` prints alone.
    Each names the bucket and rule `classify()` gives the row, a #948
    supplement row included (it is admitted only when classify says U)."""
    facts = facts or TicketFacts()
    counted = sorted(((number, bucket, row)
                      for bucket in BUCKETS + (HIDDEN,)
                      for number, row in (buckets.get(bucket) or {}).items()),
                     key=lambda item: int(item[0]))
    out = []
    for number, bucket, row in counted:
        out.extend(c.line(number)
                   for c in conflicts(_labels_of(row), box, facts.of(number)))
    return out


def stop_count(buckets):
    """The `--count` / `/goal` stop-proof number (#1141 ROZHODNUTÉ ruling 2):
    the I rows plus the C rows — "done, close me" is an action this box still
    owes. P waits on a machine and stays out. The ONE definition:
    `cli_ticket_route.count` and the `--explain` `count=` field both read
    it."""
    return len(buckets.get("I") or {}) + len(buckets.get("C") or {})


_SUPPLEMENT_REASON = ("a pending question ping names this ticket, which the "
                      "slice search misses (#948)")


def _cell(text):
    """One TSV cell: a tab or newline in a title would split the row."""
    return " ".join(str(text or "").split())


def explain_lines(buckets, box, facts=None, supplement=(), extras=()):
    """The `--explain` text (pure — the CLI wiring is `cli_ticket_explain`).

    `buckets` maps each bucket name to the rows the command actually COUNTED
    there (the `bucketize` result), so the totals line equals the counts; the
    per-row reason comes from `classify()` with the SAME `facts` (a
    `TicketFacts`; None = unknown). A row whose classify() bucket differs from
    where it was counted gets a `mismatch:` line — a parity break that must
    never be printed.
    `supplement` = question-map U rows the slice search misses (#948).
    `extras` = `(bucket, weight, reason, text)` footer contributions that are
    not ticket rows (ticketless ❓ pings in U);
    each prints as a `-` row and adds `weight` to its bucket's total.
    `buckets[HIDDEN]` = rows this box counts NOWHERE (#1141 slice 2): each
    prints with its reason, so a ticket is never silently missing from the
    explanation. After the row list, one `conflict:` line per contradictory
    label pair (`conflict_lines`, #1141 slice 4). The totals line always names
    I M U W gk and adds ` P=N`, ` C=N` and ` hidden=N` only when N > 0 (P and
    C show in the footer only then too), then ` count=N` (the `--count`
    number: I rows + C rows, without the extras) and ` conflicts=N` only when
    N > 0."""
    facts = facts or TicketFacts()
    supplement = set(supplement or ())
    totals = {b: len(buckets.get(b) or {}) for b in BUCKETS}
    totals[HIDDEN] = len(buckets.get(HIDDEN) or {})
    out = []
    for bucket in BUCKETS + (HIDDEN,):
        rows = buckets.get(bucket) or {}
        for number in sorted(rows, key=int):
            row = rows[number]
            title = row.get("title", "") if isinstance(row, dict) else ""
            if number in supplement:
                got, reason = bucket, _SUPPLEMENT_REASON
            else:
                got, reason = classify(row, facts.of(number), box, number=number)
            out.append("%s\t%s\t%s\t%s" % (number, bucket, reason,
                                           _cell(title)))
            if got != bucket:
                out.append("  mismatch: classify() says %s — a parity break, "
                           "report it on #1141" % got)
    for bucket, weight, reason, text in extras:
        out.append("-\t%s\t%s\t%s" % (bucket, reason, _cell(text)))
        totals[bucket] += weight
    found = conflict_lines(buckets, box, facts)
    out.extend(found)
    if facts.m_note:   # ruling 3: an accepted known limit, said out loud
        out.append("# note: the M set is partial (%s): a merged ticket may "
                   "count as I or C until the next refresh (#1141)"
                   % facts.m_note)
    shown = _ALWAYS_TOTALED + tuple(b for b in ("P", "C", HIDDEN) if totals[b])
    # count = the `--count` / stop-proof number: the I and C ROWS, never the
    # footer extras (display terms)
    count = stop_count(buckets)
    out.append("# explain: " + " ".join("%s=%d" % (b, totals[b])
                                        for b in shown)
               + " count=%d" % count
               + (" conflicts=%d" % len(found) if found else ""))
    return out
