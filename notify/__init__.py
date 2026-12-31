"""The pager, the questions and the cards of airuleset (#1648).

Three things that every session, hook and unattended job of ours shares:

  * `send()`: rings the owner's phone through Discord for the two kinds of page in `PAGE_OF`
    and logs everything else as `suppressed` (#1646);
  * the question map (`record_question`): what a session asked and nobody answered yet, which
    the footer counts in `U`;
  * the markers of the per-ticket cards and of the pages, one file each, by which a gate sees
    that a card was recorded and a page is not sent twice.

Standard library only. Public functions never raise: a missing token, no tmux or a network
error means nothing is sent, and the delivery log says why.
"""
import fcntl
import os
import re
import json
import time
import hashlib
import urllib.request

# Discord hard cap is 2000 chars per message; stay safely under it.
_MAX_CONTENT = 1900

_ENV_REL = "channels/discord/.env"
_DEDUP_DIRNAME = "autopilot-notify-sent"
_DEDUP_TTL_S = 14 * 24 * 3600
# Well under the ~255-byte NAME_MAX most filesystems enforce on a single path
# COMPONENT (ext4/xfs/btrfs) — leaves headroom for any TTL/status suffix a
# future caller might append to the sanitised key (#359).
_DEDUP_NAME_MAX = 180


# Whose window or account this is, for a name that is not a person's: the unix account of a stream
# or service, or a tmux session. `watchdog` names the owner in its log lines by it, and
# `discuss_thread_guard` takes the signature of a stream's message from it. "admin" and "stepan"
# are the accounts of the forestshop-dev box; a new box with such a name needs its own line.
STREAM_NOTIFY_OWNER = {
    "airuleset": "zbynek", "claudy": "zbynek", "admin": "zbynek", "stepan": "zbynek",
    "dominika": "zbynek",       # a tmux session, not an account: the presenter's window (#1553)
    "simap1": "zbynek", "miva1": "zbynek",
    "david1": "david", "david2": "david", "david3": "david", "david4": "david",
    "david5": "david", "david6": "david", "david7": "david", "david8": "david",
}


PROJECT_ACCOUNT_MARKER_DIR = "/etc/airuleset/project-accounts"  # = cli_account_hardening.MARKER_DIR (#1446)


def _current_user():
    try:
        import getpass
        return getpass.getuser()
    except Exception:
        return os.environ.get("USER", "")


# --- delivery log (#135): one line for every call, sent or not, with its reason; capped ---
_DELIVERY_LOG_REL = "notify-delivery.log"
_DELIVERY_LOG_CAP = 512000

# Redact anything that smells like a credential before it reaches Discord.
_SECRET_RE = re.compile(
    r"(ghp_[A-Za-z0-9]+"
    r"|github_pat_[A-Za-z0-9_]+"
    r"|AKIA[0-9A-Z]+"
    r"|xox[a-z]-[A-Za-z0-9-]+"
    r"|-----BEGIN[^\n]*"
    r"|Bearer\s+[A-Za-z0-9._-]+)")


def _claude_dir():
    return os.path.join(os.path.expanduser("~"), ".claude")


def _env_path():
    return os.path.join(_claude_dir(), _ENV_REL)


def delivery_log_path():
    return os.path.join(_claude_dir(), _DELIVERY_LOG_REL)


def _log_field(value, cap=120):
    """One log FIELD: single-line and bounded, always.

    A caller can hand this an arbitrary string — a status that turned out to
    be a whole multi-line card body is not hypothetical, it happened live
    while building this (a test fake returned the body as its status). One
    such value turns the log into something no `grep`/`tail` can read, which
    defeats the entire point of having it."""
    s = " ".join(str(value or "-").split()) or "-"
    return s[:cap]


def log_delivery(status, kind="", key="", reason=""):
    """Append ONE line about a delivery decision. Diagnostics only: every write
    is guarded, so a read-only $HOME can never turn logging into a failed
    notification. Rotated at the cap like `compact-decisions.log`."""
    path = delivery_log_path()
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        # absent / unstat-able → 0 → nothing to rotate (never an exception path)
        if os.path.isfile(path) and os.path.getsize(path) > _DELIVERY_LOG_CAP:
            os.replace(path, path + ".1")
        stamp = time.strftime("%Y-%m-%dT%H:%M:%S%z")
        with open(path, "a", encoding="utf-8") as fh:
            fh.write("%s %s kind=%s key=%s reason=%s\n"
                     % (stamp, _log_field(status, 40), _log_field(kind, 24),
                        _log_field(key, 120), _log_field(reason, 120)))
    except OSError:
        return False                 # never fatal — the notification matters more
    return True


def _read_env():
    """Parse the Discord channel .env into a dict. Tolerant of quotes / CRLF /
    comments. Returns {} if the file is absent or unreadable."""
    out = {}
    try:
        with open(_env_path(), encoding="utf-8", errors="replace") as h:
            for line in h:
                line = line.strip().lstrip("﻿")
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, _, v = line.partition("=")
                out[k.strip()] = v.strip().strip("'\"").strip().rstrip("\r")
    except OSError:
        return {}
    return out


def _clean(s):
    if s is None:
        return ""
    s = _SECRET_RE.sub("[redacted]", str(s)).replace("\r", " ").replace("\n", " ")
    s = re.sub(r"\s+", " ", s).strip()
    return s


def stream_redirect(raw_owner):
    """The person behind a tmux session or account name (`STREAM_NOTIFY_OWNER`); a name that is
    not in the table, a person's own among them, comes back as it is."""
    return STREAM_NOTIFY_OWNER.get(raw_owner, raw_owner) if raw_owner else raw_owner


# The two kinds of page that ring, each from the one account that knows: a customer's
# production is down; picture or sound is lost at an event, from dcontroller (`mcontrol`
# from 3.1.2027), which holds the plan of the events. `newlevel` on dev1 watches the shop of
# forestshop.
PAGE_OF = {"gatekeeper": "prod-", "newlevel": "prod-", "dcontroller": "lost-", "mcontrol": "lost-"}
PAGE_OWNER = "zbynek"
RELAY_ACCOUNT = "newlevel"      # posts the pages of the accounts without the bot's token (relay.py)

# #1292 (owner 8.11.2026, camera-box#1495): a production-stopping outage pages
# the owner at most once per 10 minutes per check while it lasts. A
# `page:<check>[:<anything>]` key is rewritten to `page:<check>:<epoch // 600>`
# before every gate, so the dedup marker enforces the cap whatever bucket the
# caller sends (fixed buckets, not a rolling window). The check name is matched
# case-insensitively and lowercased. A key whose check part breaks the name rule
# is left as it is, so it never matches the policy and stays suppressed. A page
# whose POST failed releases its claim, so a retry in the same window can send.
PAGE_WINDOW_S = 600
_PAGE_KEY = re.compile(r"^page:([a-z0-9][a-z0-9.-]{0,63})(?::[^\s]*)?$", re.I)


def page_dedup_key(dedup_key, now=None):
    """The canonical `page:<check>:<bucket>` key for a page key, else
    `dedup_key` unchanged."""
    mt = _PAGE_KEY.match(str(dedup_key or ""))
    if not mt:
        return dedup_key
    now = time.time() if now is None else now
    return "page:%s:%d" % (mt.group(1).lower(), int(now // PAGE_WINDOW_S))


def _page_rings(dedup_key):
    """Whether this is a page of PAGE_OF, sent by its own account or, on RELAY_ACCOUNT, with
    that account before the name (`relay.own_key`)."""
    mt, user = _PAGE_KEY.match(str(dedup_key or "")), _current_user()
    name = mt.group(1).lower() if mt else ""
    told = [(user, name)] + ([name.partition(".")[::2]] if user == RELAY_ACCOUNT else [])
    return any(n.startswith(PAGE_OF[who]) and n != PAGE_OF[who] for who, n in told if who in PAGE_OF)


def _release_failed_page(dedup_key):
    """Drop a canonical page key's marker when it records a failed send.

    Race-safe: the marker is renamed aside and dropped only if it still holds
    the failed record read first; a claim another sender took meanwhile is put
    back (`os.link` never overwrites). Best-effort and logged, never raises."""
    if not str(dedup_key or "").startswith("page:"):
        return
    path = _dedup_path(dedup_key)
    try:
        with open(path, encoding="utf-8") as fh:
            before = fh.read(200)
    except FileNotFoundError:
        return                      # no marker: nothing to release
    except OSError as exc:
        log_delivery("page-release-error", kind="python", key=dedup_key,
                     reason="read:%s" % type(exc).__name__)
        return
    if marker_delivered(dedup_key):
        return
    try:
        aside = "%s.release.%d.%s" % (path, os.getpid(), os.urandom(4).hex())
        os.rename(path, aside)
        with open(aside, encoding="utf-8") as fh:
            changed = fh.read(200) != before
        reason = "failed-marker"
        if changed:
            reason = "kept-newer-claim"
            try:
                os.link(aside, path)    # a newer claim: put it back
            except FileExistsError:
                reason = "newer-claim-already-back"
        os.unlink(aside)
        log_delivery("page-release", kind="python", key=dedup_key, reason=reason)
    except OSError as exc:
        log_delivery("page-release-error", kind="python", key=dedup_key,
                     reason="%s" % type(exc).__name__)


def notification_channel(env=None):
    """The thread of PAGE_OWNER, else the shared channel, "" without either."""
    env = _read_env() if env is None else env
    return (env.get("DISCORD_NOTIFICATION_CHANNEL_" + PAGE_OWNER.upper()) or "").strip() or \
        (env.get("DISCORD_NOTIFICATION_CHANNEL_ID") or "").strip()


def mention_prefix(env=None):
    """'<@123> ' of PAGE_OWNER from `DISCORD_MENTION_<OWNER>`, or "". A value that is a mention
    already (<@&role>, @here) stays as it is."""
    env = _read_env() if env is None else env
    val = (env.get("DISCORD_MENTION_" + PAGE_OWNER.upper()) or "").strip()
    if not val:
        return ""
    return ("<@%s> " if re.fullmatch(r"\d{5,25}", val) else "%s ") % val


def stream_qualified(name):
    """Append the box's unix user to a ping label for STREAM users
    (gatekeeper/montalu/david/miva1) so the phone can tell which stream
    speaks; personal boxes (newlevel/root) keep the plain label. The shell
    hook + watchdog project_label carry the same rule (2026-07-20)."""
    import getpass
    try:
        u = getpass.getuser()
    except Exception:
        return name
    if u in ("newlevel", "root", "airuleset", ""):
        return name
    if str(name).endswith("-" + u):
        # already stream-qualified upstream (watchdog project_label appends
        # the same suffix on stream boxes) — never double it ("odoo-erp-
        # david-david" api-error alert, 2026-07-22)
        return name
    return "%s-%s" % (name, u)


def compose_api_error_alert(project, text):
    """Build the API-error ping (Slovak, Discord markdown) from the ACTUAL error
    text Claude Code surfaced. No @mention here — send() prepends it."""
    proj = stream_qualified((_clean(project) or "?").rstrip("/").split("/")[-1] or "?")
    err = _clean(text)[:300] or "neznáma API chyba"
    return ("🛑 **%s** — API chyba, práca sa zastavila\n> %s\n"
            "> Agent sa zasekol na API chybe — pozri sa naň / skús znova."
            % (proj, err))


def compose_healthz_alert(host, error, since_text):
    """#1005 — presenter AI-health outage alert (Slovak, ONE line). Fired by
    watchdog job 47 when a declared `/healthz.ai.connected` reads false for >= 2
    consecutive samples. `host` = the probe name (presenter-snv / presenter-pp),
    `error` = the `.ai.error` text (may be None → generic detail), `since_text` =
    a human 'od …' timestamp of the first down sample. `_clean` collapses any
    newline so the body is genuinely one line. No @mention here — send()
    prepends it (owner-scoped delivery, #710)."""
    h = _clean(host) or "?"
    err = _clean(error) or "(bez detailu)"
    return ("🛑 **presenter %s** — AI pomocník je odpojený (od %s): %s"
            % (h, _clean(since_text) or "?", err))


def compose_healthz_recovery(host):
    """#1005 — the short recovery line paired with `compose_healthz_alert`:
    fired ONCE when a previously-alerted host's `/healthz.ai.connected` reads
    true again (Slovak, one line). No @mention here — send() prepends it."""
    return "✅ **presenter %s** — AI pomocník je opäť pripojený" % (_clean(host) or "?")


def compose_oauth_block_alert(project, loc, nudges):
    """#662 — the PERSISTENT interactive-/login escape-valve alert (Slovak,
    Discord markdown). Fired by watchdog job 1 ONLY when an error needing an
    interactive `/login` (`_needs_interactive_login`: a genuine
    `access token has been revoked`, or a "Login expired"/"Not logged in ·
    Please run /login") survived every one of the `nudges` automatic resume
    attempts — i.e. the #602 self-heal (fresh token on disk) provably did NOT
    land, so this is a non-self-healing AUTH block needing a MANUAL `/login`.
    Keyed `oauthblock:`. #662 kept this OUTSIDE the #546 apierr family (like
    `acctblock:`) so it would never be swallowed; #676 (owner ruling
    2026-08-24) REVERSED that — a 401 OAuth-revoke is NORMAL subscription-
    switching by the Claude project + watchers, not an incident, so the
    `oauthblock:` class is now in `SUPPRESSED_ALERT_PREFIXES`: this body is
    still COMPOSED and passed to send(), but send() suppresses the Discord PING
    (the machine channel keeps the signal — watchdog journal + the `suppressed`
    delivery-log line; the silent auto-resume is untouched). `loc` names the
    session/pane. No @mention here — send() prepends it."""
    proj = stream_qualified((_clean(project) or "?").rstrip("/").split("/")[-1] or "?")
    where = _clean(loc) or "?"
    return ("⛔ **%s** — session (%s) potrebuje manuálny `/login` (odvolaný token "
            "alebo vypršané prihlásenie) a automatické obnovenie ZLYHALO — po "
            "%d× automatickom pokuse o obnovu sa stále nevie prihlásiť. Toto "
            "NEMÁ automatický reset: prihlás sa prosím v tejto session, inak "
            "coverage tejto slučky ďalej stojí." % (proj, where, int(nudges)))


def compose_stuck_owner_alert(project, loc, sweeps):
    """#662 — the STRUCTURAL persistent-stuck owner alert (Slovak, Discord
    markdown). Fired by the goal lane sweep when one_glance's `stuck` verdict
    (armed /goal + 0 workers + backlog waiting + idle over threshold) held for
    `sweeps` consecutive ~1-min sweeps — long enough that the session did NOT
    revive despite the bounded keystroke lane-nudge recovery (a dead /
    login-dialog-covered session a `continue` cannot bring back). Keyed
    `stuckalert:`. #688 (owner ruling 2026-08-25) added that key to
    `SUPPRESSED_ALERT_PREFIXES` — the structural `stuck` verdict is a heuristic
    that fires on many non-human-needed states, so this body is still COMPOSED
    and passed to send(), but send() suppresses the Discord PING (the machine
    channel keeps the signal — watchdog journal + the `suppressed` delivery-log
    line; the keystroke auto-recovery is untouched), exactly like the sibling
    `oauthblock:` alarm (#676). No @mention here — send() prepends it."""
    proj = stream_qualified((_clean(project) or "?").rstrip("/").split("/")[-1] or "?")
    where = _clean(loc) or "?"
    return ("⛔ **%s** — /goal slučka ZAMRZLA: %d× po sebe (~1 min/kontrola) "
            "0 workerov, tikety čakajú a session sa nehýbe (%s). Sama sa "
            "neoživila — pravdepodobne treba manuálny zásah (napr. `/login`, "
            "reštart session alebo zatvorenie dialógu). Coverage tejto slučky "
            "stojí, pozri sa na ňu prosím." % (proj, int(sweeps), where))


# --- dedup ---------------------------------------------------------------
def _dedup_dir():
    return os.path.join(_claude_dir(), _DEDUP_DIRNAME)


def _dedup_path(key):
    """The marker FILE for `key` — always a single, filesystem-safe filename.

    `key` is sanitised to `[A-Za-z0-9._#-]` first, same as ever. When that
    sanitised form would exceed `_DEDUP_NAME_MAX` bytes, the RAW key is
    hashed instead (#359): `os.open(..., O_CREAT | O_EXCL)` in
    `_dedup_claim` raises `OSError` (`ENAMETOOLONG`) once a filename crosses
    the filesystem's real NAME_MAX (~255 bytes), and `_dedup_claim`'s own
    deliberate `except OSError: return True` fail-open then turns THAT into
    "first attempt, send it" on EVERY call for that key — the marker never
    reaches disk, so dedup silently never happens for it. Confirmed to be a
    LIVE, currently-reachable trigger, not just a theoretical one:
    `card-unreported`'s own dedup_key joins the FULL `pingable` list
    (unlike its `shown`/`more` DISPLAY text, which `CARD_MAX_LISTED`
    truncates) — a repo with ~40+ unreported closed tickets already crosses
    this module's own threshold. A sha256 hex digest is itself pure
    `[a-f0-9]`, so it needs no further sanitisation. The `long-` prefix
    could in principle collide with a SHORT key that is *itself* literally
    spelled `long-<64 lowercase hex chars>` — no real caller in this repo
    composes a key anywhere near that shape, so this is unreachable in
    practice, not impossible in the abstract. Every existing short key (the
    overwhelming majority — a `<repo>#<issue>` card, a session/pid-keyed
    watchdog key) resolves to EXACTLY the same path it always has; only a
    key long enough to be unsafe on disk in the first place is affected. A
    key that used to sanitise into the (181..255)-byte window worked fine
    before this fix (a valid, if fragile, on-disk marker) and gets a NEW
    hashed path after it — the old marker is orphaned, costing at most one
    duplicate notification within its dedup window before the new hashed
    marker takes over; self-healing, never a permanent loss of dedup."""
    safe = re.sub(r"[^A-Za-z0-9._#-]", "_", str(key))
    if len(safe) > _DEDUP_NAME_MAX:
        digest = hashlib.sha256(str(key).encode("utf-8", "replace")).hexdigest()
        safe = "long-%s" % digest
    return os.path.join(_dedup_dir(), safe)


def _dedup_claim(key):
    """Atomically claim `key`. Returns True if THIS call is the first (send it),
    False if it was already sent (skip — dedup hit). Best-effort: any error claims
    (better a possible double-send than dropping the user's requested message)."""
    if not key:
        return True
    d = _dedup_dir()
    try:
        os.makedirs(d, exist_ok=True)
        _prune_dedup(d)
        fd = os.open(_dedup_path(key), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        os.write(fd, str(time.time()).encode())
        os.close(fd)
        return True
    except FileExistsError:
        return False
    except OSError:
        return True


def _dedup_mark_status(key, status):
    """Record the TERMINAL delivery status in the marker (#135).

    `_dedup_claim` writes the marker BEFORE the POST — it has to, or a racing
    duplicate could double-post — so marker PRESENCE proves a claim, never a
    delivery. Writing the outcome afterwards is what turns the marker into an
    artifact the #134 gate / backstop / suppression can key on. Best-effort:
    a marker that cannot be updated keeps its claim and simply reads as
    legacy (see `marker_delivered`). Returns whether the marker really
    reached disk, so a caller counting artifacts counts writes that
    happened rather than writes attempted."""
    if not key:
        return False
    try:
        with open(_dedup_path(key), "w", encoding="utf-8") as fh:
            fh.write("%s %s" % (time.time(), status))
    except OSError:
        return False
    return True


def marker_delivered(key):
    """True when `key`'s marker records a message that actually REACHED
    Discord.

    Three states, deliberately distinguished:
      * no marker              → False (nothing was ever claimed)
      * marker says 'sent' / 'suppressed' (#1137 owner policy) → True
      * marker says anything else that is a KNOWN failure → False

    A LEGACY marker (a bare timestamp, written before #135) reads as
    DELIVERED. Every marker on every managed box predates this change, and
    reading them as undelivered would make the whole existing history look
    failed and flood the user with false alerts on the first deploy."""
    if not key:
        return False
    try:
        with open(_dedup_path(key), encoding="utf-8") as fh:
            body = fh.read(200).strip()
    except OSError:
        return False
    parts = body.split()
    if len(parts) < 2:
        return True                  # legacy: timestamp only
    # #1137: an owner-policy `suppressed` send is a DELIVERED decision (nothing
    # will ever POST it), so no gate keeps re-asking for it.
    return parts[1] in ("sent", "suppressed")


# --- the autopilot worker's evidence block (#134) --------------------------
# Two facts below come from reading 339 REAL evidence blocks (extracted from
# 5,180 subagent transcripts), not from the template in
# `agents/autopilot-worker.md` — a parser written against the template alone
# is wrong on both:
#
#   * `merge_sha:` is frequently NOT a sha. Real values include
#     "NOT MERGED — dispatch = STOP-at-green-PR (autorita FULL, ...)" and
#     "STOPPED: DYNAX eshop in maintenance (HTTP 503) — hard blocker".
#     Requiring the value to START with hex is what keeps every downstream
#     check off a worker that correctly did not merge.
#   * `issue_state:` mixes closed and open in one line, with or without the
#     `=`, in either case, and its parentheticals mention OTHER issue
#     numbers: "#109=closed (auto-closed by Closes #109 at 15:18:14Z on the
#     #133 merge)". A scan for "any #N near the word closed" claims #133,
#     which this worker never closed. The state word must sit directly
#     against its own #N.
# A merge is claimed when the value STARTS with a sha, or when a sha sits
# right behind an issue number — the batch shape, which the corpus replay
# caught the first rule missing on 6 real merges:
#     merge_sha: #133 = 2223f12 (feature) ; #134 = 4d56813 (docs)
#     merge_sha: #82 test:3c280b2[red]→fix:246dc57[green]; #81 …
# Measured over all 339 blocks: 213/213 genuine merges detected, 0 false
# positives. The rejected alternative scored identically but decided by the
# ABSENCE of a negative-marker list ("NOT MERGED", "n/a", "STOPPED", …) —
# safety resting on an enumeration, so a new phrasing that happened to carry
# a sha would make the gate demand a card for a ticket that never merged.
# Requiring a sha ATTACHED TO AN ISSUE NUMBER is positive evidence instead,
# and needs no list to stay correct.
_MERGE_SHA_LINE_RE = re.compile(r"^\s*merge_sha\s*:(.*)$", re.I | re.M)
_SHA_HEAD_RE = re.compile(r"^\s*[0-9a-f]{7,40}(?![0-9a-z])")
_SHA_PER_ISSUE_RE = re.compile(r"#\d+.{0,12}?\b[0-9a-f]{7,40}\b")
_ISSUE_STATE_LINE_RE = re.compile(r"^\s*issue_state\s*:(.*)$", re.I | re.M)
_CLOSED_RE = re.compile(r"#(\d+)\s*=?\s*(closed|open)\b", re.I)


def parse_worker_evidence(text):
    """What an autopilot worker's FINAL MESSAGE claims.

    Returns `{"merged": bool, "closed": [int, ...]}` — the issues it says it
    CLOSED via a real merge. Never raises; anything unrecognised yields the
    inert answer, because every consumer of this treats "cannot tell" as
    "say nothing" rather than as a finding."""
    if not isinstance(text, str) or not text:
        return {"merged": False, "closed": []}
    merged = any(_SHA_HEAD_RE.match(m.group(1))
                 or _SHA_PER_ISSUE_RE.search(m.group(1))
                 for m in _MERGE_SHA_LINE_RE.finditer(text))
    closed, seen = [], set()
    for m in _ISSUE_STATE_LINE_RE.finditer(text):
        for num, state in _CLOSED_RE.findall(m.group(1)):
            if state.lower() != "closed":
                continue
            n = int(num)
            if n not in seen:
                seen.add(n)
                closed.append(n)
    return {"merged": merged, "closed": closed}


def repo_name_for(cwd, run=None):
    """The GitHub repo NAME for `cwd`, from its `origin` remote — never the
    directory basename.

    The live trap this exists for: marek's checkout was
    `~/devel/forestshop/parovanie_produktov` (underscore) while every card
    marker is keyed `parovanie-produktov` (hyphen), because
    `_notify_run_card` keys on the `--repo` argument. A directory-derived key
    matches nothing and would make every ticket look unreported.

    Returns "" when it cannot be determined — unmeasurable, never a guess."""
    import subprocess
    argv = ["git", "-C", str(cwd), "remote", "get-url", "origin"]
    try:
        if run is not None:
            out = run(argv)
        else:
            r = subprocess.run(argv, capture_output=True, text=True, timeout=6)
            out = r.stdout if r.returncode == 0 else None
    except (OSError, subprocess.SubprocessError):
        return ""
    if not out:
        return ""
    url = out.strip().rstrip("/")
    if url.endswith(".git"):
        url = url[:-4]
    return url.replace(":", "/").split("/")[-1]


# --------------------------------------------------------------------------- #
# #187 -- repo resolution when a command's own text moves the shell to a
# DIFFERENT directory than the PreToolUse payload's static `cwd`.
#
# THE PROBLEM. `repo_name_for(cwd)` trusts the payload's `.cwd` field, fixed
# at dispatch time. A worker explicitly dispatched to operate on a sibling
# checkout (the documented "REPO PATH is different from session cwd" shape
# in agents/autopilot-worker.md) runs every Bash call as `cd <path> &&
# <command>` -- the payload's cwd never reflects that `cd`, so a hook that
# keys off it alone gates against the WRONG repo's marker namespace.
#
# THE FIX. Trust a `cd <path> &&`/`cd <path>;` ONLY when it is the very
# FIRST STATEMENT of the whole command (anchored at string position 0), and
# only when that path resolves to a real git repo with an `origin` remote
# -- never a bare guess. Falls back to `cwd` unchanged otherwise, so a
# command with no such prefix (the overwhelming majority) sees zero
# behavior change.
#
# ADVERSARIAL-REVIEW HISTORY (both against the SAME earlier draft, which
# scanned for a `cd` preceded by ANY `;`/`&`/`|` ANYWHERE in the text, with
# quoted spans stripped first):
#   CRITICAL -- a `cd /path && ...` literal sitting inside a HEREDOC BODY
#   (not a quoted span -- quote-stripping cannot see it) was misread as a
#   real statement boundary. Reachable via ordinary commit-message prose
#   (e.g. quoting a runbook recipe), and because `design_gate.required_refs`
#   ALSO uses the resolved directory for the #206 gh-issue-state exemption,
#   this could silently DISABLE the design gate if the spoofed repo happens
#   to have the same issue number already closed.
#   WARNING -- the quote-stripping itself regressed the LEGITIMATE case: a
#   `cd "/path with spaces"` no longer resolved at all, since the quoted
#   path was blanked along with the injection vector it defended against.
#
# THE ANCHOR FIX. Requiring `cd` to be the command's own FIRST token makes
# both findings structurally impossible at once: nothing (a heredoc body, a
# quoted argument, an earlier statement) can ever appear before position 0,
# so no scan-anywhere heuristic is needed, and no quote-stripping is needed
# either -- a quoted `cd` ARGUMENT is now parsed directly instead of being
# destroyed. This also tracks real bash semantics exactly: if the command
# genuinely begins with `cd X &&`, bash really does execute that cd first.
#
# KNOWN, ACCEPTED GAPS (documented, not fixed here -- same coverage limit
# `resolve_work_cwd` already had before this ticket, never a NEW one):
# `cd X<newline>git commit` (multi-line), `(cd X && git commit)` (subshell),
# and `git -C X commit` (no `cd` at all) are not detected -- each falls
# back to `cwd` unchanged, the safe default. Extending coverage to those
# shapes needs a deliberately more permissive parse, which trades directly
# against the attack surface this fix just closed -- a decision for a
# follow-up, not bundled into a security fix.
# --------------------------------------------------------------------------- #

_STMT_BOUNDARY = r"(?:^|[;&|]|&&)"
_GIT_COMMIT_CMD_RE = re.compile(
    _STMT_BOUNDARY + r"\s*(?:sudo\s+|env\s+)?git\s+commit\b")
_CD_PREFIX_RE = re.compile(
    r"""^\s*cd\s+(?:"([^"]*)"|'([^']*)'|(\S+))\s*(?:&&|;)""")
# #436-review MINOR (fresh-context adversarial review, live-triggered): a
# SECOND top-level `cd` statement anywhere after the first one means `cmd`
# is a compound command with MORE THAN ONE cd-scoped segment (this became
# practically reachable only once `post-record-design-comment.sh` started
# passing commands built from #208's own multi-`gh issue comment`-invocation
# support -- `cd /B && gh issue comment 5 ...; cd /A && gh issue comment 7
# ...` -- something `block-commit-without-design.sh`'s single-`git commit`
# caller never produces). Trusting only the FIRST `cd` there silently
# resolves EVERY invocation to the WRONG repo for every segment after the
# first, rather than the safe "fall back to cwd" a genuinely ambiguous
# command deserves. `_LATER_CD_RE` matches ANY later `cd` starting a fresh
# top-level statement; finding one refuses the whole resolution (falls back
# to `cwd`, same as having no `cd` at all) rather than guessing which
# invocation the trusted first `cd` was actually meant for.
_LATER_CD_RE = re.compile(r"(?:&&|;|\|)\s*cd\s+")


def resolve_work_cwd(cmd, cwd, run=None, trigger_re=None):
    """The directory whose repo `cmd` actually operates on -- a `cd <path>
    &&`/`cd <path>;` that is the very FIRST statement of `cmd` overrides
    `cwd` (#187) when, and only when, that path is a real, resolvable git
    repo AND `cmd` contains a TRIGGERING invocation somewhere -- `git
    commit` by default (`block-commit-without-design.sh`'s own use case),
    or `trigger_re` when a DIFFERENT caller needs a different anchor (#436
    -- `post-record-design-comment.sh` passes its own `gh issue comment`
    trigger, since its whole command shape never contains `git commit` at
    all). Never guesses: no leading `cd`, no trigger match anywhere in
    `cmd`, a `cd` target that isn't a git repo, OR a SECOND top-level `cd`
    statement anywhere later in `cmd` (#436-review -- an ambiguous
    multi-segment command is refused, never resolved from only the first
    segment's `cd`) all fall through to `cwd` unchanged. Anchoring to the
    command's own start (not "a cd preceded by any boundary character
    anywhere") is deliberate -- see the module comment for the
    adversarial-review history that shape closes; a custom `trigger_re`
    changes ONLY which command this function bothers to resolve for -- the
    SAME anchored, injection-hardened `_CD_PREFIX_RE.match()` (string-start
    only) runs for every caller, unchanged."""
    trigger = trigger_re if trigger_re is not None else _GIT_COMMIT_CMD_RE
    if isinstance(cmd, str) and cmd and trigger.search(cmd):
        m = _CD_PREFIX_RE.match(cmd)
        if m and not _LATER_CD_RE.search(cmd, m.end()):
            path = m.group(1) or m.group(2) or m.group(3) or ""
            path = os.path.expanduser(path)
            if path and path != cwd and repo_name_for(path, run=run):
                return path
    return cwd


# --------------------------------------------------------------------------- #
# #220 -- the SubagentStop-side counterpart of #187 above: neither
# subagent-stop-check-design.sh nor subagent-stop-check-run-card.sh has a
# command to scan a `cd` prefix out of (SubagentStop only ever sees `cwd`
# and the worker's own final message, never the commands it ran along the
# way). The worker evidence-block template already REQUIRES a
# `pr: #<N> <url>` line for every issue it merged -- by the time SubagentStop
# fires, that URL is the ground truth for which repo the work actually
# landed in, unlike the payload's static, dispatch-time cwd.
# --------------------------------------------------------------------------- #

_PR_LINE_RE = re.compile(r"^\s*pr\s*:(.*)$", re.I | re.M)
# Adversarial-review finding (WARNING 4): a repo-ROOT URL (no /pull/N path
# segment following it -- e.g. parenthesised, comma-separated, or ending a
# sentence) had its terminator absorb the trailing punctuation into the
# captured repo name (`dantesync)`, `dantesync,`, `dantesync.`), which
# false-blocked a compliant worker whose card was genuinely delivered
# under the clean key. The terminator set now also stops on common prose
# punctuation around a bare URL, not just a path separator/whitespace/EOL.
_GH_REPO_URL_RE = re.compile(
    r"github\.com[:/]([^/\s'\"]+)/([^/\s'\"]+?)(?:\.git)?"
    r"(?:[/#?).,\]},;:!`]|\s|$)")


def repo_from_pr_line(text):
    """The repo named by an evidence block's own `pr: #<N> <url>` line's
    GitHub URL -- "" when there is no such line, or no GitHub URL in it.
    Never guesses beyond what the URL itself says."""
    if not isinstance(text, str) or not text:
        return ""
    for m in _PR_LINE_RE.finditer(text):
        gm = _GH_REPO_URL_RE.search(m.group(1))
        if gm:
            return gm.group(2)
    return ""


def resolve_repo_key(cwd, msg=None, run=None):
    """The repo key a SubagentStop hook should use -- preferring the
    evidence block's own `pr:` line (#220) over the payload's static `cwd`
    when `msg` carries one. Falls back to `repo_name_for(cwd)` unchanged
    for a worker with no `pr:` line (a genuinely unmerged report, or one
    whose session cwd already matches the work repo)."""
    if msg:
        r = repo_from_pr_line(msg)
        if r:
            return r
    return repo_name_for(cwd, run=run)


def card_marker_numbers(name):
    """Every issue NUMBER that has a run-card marker for repo `name` — the
    same `<name>#<digits>` prefix `newest_delivered_card` scans, returning
    the set of numbers rather than a single mtime (#182). A marker's
    DELIVERED status is not checked here: a caller deciding whether to clear
    a STALE marker (one from a ticket that has since REOPENED) needs to know
    it exists at all, delivered or merely claimed — a claimed-but-failed
    marker for a reopened ticket is exactly as stale as a delivered one."""
    if not name:
        return set()
    prefix = re.sub(r"[^A-Za-z0-9._#-]", "_", str(name)) + "#"
    d = _dedup_dir()
    out = set()
    try:
        names = os.listdir(d)
    except OSError:
        return out
    for fname in names:
        if not fname.startswith(prefix):
            continue
        tail = fname[len(prefix):]
        if tail.isdigit():
            out.add(int(tail))
    return out


def forget_marker(key):
    """Drop a marker so its issue's NEXT card claims fresh (#182: a
    REOPENED ticket's second fix must not stay deduped against its FIRST
    close's card forever). Thin, PUBLIC wrapper over `_dedup_release` — the
    exact same best-effort delete `send()` already uses when a claim
    provably never sent."""
    _dedup_release(key)


def _dedup_release(key):
    """Drop a claim so a FAILED send can be retried (a network error must not
    permanently suppress the user's requested card)."""
    if not key:
        return
    try:
        os.remove(_dedup_path(key))
    except OSError:
        pass


def _prune_dedup(d):
    now = time.time()
    try:
        for name in os.listdir(d):
            p = os.path.join(d, name)
            try:
                if now - os.path.getmtime(p) > _DEDUP_TTL_S:
                    os.remove(p)
            except OSError:
                pass
    except OSError:
        pass


# --- the questions nobody answered yet ---------------------------------------
# One entry per session (its newest question) and one per notice of an unattended tool
# (`cli_owner_notice`). Local to the account. An entry stays until a person answers in the
# session (`watchdog.prune_answered_questions`) or the tool takes its notice back, however old
# it is; only the cap below drops the oldest.
_QUESTIONS_REL = "discord-questions.json"
_QUESTIONS_MAX = 200
_QUESTION_TEXT_MAX = 1200             # characters of `question`, the text on one line
_QUESTION_BLOCK_MAX = 1800            # characters of `block`, the text with its lines


def _questions_path():
    return os.path.join(_claude_dir(), _QUESTIONS_REL)


def load_questions(path=None):
    """{key: {session, cwd, ts, question, block, tracked}}. {} on any error."""
    path = path or _questions_path()
    try:
        with open(path, encoding="utf-8") as h:
            d = json.load(h)
            return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def change_questions(change, path=None):
    """Hand the map to `change`, which alters it, and write it back. No other process gets in
    between: every session's Stop hook, the watchdog and the tools write it. When `change`
    returns False nothing is written. True when it was. A map that cannot be read as one is put
    aside as `….broken`, it may hold questions nobody answered."""
    path = path or _questions_path()
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path + ".lock", "a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            d = load_questions(path)
            if not d and os.path.exists(path) and os.path.getsize(path) > 2:
                os.replace(path, path + ".broken")
                log_delivery("broken-map", kind="question", reason="put aside: %s.broken" % path)
            if change(d) is False:
                return False
            tmp = path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as h:
                json.dump(d, h)
            os.replace(tmp, path)
            return True
    except OSError:
        return False


def record_question(session, cwd, question, now=None, path=None):
    """The question `session` (its id) asks in `cwd` now; an older one of it goes. True on success.

    Kept as `question` (one line, for lists) and `block` (as it was written, for reading and
    answering). The number of the ticket that tracks it is read before the caps, because it
    stands on the last line (#1218)."""
    session, text = str(session or "").strip(), str(question or "").strip()
    if not session:
        return False
    entry = {
        "session": session, "cwd": str(cwd or ""), "ts": int(time.time() if now is None else now),
        "question": " ".join(text.split())[:_QUESTION_TEXT_MAX], "block": text[:_QUESTION_BLOCK_MAX]}
    tracked = __import__("question_attribution").tracked_ticket(text)
    if tracked is not None:
        entry["tracked"] = tracked

    def change(d):
        for key in [k for k, v in d.items() if not isinstance(v, dict) or str(v.get("session") or "") == session]:
            del d[key]
        d["suppressed:" + session] = entry
        for key in sorted(d, key=lambda k: _number(d[k].get("ts")))[:-_QUESTIONS_MAX]:
            del d[key]
    return change_questions(change, path)


def _number(value):
    return value if isinstance(value, (int, float)) else 0


def drop_question(key, path=None, only=None):
    """Remove one answered or obsolete entry; False when there was none. With `only` it goes only
    while it still is that entry: the session may have asked something new meanwhile."""
    def change(d):
        if key not in d or only is not None and d[key] != only:
            return False
        del d[key]
    return change_questions(change, path)


# --------------------------------------------------------------------------- #
# #558 -- episode dedup with hysteresis for chronic-condition alerts (546
# lane 2). An OPT-IN primitive a chronic-condition caller consults BEFORE
# send(): it decides open/hold/clearing/recover/quiet and NEVER posts, so a
# chronic condition alerts ONCE per onset + ONE recovery (never the 546
# `burn-alert:<hour>` per-bucket re-page) and clearing needs N consecutive
# healthy passes (hysteresis), not one flicker. Deliberately SEPARATE from
# send() -- send() stays byte-identical, so this can never suppress a
# legitimate ❓/✅ (the exact concern that deferred lane 2 out of 546 lane 1).
# 546 lane 1 already suppressed the CURRENT chronic classes at the send()
# chokepoint; this is the mechanism 546 lane 2 asked for ("the shared throttle
# gains hysteresis") for any FUTURE or remaining chronic alert. The consuming
# wiring (repo_health net-drift/stuck-main) is tracked in issue #560 so this
# opt-in primitive is never orphaned as unconsumed dead code.
# --------------------------------------------------------------------------- #
_EPISODES_REL = "notify-episodes.json"
EPISODE_CLEAR_AFTER = 3               # default consecutive healthy passes to clear
EPISODE_MAX_AGE_S = 30 * 24 * 3600    # age-reap a stuck-open episode whose caller
                                       # stopped observing it (so the per-key store
                                       # never grows unbounded — #519/#531 discipline)


def _episodes_path():
    return os.path.join(_claude_dir(), _EPISODES_REL)


def load_episodes(path=None):
    """The condition_key -> {active, healthy_streak, opened_at, last_seen} map.
    {} on any error (fail toward alerting, never raise)."""
    path = path or _episodes_path()
    try:
        with open(path, encoding="utf-8") as h:
            d = json.load(h)
            return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_episodes(d, path=None):
    path = path or _episodes_path()
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as h:
            json.dump(d, h)
        os.replace(tmp, path)
        return True
    except OSError:
        return False


def _prune_episodes(store, now):
    """Drop malformed entries and any episode not observed in
    `EPISODE_MAX_AGE_S` — a caller that stopped calling the gate (its job was
    removed) must not leak a record forever. A FUTURE `last_seen` (clock skew)
    is KEPT (the #519 safe direction — `now - last` goes negative, never
    exceeds the max age). Never raises."""
    for k in list(store.keys()):
        v = store.get(k)
        if not isinstance(v, dict):
            store.pop(k, None)
            continue
        try:
            last = float(v.get("last_seen", 0) or 0)
        except (TypeError, ValueError):
            last = 0.0
        if now - last > EPISODE_MAX_AGE_S:
            store.pop(k, None)


def episode_gate(condition_key, healthy, clear_after=None, now=None, path=None):
    """Decide what a chronic-condition caller should do THIS pass (#558).

    Call it on EVERY pass (healthy or not) with a stable `condition_key` and a
    boolean `healthy` (True = the condition is absent this pass). Returns:
      * "open"     — first unhealthy pass of a new episode -> SEND the onset alert
      * "hold"     — the condition persists -> send NOTHING (no per-pass re-page)
      * "clearing" — a healthy pass, fewer than `clear_after` in a row -> hysteresis, send NOTHING
      * "recover"  — `clear_after` consecutive healthy passes -> SEND ONE recovery message
      * "quiet"    — no active episode and healthy -> nothing to do

    OPT-IN and side-effect-free w.r.t. Discord: it only DECIDES + updates its
    own JSON store; the caller does the sending, so `send()` is untouched.
    Best-effort/fail-safe: an unreadable/unwritable store degrades toward
    ALERTING (a fresh unhealthy pass reads "open"), never raises, never
    silently swallows an alert. A falsy `condition_key` can't be tracked, so it
    fails the same way (unhealthy -> "open", healthy -> "quiet")."""
    now = time.time() if now is None else now
    try:
        clear_after = (EPISODE_CLEAR_AFTER if clear_after is None
                       else int(clear_after))
    except (TypeError, ValueError):
        clear_after = EPISODE_CLEAR_AFTER   # non-numeric -> default (never raise)
    if clear_after < 1:
        clear_after = 1
    if not condition_key:
        return "open" if not healthy else "quiet"
    store = load_episodes(path)
    _prune_episodes(store, now)
    rec = store.get(condition_key)
    active = bool(rec.get("active")) if isinstance(rec, dict) else False

    if not healthy:
        if not active:
            store[condition_key] = {"active": True, "healthy_streak": 0,
                                    "opened_at": now, "last_seen": now}
            _save_episodes(store, path)
            return "open"
        rec["healthy_streak"] = 0
        rec["last_seen"] = now
        store[condition_key] = rec
        _save_episodes(store, path)
        return "hold"

    # healthy this pass
    if not active:
        if isinstance(rec, dict):        # stale/cleared leftover -> tidy it
            store.pop(condition_key, None)
            _save_episodes(store, path)
        return "quiet"
    try:
        streak = int(rec.get("healthy_streak", 0) or 0) + 1
    except (TypeError, ValueError):
        streak = 1
    rec["last_seen"] = now
    if streak >= clear_after:
        store.pop(condition_key, None)   # episode closed
        _save_episodes(store, path)
        return "recover"
    rec["healthy_streak"] = streak
    store[condition_key] = rec
    _save_episodes(store, path)
    return "clearing"


def _discord_api(token, method, url_path, payload=None):
    """One Discord REST call (GET/PATCH/…). Returns the decoded JSON body
    (dict; {} for an empty body) on success, None on any failure. Same
    User-Agent requirement as _post_discord. Never raises."""
    try:
        req = urllib.request.Request(
            "https://discord.com/api/v10/" + url_path,
            data=None if payload is None else json.dumps(payload).encode(),
            method=method,
            headers={"Authorization": "Bot " + token,
                     "Content-Type": "application/json",
                     "User-Agent": "DiscordBot (https://github.com/zbynekdrlik/airuleset, 1.0)"})
        body = urllib.request.urlopen(req, timeout=6).read()
        return json.loads(body) if body else {}
    except Exception:
        return None


def bot_token(env=None):
    env = _read_env() if env is None else env
    return env.get("DISCORD_BOT_TOKEN", "") or ""


# --- send ----------------------------------------------------------------
# Discord's flag for a message without a preview card per link: a page shows its own text.
SUPPRESS_EMBEDS = 1 << 2


def _post_discord(token, channel, content):
    """POST one message to one channel or thread; True when Discord took it. Cloudflare refuses
    the default "Python-urllib/*" agent (403, "error code: 1010"), a DiscordBot one passes."""
    try:
        req = urllib.request.Request(
            "https://discord.com/api/v10/channels/%s/messages" % channel,
            data=json.dumps({"content": content,
                             "flags": SUPPRESS_EMBEDS}).encode(),
            method="POST",
            headers={"Authorization": "Bot " + token,
                     "Content-Type": "application/json",
                     "User-Agent": "DiscordBot (https://github.com/zbynekdrlik/airuleset, 1.0)"})
        urllib.request.urlopen(req, timeout=6).read()
        return True
    except Exception:
        return False


def send(body, env=None, owner=None, dedup_key=None, dry_run=False):
    """Ring PAGE_OWNER's phone for a page of PAGE_OF; anything else is logged and not sent.

    A page comes at most once per check and 10 minutes (`page_dedup_key`). Returns `sent`,
    `dedup`, `error`, `no-config` or `dry-run`; `suppressed` for what is no page, whose marker
    `marker_delivered` counts as delivered, so no gate and no job asks for it again. `owner` is
    whom the caller found the news to concern: it stands in the log."""
    dedup_key = page_dedup_key(dedup_key)
    if not _page_rings(dedup_key):
        if not dry_run:
            if dedup_key:
                _dedup_claim(dedup_key)
                _dedup_mark_status(dedup_key, "suppressed")
            log_delivery("suppressed", kind="no-page", key=dedup_key or "", reason="owner=%s" % (owner or "-"))
        return "suppressed"
    env = _read_env() if env is None else env
    text = (mention_prefix(env) + (body or ""))[:_MAX_CONTENT]
    if dry_run:
        print(text)
        return "dry-run"
    _release_failed_page(dedup_key)
    token, channel = bot_token(env), notification_channel(env)
    if not token:                     # #1621: the account of this computer that has it posts it
        status, why = __import__("notify.relay", fromlist=["x"]).ask(
            # `owner` for an account that still runs 1.26.0 or older, its relay asks for one
            {"key": dedup_key, "body": (body or "")[:_MAX_CONTENT], "owner": PAGE_OWNER})
        log_delivery(status, kind="relay", key=dedup_key, reason=why)
        return status
    if not channel:
        log_delivery("no-config", kind="page", key=dedup_key, reason="no-channel")
        return "no-config"
    if not _dedup_claim(dedup_key):
        log_delivery("dedup", kind="page", key=dedup_key, reason="already-claimed")
        return "dedup"
    status = "sent" if _post_discord(token, channel, text) else "error"
    _dedup_mark_status(dedup_key, status)
    log_delivery(status, kind="page", key=dedup_key, reason="" if status == "sent" else "post-failed")
    return status
