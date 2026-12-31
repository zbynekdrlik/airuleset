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
import os
import re
import json
import time
import hashlib
import subprocess
import urllib.request

# Discord hard cap is 2000 chars per message; stay safely under it.
_MAX_CONTENT = 1900
# Per-field cap so one long goal/achieved can't dominate the card.
_FIELD_CAP = 320

_ENV_REL = "channels/discord/.env"
_DEDUP_DIRNAME = "autopilot-notify-sent"
_DEDUP_TTL_S = 14 * 24 * 3600
# Well under the ~255-byte NAME_MAX most filesystems enforce on a single path
# COMPONENT (ext4/xfs/btrfs) — leaves headroom for any TTL/status suffix a
# future caller might append to the sanitised key (#359).
_DEDUP_NAME_MAX = 180


# Stream personas whose tmux session name has NO Discord identity of its own
# (airuleset#259, 2026-08-06): montalu/montalu2/montalu3/simap/miva1 (#300)
# route to zbynek's own thread; montalu4 also routes to zbynek (#882,
# 2026-09-05: marek stream decommissioned — montalu4 was marek's dev stream,
# now rerouted to zbynek; rejected alternative: deletion → #572 shared-channel
# regression). david routes to its own thread. Checked in resolve_owner()
# ITSELF — never via a bashrc AIRULESET_NOTIFY_OWNER export — so it takes
# effect on the very NEXT hook invocation everywhere. A bashrc export only
# reaches shells started AFTER the write; an adversarial review of the first
# version of this fix live-verified that simap's OWN already-running session
# kept misrouting after the bashrc line was applied, because that session's
# process environment predated the write and nothing short of restarting the
# live session (never done to another user's session) would have picked it up.
# montalu/david ALSO still carry a redundant, hand-added
# `export AIRULESET_NOTIFY_OWNER=...` bashrc line from before this fix
# existed — harmless, since the env override is checked FIRST in
# resolve_owner() and carries the identical value either way.
STREAM_NOTIFY_OWNER = {
    # airuleset (#870 F3): the controller/control-plane account — its pings
    # route to the owner exactly like dev1 maintainer work (never left to the
    # tmux-session-name fallback, the #882 reroute rule).
    "airuleset": "zbynek",
    # claudy (#960): the claudy project's service account on the controller —
    # pings route to the owner, same as the airuleset account.
    "claudy": "zbynek",
    # dominika (#1553): no account, but the tmux session that shows the presenter window;
    # that window stays the owner's, whoever looked at it last.
    "dominika": "zbynek",
    # david1/montalu1/simap1 (#537): the NUMBERED names for the base-stream
    # rename — all three now LIVE (montalu1 2026-08-19, simap1 2026-08-18,
    # david1 2026-08-21). Each mirrors its base's routing decision EXACTLY —
    # same human owner, same thread — so the live rename flipped the linux user
    # without touching Discord routing. The bare `david` self-map is GONE (the
    # OS account no longer exists); `david1 -> david` carries the routing. Note
    # `david` STAYS a valid map VALUE (the owner of david1/david2/3/4, a real
    # Discord thread); dropping the self-map is behaviour-neutral
    # (resolve_owner falls back to the tmux session group for a self-mapped
    # stream).
    "david1": "david",
    # montalu1..8 left with the montalu client (#1306, accounts deleted).
    "simap1": "zbynek",   # #537 rename of simap (live 2026-08-18) — see the david1 comment above
    # miva1 (airuleset#300, 2026-08-07): phase-1 isolated stream, same shape
    # as simap/montalu -- its own tmux session name carries no Discord
    # identity of its own, so it redirects outright to zbynek's own thread.
    # DISCORD_MIRROR_MIVA1 was considered and rejected here (see #300's own
    # design comment): that mechanism lives entirely in a LOCAL, non-git
    # per-box .env this repo's code cannot provision or deploy, whereas this
    # redirect is the code-side ROUTING DECISION and needs no such file to
    # BE correct. It is NOT sufficient on its own for a real ping to land,
    # though -- like every other stream persona, miva1's own box still needs
    # its LOCAL ~/.claude/channels/discord/.env hand-wired (bot token +
    # DISCORD_NOTIFICATION_CHANNEL_ZBYNEK) before any notify call there does
    # anything but fail-safe silently; check_discord_notify_config() already
    # surfaces that gap loudly at install time, same as for every stream.
    "miva1": "zbynek",
    # david2/david3/david4 (airuleset#326, 2026-08-08): three MORE parallel
    # david streams -- additional capacity for the SAME external developer
    # david1 is, so they redirect to owner `david`'s own thread (the map VALUE
    # `david`, still a real Discord thread after the #537 self-map drop; the
    # base stream is david1 now, but the OWNER/thread stays `david`) -- never a
    # NEW DISCORD_MIRROR_DAVID2/3/4 local .env key, which
    # this repo's code cannot provision or deploy at all -- the ticket's own
    # suggested shape, rejected in favour of this code-side redirect, the
    # same #300 precedent already established for miva1). This also
    # inherits david's own real DISCORD_MIRROR_DAVID=zbynek local mirror
    # config for free, once resolved -- no extra config needed for that.
    #
    # RESIDUAL (adversarial-review MAJOR finding, #326): this routing
    # decision is CODE, not PROOF -- #326's own item 4 explicitly demands a
    # real test ping + a DELIVERED line per stream in
    # ~/.claude/notify-delivery.log before the ticket counts as done (the
    # #134/#135 "configured-but-unproven routing does not count as done"
    # policy). That live check is structurally impossible from this
    # worktree (no ssh, and the code isn't even deployed to david2/3/4 until
    # a post-merge `push` runs) -- it is the SUPERVISOR's job, after push,
    # before treating #326 as genuinely closed. See #326's own review
    # comment for the "Closes #326" auto-close caveat this residual implies.
    "david2": "david",
    "david3": "david",
    "david4": "david",
    "david5": "david", "david6": "david", "david7": "david", "david8": "david",  # #1341
    # admin/stepan (airuleset#572, 2026-08-19): the forestshop-dev box's two
    # linux accounts (cli_fleet.py -- admin@forestshop-dev /
    # stepan@forestshop-dev). Originally routed to claude-marek; rerouted to
    # claude-zbynek (#882, 2026-09-05: marek decommissioned — rejected
    # alternative: deletion → #572 shared-channel "chodí do claude" regression).
    # Neither account has a Discord identity of its own and neither is in
    # AUTHORITY_BY_USER (both are full-authority), so without this redirect
    # resolve_owner() falls back to the shared DISCORD_NOTIFICATION_CHANNEL_ID
    # thread.
    #
    # GENERIC-USERNAME CAVEAT: "admin"/"stepan" are generic names that TODAY
    # exist in the managed fleet ONLY on the forestshop-dev box.
    # resolve_owner() maps the box's OWN _current_user() (there is no
    # box-qualified key), so if any FUTURE box ever adds a linux user
    # "admin"/"stepan" belonging to a DIFFERENT owner, this map MUST be
    # narrowed at that point. The risk is low (managed boxes use named
    # accounts -- newlevel/gatekeeper/david/montalu*/simap*/miva*), but
    # it is real and must be re-checked whenever a new box is onboarded.
    #
    # RESIDUAL (routing decision != delivered ping, the #300 gap): this
    # redirect deploys with the next push, but a real ping still needs the
    # forestshop-dev box's own local ~/.claude/channels/discord/.env to carry
    # DISCORD_NOTIFICATION_CHANNEL_ZBYNEK (+ DISCORD_MENTION_ZBYNEK).
    # check_discord_notify_config() surfaces that gap loudly at install; the
    # supervisor provisions it and live-verifies with a real notify-delivery.log
    # ping at integration.
    "admin": "zbynek",   # #882: rerouted from marek (decommissioned) to zbynek
    "stepan": "zbynek",  # #882: rerouted from marek (decommissioned) to zbynek
}


PROJECT_ACCOUNT_MARKER_DIR = "/etc/airuleset/project-accounts"  # = cli_account_hardening.MARKER_DIR (#1446)

def _current_user():
    try:
        import getpass
        return getpass.getuser()
    except Exception:
        return os.environ.get("USER", "")

# --- delivery log (#135) ---------------------------------------------------
# A delivery that never happened used to leave NO trace anywhere: the shell
# `emit_one()` set DELIVERY_FAILED=1 and returned silently, and this module
# returned 'no-config'/'error' as a string nobody was obliged to consume. So
# "sent and rejected", "never sent" and "nothing to send" were one
# observation — which is how #134's five-day silence stayed invisible.
# ONE durable log, written by BOTH send paths (the shell hook appends to the
# same file), size-capped and never fatal.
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


def resolve_owner():
    """Return the lowercase owner of the current tmux session (e.g. 'zbynek' /
    'david'), or "" when it can't be determined.

    AIRULESET_NOTIFY_OWNER overrides everything — for the non-tmux / test / future
    board-daemon path. Next, STREAM_NOTIFY_OWNER maps the current LINUX USER (an
    automated persona like simap/montalu/david, whose tmux session name carries
    no Discord identity of its own) straight to its real owner — checked here,
    not via a bashrc export, so it is correct on every invocation with no
    restart needed (#259). Otherwise the tmux SESSION GROUP is authoritative
    (sessions are 'zbynek-18' in group 'zbynek'); the session name with a
    trailing '-<n>' stripped is the fallback."""
    forced = os.environ.get("AIRULESET_NOTIFY_OWNER")
    if forced is not None:
        return re.sub(r"[^a-z0-9]", "", forced.strip().lower())
    user = _current_user()
    mapped = STREAM_NOTIFY_OWNER.get(user)
    if mapped:
        return mapped
    # #1446: a live project account's tmux session (`dstack`) is no owner; zbynek is.
    if user and os.path.isfile(os.path.join(PROJECT_ACCOUNT_MARKER_DIR, user)):
        return "zbynek"
    if not os.environ.get("TMUX"):
        return ""
    for fmt in ("#{session_group}", "#S"):
        try:
            r = subprocess.run(["tmux", "display-message", "-p", fmt],
                               capture_output=True, text=True, timeout=3)
        except Exception:
            return ""
        name = (r.stdout or "").strip()
        if name:
            name = re.sub(r"-\d+$", "", name)          # 'zbynek-18' -> 'zbynek'
            return stream_redirect(re.sub(r"[^a-z0-9]", "", name.lower()))
    return ""


def stream_redirect(raw_owner):
    """Redirect a RAW owner string (a tmux session name, a unix account) to
    its Discord identity via `STREAM_NOTIFY_OWNER` — the SAME map
    `resolve_owner()` applies to `_current_user()` internally, exposed here
    as a standalone form for a caller resolving SOMEONE/SOMETHING ELSE's raw
    owner string. Returns `raw_owner` UNCHANGED for anyone not in the map (a
    real person's own box, or a name that IS its own owner — e.g. 'david',
    which is a map VALUE/owner-thread but not a key after the #537 self-map
    drop, so it passes through to itself). Empty/falsy input passes through
    unchanged. Never raises.

    airuleset#212: `watchdog.pane_owner()` resolves a SPECIFIC PANE's owner
    straight from its tmux session name/group — a completely separate
    implementation from `resolve_owner()`, with NO knowledge of this
    redirect at all. On a stream-persona box (montalu/simap/montalu2-4)
    that raw value is the box's own unix account name (e.g. 'montalu'),
    which the deliberately-unconfigured per-owner `.env` keys (relying on
    THIS redirect) cannot address — so an account-wide alert built from that
    raw value (job 3's usage-limit ping, or any other watchdog job that
    @mentions "the owner of this pane") fell back to whatever the box's
    generic default channel/mention happened to be instead of the person
    the redirect is meant to reach. `watchdog.run_once()` calls this
    immediately after `pane_owner()` so every downstream consumer (job 3's
    account-wide alert, job 5/6/10/21's per-session pings) gets the
    corrected value."""
    if not raw_owner:
        return raw_owner
    return STREAM_NOTIFY_OWNER.get(raw_owner, raw_owner)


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


def _plural_done(n):
    if n == 1:
        return "ticket dokončený"
    return "%d tickety dokončené" % n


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


def compose_autopilot_card(repo, tickets, pr=None, version=None, merge_sha=None,
                           review_ok=True, done=None, remaining=None, urls=None,
                           handoff=False, scope_label=None):
    """Build the canonical per-ticket completion card (Slovak, Discord markdown).

    `tickets` is a list of dicts {n, title, goal, achieved}. `urls` is a list of
    "where to SEE the change live" links — each a bare URL or "Label=URL" (e.g.
    "Money Gate stav=https://…/money-gate"). `pr` is accepted for call-compatibility
    but NOT rendered (the user wants the live view, not the code/diff). Structure is
    fixed here so every card is consistent regardless of who calls it. No @mention
    here — send() prepends it.

    `scope_label` (#164): a short word appended to the 📊 progress line stating
    WHICH POPULATION `remaining` counts (e.g. "core" on a full-authority box,
    once `remaining` is scoped to the core slice) — a bare "ostáva 72" reads as
    "remaining for this run" when it is really the whole repo; the footer has
    the same self-description problem and the same fix. None (default) keeps
    the line unlabeled — unchanged for every existing caller.

    `handoff=True` renders the FORK-NO-MERGE variant: the stream cannot merge or
    deploy, so instead of the 📦 "nasadené <version>" line it shows a 🔎 "odovzdané
    na review" status (locally verified, waiting for the gatekeeper to merge/close).
    Without this, a fork-no-merge worker had NO card shape that fit — the merge-only
    card never fired, so the user got no per-ticket evaluation at all (incident
    2026-07-10, david@gk / odoo-erp)."""
    tickets = tickets or []
    # Show only the repo NAME (last path segment), not "owner/name": the @mention
    # send() prepends already names the person, so an "owner/" prefix repeats it
    # (e.g. "@Zbynek Drlik … zbynekdrlik/bakerion-ai" said "zbynek" twice).
    repo_name = stream_qualified((_clean(repo) or "?").rstrip("/").split("/")[-1] or "?")
    n_tk = len(tickets) or 1
    header = ("%d ticket odovzdaný na review" % n_tk if handoff
              else _plural_done(n_tk))
    lines = ["🚀 **%s** — %s" % (repo_name, header)]
    for t in tickets:
        n = t.get("n")
        # Header is JUST the number — the issue title is technical/long and was
        # repeated verbatim in 🎯 Cieľ. 🎯 Cieľ / ✅ Dosiahnuté carry the worker's
        # PLAIN-language one-liners instead (simple, understandable).
        goal = _clean(t.get("goal"))[:_FIELD_CAP] or "—"
        achieved = _clean(t.get("achieved"))[:_FIELD_CAP] or "—"
        lines += ["", "🎫 **#%s**" % n, "> 🎯 **Cieľ:** %s" % goal,
                  "> ✅ **Dosiahnuté:** %s" % achieved]

    # (The "🔍 Double-review" line was removed at the user's request: a card only
    # ever fires on a CLEAN merge, so the line was always ✅ — pure repetition the
    # user does not need to re-read. `review_ok` is kept in the signature so the
    # worker's `--review` arg stays valid, but it no longer prints.)

    if handoff:
        # Fork-no-merge: nothing merged/deployed. The stream verified locally and
        # handed the branch to the gatekeeper — say exactly that (no 📦 version line).
        lines.append("🔎 **Odovzdané na review** — lokálne overené (testy/lint), "
                     "čaká na gatekeeper merge")
    else:
        # Deploy line leads with the DEPLOYED VERSION (the fact the user actually
        # wants — "which version went live?"). The PR number was removed at the
        # user's request (noise). `pr` is still accepted so callers don't break.
        deploy = []
        v = _clean(version)
        if v and v not in ("—", "-"):
            deploy.append("nasadené **%s**" % v)
        if merge_sha:
            deploy.append("`%s`" % _clean(str(merge_sha))[:12])
        lines.append("📦 " + (" · ".join(deploy) if deploy else "zmergnuté"))

    # 🔗 links — WHERE to SEE the change LIVE: the app's web page, or the specific
    # dashboard sub-page / route the change is visible on. NOT the PR/diff (the user
    # is not interested in the code link). Each `urls` entry is a bare URL (label
    # "pozri naživo") or "Label=URL" (e.g. "Money Gate stav=https://…/money-gate").
    links = []
    for raw in (urls or []):
        entry = _clean(raw)
        label, sep, url = entry.partition("=")
        if not sep:
            label, url = "pozri naživo", entry
        url = url.strip()
        if url.startswith("http"):
            links.append("[%s](%s)" % (label.strip() or "pozri naživo", url))
    if links:
        lines.append("🔗 " + " · ".join(links))

    if remaining is not None:
        try:
            rem = int(remaining)
        except (TypeError, ValueError):
            rem = remaining
        if done is not None:
            prog = "hotové %s · ostáva %s" % (done, rem)
        else:
            prog = "ostáva %s" % rem
        label = _clean(scope_label)
        if label:
            prog += " " + label
        tail = " (backlog prázdny 🎉)" if rem == 0 else ""
        lines.append("📊 **Autopilot:** %s%s" % (prog, tail))

    return "\n".join(lines)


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


def backfill_marker_key(name, number):
    """The marker key a DIGEST writes for one ticket it accounted for.

    Deliberately a SEPARATE namespace from the per-ticket card key
    (`<repo>#<n>`): that one means "this ticket got its OWN delivered card"
    and is read by `subagent-stop-check-run-card.sh` and
    `newest_delivered_card`, so writing it here would let a worker's
    genuinely missing card pass the gate. Two facts, two namespaces.

    `#` survives `_dedup_path`'s sanitisation while `:` is rewritten to `_`
    (so a `backfill:<name>` key could collide with a repo literally named
    `backfill_<name>`), and no GitHub repo name may contain `#` — hence a
    card key for any real repo has exactly one `#` and this one has two.
    `name` is sanitised to the card alphabet because it does NOT arrive
    validated: `repo_name_for` parses whatever a remote URL ends with, and
    `--repo` is split by hand. That keeps the digest side from ever being
    the one that forges a collision."""
    safe = re.sub(r"[^A-Za-z0-9._-]", "_", str(name))
    return "backfill#%s#%s" % (safe, number)


def mark_backfill_reported(name, numbers, status):
    """Record that a DELIVERED catch-up digest accounted for `numbers`.
    Returns how many markers were written.

    Writes ONLY when `status` is the literal 'sent' — `send()`'s return
    value AFTER its POST, i.e. proof the message reached Discord. This is
    the #134 constraint in code: a suppression must key on the ARTIFACT the
    action leaves behind, never on the intent to act, or it becomes a
    silence generator. 'dry-run', 'dedup', 'no-config' and 'error' all write
    nothing, so a digest that never arrived leaves job 25 flagging every one
    of its tickets on the next sweep. The rule lives HERE rather than at the
    call site precisely so no caller can lose it by forgetting a branch.

    Best-effort in the fail-OPEN direction: a marker that cannot be written
    simply is not written, and the ticket stays reported as missing. The
    count is therefore writes that HAPPENED, never writes attempted — this
    is the one function whose whole premise is honesty about artifacts, so
    reporting N while a read-only filesystem took none would be the same
    class of lie it exists to prevent."""
    if status != "sent":
        return 0
    try:
        os.makedirs(_dedup_dir(), exist_ok=True)
    except OSError:
        return 0
    return sum(1 for n in numbers
               if _dedup_mark_status(backfill_marker_key(name, n), status))


def run_card_refused_key(name, issue, fp):
    """The marker key for a TERMINAL content-refusal of a run-card (#474).

    A content refusal (an empty/generic --goal or --achieved that is
    deterministic on the CLI args ALONE) will be refused again on every
    byte-identical retry — so the FIRST such refusal writes this marker and
    a later identical retry short-circuits: no re-verify, no wasted `gh
    issue view` fetch, no new durable log line (the 3502x/33h `x#457` spam
    this fixes).

    A DISTINCT namespace from BOTH the per-ticket card key (`<repo>#<n>`,
    exactly one `#`, read by the run-card gate/backstop) and the backfill
    key (`backfill#<name>#<n>`): this one starts with `refused` and carries
    a CONTENT fingerprint, so a genuinely FIXED card (a different
    fingerprint) is never suppressed by the old refusal's marker. `#`
    survives `_dedup_path`'s sanitisation, so the parts stay distinct.
    `name` is sanitised to the card alphabet because it does NOT arrive
    validated (`repo_name_for`/`--repo` split by hand), matching the SAME
    discipline `backfill_marker_key` uses."""
    safe = re.sub(r"[^A-Za-z0-9._-]", "_", str(name))
    return "refused#%s#%s#%s" % (safe, issue, fp)


def mark_run_card_content_refused(name, issue, fp, reason=""):
    """Record that a run-card for (name, issue) was TERMINALLY refused for a
    content reason with fingerprint `fp` (#474).

    Best-effort in the fail-OPEN direction: a marker that cannot be written
    simply is not written, so the next identical retry re-refuses and
    re-logs once — never a false-suppress of a genuine card. Returns whether
    the marker reached disk. `reason` is a short CLASSIFICATION only (never
    the raw worker-authored --goal/--achieved text — the marker store is a
    second place that content could come to rest, #157's lesson)."""
    if not name or issue is None or not fp:
        return False
    try:
        os.makedirs(_dedup_dir(), exist_ok=True)
    except OSError:
        return False
    return _dedup_mark_status(run_card_refused_key(name, issue, fp),
                              "refused:%s" % (reason or "content"))


def run_card_content_refused(name, issue, fp):
    """True when (name, issue) already carries a TERMINAL content-refusal
    marker for fingerprint `fp` (#474) — so the caller short-circuits before
    any gh fetch or new log line.

    A missing/unreadable marker reads as NOT-refused (fail-open: re-evaluate
    the card rather than suppress it), the SAME safe direction as
    `_dedup_claim`'s own error handling."""
    if not name or issue is None or not fp:
        return False
    return os.path.exists(_dedup_path(run_card_refused_key(name, issue, fp)))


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


def newest_delivered_card(repo_name):
    """mtime of the newest DELIVERED per-ticket card marker for `repo_name`,
    or None. The marker key is `<repo-name>#<issue>` (`_notify_run_card`), so
    the prefix scan is exact rather than a guess."""
    if not repo_name:
        return None
    prefix = re.sub(r"[^A-Za-z0-9._#-]", "_", str(repo_name)) + "#"
    d = _dedup_dir()
    newest = None
    try:
        names = os.listdir(d)
    except OSError:
        return None
    for name in names:
        if not name.startswith(prefix) or not name[len(prefix):].isdigit():
            continue
        if not marker_delivered(name):
            continue
        try:
            ts = os.path.getmtime(os.path.join(d, name))
        except OSError:
            continue
        if newest is None or ts > newest:
            newest = ts
    return newest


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


def _save_questions(d, path=None):
    path = path or _questions_path()
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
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
    d = {k: v for k, v in load_questions(path).items()
         if isinstance(v, dict) and str(v.get("session") or "") != session}
    entry = d["suppressed:" + session] = {
        "session": session, "cwd": str(cwd or ""), "ts": int(time.time() if now is None else now),
        "question": " ".join(text.split())[:_QUESTION_TEXT_MAX], "block": text[:_QUESTION_BLOCK_MAX]}
    tracked = __import__("question_attribution").tracked_ticket(text)
    if tracked is not None:
        entry["tracked"] = tracked
    for key in sorted(d, key=lambda k: d[k].get("ts") or 0)[:-_QUESTIONS_MAX]:
        del d[key]
    return _save_questions(d, path)


def drop_question(key, path=None):
    """Remove one answered or obsolete entry; False when there was none."""
    d = load_questions(path)
    return d.pop(key, None) is not None and _save_questions(d, path)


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
            {"key": dedup_key, "body": (body or "")[:_MAX_CONTENT]})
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
