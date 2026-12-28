"""airuleset — controller-side drop-lane GO-LIVE reconcile (#1115 slice B).

Slice A generates the drop-lane registry from the fleet (`cli_drop_lanes`); this
leaf makes those lanes LIVE from the ONE box that holds the tokens — the
controller — at install time, replacing the manual per-account
`drop-gateway --apply` step.

Today (pre-slice-B) go-live is manual and split across boxes: the DNS CNAME is a
"manual runbook" line `cmd_drop_gateway` only PRINTS, the Access app is
reconciled only when `--apply` runs AS the lane account (with a token only the
controller holds — so david3/david4 never got theirs, #1111 close note), and the
marker is written per-account by hand. Every generated fleet lane therefore has a
`DROP_LANES` entry but no live DNS/Access/marker, so its URLs still fall back to
tailscale — the mixed state the owner banned (22.9.).

This leaf, called from the controller's `install` step
(`cli_webterm._setup_controller_webterm`, which already renders
`controller-webterm.yml`), reconciles PER CONTROLLER-TOPOLOGY LANE:

  1. **DNS** — a proxied CNAME `<host> -> <tunnel uuid>.cfargotunnel.com` via the
     zone API (`~/.secrets/cloudflare-newlevel`). CREATE-IF-MISSING ONLY: an
     existing identical record is a no-op; a record pointing ELSEWHERE is a LOUD
     line, UNTOUCHED (never deleted/overwritten — a foreign record is never our
     record to clobber).
  2. **Access** — the app + include list via the Access API
     (`~/.secrets/cloudflare-newlevel-access`), create/update through
     `cli_webterm_access.apply_profile` with the SAME `DROP_ACCESS_APPS` include
     lists `_reconcile_access` uses today. FAIL-CLOSED: an `access=True` lane with
     no `DROP_ACCESS_APPS` spec is NEVER marked live (it could otherwise serve
     unprotected).
  3. **journal** — every change is a printed line; a failure is a LOUD summary
     line `drop-lanes: <host> DNS/Access FAILED …`, never silent, and NEVER a
     whole-install abort.

#1131: the declared controller SERVICE routes (``cli_drop_lanes.
CONTROLLER_SERVICE_ROUTES``, e.g. backup.newlevel.media) go live the same way
in ``reconcile_service_routes``: Access first, then a create-only CNAME,
PENDING when the spec is incomplete. They have no marker and no go-live cache
entry.

A lane is **LIVE** when DNS ok AND (Access not required OR Access ok). The set of
live lanes (`{host: port}`) is written to a controller-side cache
`~/.claude/drop-golive.json` that `push`'s deploy loop
(`cli_remote._deploy_to_all_remotes`) reads to decide which target ACCOUNTS get
the go-live marker `~/.cloudflared/airuleset-drop.conf` (written over the deploy
ssh session it already opens, reusing `cli_drop_gateway.write_drop_marker`'s
O_NOFOLLOW + 0600 write). A lane that is not live gets NO marker (fail-closed).

Self-contained leaf (#433): imports `cli_drop_gateway` (the lane facts + marker
I/O), `cli_cloudflare_dns` (the zone client) and `cli_webterm_access` (the Access
client) LAZILY inside the functions that need them, so there is no import-order
coupling and a test can inject fakes. The default clients hit the real API only
when built from the on-disk tokens; every reconcile path takes an injectable
client so tests run with NO network and NO ssh, and the worktree lane makes NO
live change.
"""
import json
import os
import re
import shlex
import sys
from pathlib import Path

# The go-live cache the deploy loop reads: {host: port} for every LIVE lane.
GOLIVE_CACHE = Path.home() / ".claude" / "drop-golive.json"

# Cloudflare proxied CNAME target suffix for a named tunnel.
_CFARGO_SUFFIX = ".cfargotunnel.com"


def _cname_content(tunnel_uuid):
    """The proxied-CNAME content for a tunnel: ``<uuid>.cfargotunnel.com``."""
    return "%s%s" % (tunnel_uuid, _CFARGO_SUFFIX)


def ensure_cname_create_only(dns_client, zone, name, content, comment,
                             dry_run=True):
    """Idempotent CREATE-ONLY CNAME upsert (#1115 slice B).

    Unlike ``cli_cloudflare_dns.ensure_record`` (which UPDATEs a differing
    record), this NEVER overwrites: a record already pointing at ``content`` is a
    no-op; a record pointing ELSEWHERE is reported as a CONFLICT and left
    UNTOUCHED (a foreign/hand-made record is never ours to clobber). The proxied
    CNAME carries no ttl (Cloudflare auto-sets it behind the proxy).

    Returns ``{ok, action, record_id, error}``; ``action`` is one of
    ``created`` / ``unchanged`` / ``would_create`` / ``conflict``. A conflict or
    an API error is ``ok=False`` (the lane is then NOT live — fail-closed).
    """
    import cli_cloudflare_dns as dns
    result = {"ok": False, "action": None, "record_id": None, "error": None}

    zone_id, (st, body) = dns_client.get_zone_id(zone)
    if zone_id is None:
        result["error"] = ("cannot find zone %s (HTTP %s): %s"
                           % (zone, st, dns._first_err(body)))
        return result

    existing, (st, body) = dns_client.find_record(zone_id, name, "CNAME")
    if st != 200 or not body.get("success"):
        result["error"] = ("cannot list DNS records for %s (HTTP %s): %s"
                           % (name, st, dns._first_err(body)))
        return result

    if existing is not None:
        cur = (existing.get("content") or "").rstrip(".").casefold()
        want = content.rstrip(".").casefold()
        if cur == want:
            result["ok"] = True
            result["action"] = "unchanged"
            result["record_id"] = existing.get("id")
            return result
        # Points elsewhere — LOUD, untouched (never overwrite an unknown record).
        result["action"] = "conflict"
        result["error"] = ("CNAME %s already points to %r, not %r — left "
                           "UNTOUCHED (refusing to overwrite an unknown record)"
                           % (name, existing.get("content"), content))
        return result

    # Absent -> create.
    if dry_run:
        result["ok"] = True
        result["action"] = "would_create"
        return result
    payload = {"type": "CNAME", "name": name, "content": content,
               "proxied": True, "comment": comment}
    st, body = dns_client.create_record(zone_id, payload)
    if not dns._ok(st, body):
        result["error"] = ("create CNAME failed (HTTP %s): %s"
                           % (st, dns._first_err(body)))
        return result
    result["ok"] = True
    result["action"] = "created"
    result["record_id"] = (body.get("result") or {}).get("id")
    return result


def reconcile_access_for_lane(lane, dry_run=True, access_client=None,
                             access_specs=None, is_worktree_fn=None):
    """Reconcile the Cloudflare Access app + include list for one lane.

    Returns ``(ok, action, msg)``. A token-only lane (``access is False``) needs
    no Access and is ``(True, "none", …)``. An ``access=True`` lane with NO
    ``DROP_ACCESS_APPS`` spec is FAIL-CLOSED ``(False, …)`` — it must never be
    marked live without its promised Access protection. The include list is the
    SAME one ``cli_drop_gateway._reconcile_access`` uses (``DROP_ACCESS_APPS``),
    reconciled via ``cli_webterm_access.apply_profile``. ``access_client`` is
    injectable for tests (no network); when None a real client is built from the
    on-disk token. The token value is NEVER included in ``msg``.

    #1115 slice E: this is a LIVE-write path reachable WITHOUT
    ``reconcile_drop_lanes`` (a direct caller with ``access_client=None`` builds a
    real client and applies live). So when it is about to build a REAL client
    (``access_client is None``) for a LIVE apply (``dry_run=False``) from a git
    worktree checkout, it REFUSES before reading any token — a falsy result, no
    ``~/.secrets`` read, no API call. An INJECTED (fake) client is never refused
    (a test / caller-supplied client makes no live write). ``is_worktree_fn`` is
    the same injectable seam ``reconcile_drop_lanes`` uses.
    """
    if not lane.access:
        return True, "none", "no Access (token-only TLS lane)"
    specs = access_specs
    if specs is None:
        import cli_drop_gateway as dg
        specs = dg.DROP_ACCESS_APPS
    spec = specs.get(lane.host)
    if spec is None:
        return (False, "no-spec",
                "Access lane but no DROP_ACCESS_APPS spec for %s — NOT marking "
                "live (fail-closed)" % lane.host)
    client, refusal = _access_client_or_refusal(access_client, dry_run,
                                                is_worktree_fn)
    if refusal is not None:
        return refusal
    ok, action, msg = reconcile_access_spec(spec, dry_run=dry_run,
                                            access_client=client)
    if not ok:
        return ok, action, msg
    return ok, action, "%s; %s; %s; %s" % (
        msg, apply_healthz_bypass(client, lane.host, dry_run=dry_run),
        apply_share_fetch_app(client, spec, dry_run=dry_run),
        apply_public_share(client, lane.host, dry_run=dry_run))


# #1299: the ONE fleet Cloudflare Access service token ("fleet-fetch · claude")
# that lets a session on any box download another session's `share` URL
# (`airuleset.py fetch`). Its Cloudflare id (a uuid, not a secret) is set here by
# the owner AFTER creating the token in the dashboard; code never mints it.
# None = the per-lane `<host>/s/` apps are PENDING (no API call, loud line).
FLEET_FETCH_SERVICE_TOKEN_ID = "56d31584-1303-4829-bfb8-3d99a45b4eb1"   # "fleet-fetch · claude", created 5.12.2026, expires 5.12.2027
SHARE_FETCH_POLICY = "fleet-fetch service token (#1299)"
_TOKEN_ID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


def share_fetch_app_payload(host, spec, token_id):
    """The path-scoped Access app `<host>/s/` (#1299): the host app's OWN human
    Allow policy (same include, so the owner still opens share links in a
    browser) plus ONE `non_identity` policy for the fleet service token. Only the
    `/s/` share route: upload, secret and the rest of the host stay human-only,
    and a share URL still needs its random token. Refuses anything that would
    widen it (a non-bare host, an empty include, a malformed token id)."""
    if not _BARE_HOSTNAME.fullmatch(host or ""):
        raise ValueError("share-fetch app needs a bare hostname, got %r" % host)
    if not spec.get("allowed_emails"):
        raise ValueError("share-fetch app for %s: empty human include" % host)
    if not isinstance(token_id, str) or not _TOKEN_ID.fullmatch(token_id):
        raise ValueError("share-fetch app: malformed service token id")
    import cli_webterm_access as acc
    return {
        "name": "drop share fetch — %s" % host,
        "domain": "%s/s/" % host,
        "type": "self_hosted",
        "session_duration": spec.get("session_duration", "24h"),
        "auto_redirect_to_identity": False,
        "allowed_idps": [],
        "app_launcher_visible": False,
        "policies": [acc.build_policy_payload(spec, precedence=1),
                     {"name": SHARE_FETCH_POLICY, "decision": "non_identity",
                      "precedence": 2,
                      "include": [{"service_token": {"token_id": token_id}}]}],
    }


def apply_share_fetch_app(client, spec, dry_run=True, token_id=None):
    """Create-or-update (never delete) the `<host>/s/` app, by exact domain.
    Returns a one-line summary. With no fleet token id it is PENDING and makes
    no API call. A failure is LOUD (stderr + the summary) but never un-lives
    the lane: the host app already protects `/s/`, only machine fetch waits."""
    host = spec.get("hostname")
    token_id = token_id if token_id is not None else FLEET_FETCH_SERVICE_TOKEN_ID
    if token_id is None:
        return "share-fetch app PENDING (no fleet service token id yet)"
    return _upsert_path_app(client, host, lambda: share_fetch_app_payload(host, spec, token_id),
                            "share-fetch", dry_run)


HEALTHZ_BYPASS_POLICY = "drop healthz probe bypass (#1192)"
# Lower-case DNS labels only: no wildcard (a zone-wide bypass), no port, no path.
_BARE_HOSTNAME = re.compile(r"(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+[a-z]{2,}")


def healthz_bypass_payload(host):
    """The path-scoped Access app `<host>/healthz` with ONE bypass policy (#1192,
    owner ROZHODNUTÉ 30.9.). It lets the public-link probe reach the endpoints'
    token-free `/healthz` (204 live, 530/1033 dead) instead of the edge's 302
    login redirect. Only that path: Cloudflare matches the more specific app
    first, the host's own app + Allow policy stay as they are, and a `/healthz`
    route never carries a token (tokens are the FIRST path segment). Anything but
    a strict bare hostname (a wildcard, a port, a path) would widen the bypass,
    so it is refused."""
    if not _BARE_HOSTNAME.fullmatch(host or ""):
        raise ValueError("healthz bypass needs a bare hostname, got %r" % host)
    return {
        "name": "drop healthz — %s" % host,
        "domain": "%s/healthz" % host,
        "type": "self_hosted",
        "app_launcher_visible": False,
        "policies": [{"name": HEALTHZ_BYPASS_POLICY, "decision": "bypass",
                      "precedence": 1, "include": [{"everyone": {}}]}],
    }


def apply_healthz_bypass(client, host, dry_run=True):
    """Idempotently upsert the `<host>/healthz` bypass app. A failure is LOUD but
    never un-lives the lane: Access itself is in place, and without the bypass
    the probe keeps today's 302 note."""
    return _upsert_path_app(client, host, lambda: healthz_bypass_payload(host), "healthz bypass", dry_run)


def public_share_payload(host):
    """The path-scoped Access app `<host>/s/public` (#1617, owner 28.12.2026: a
    project makes a link without a login by itself, `share --public`). Everybody
    passes, on that path only; the file server answers there only for files that
    were shared as public, so an ordinary link cannot be opened through it."""
    if not _BARE_HOSTNAME.fullmatch(host or ""):
        raise ValueError("public share app needs a bare hostname, got %r" % host)
    from filedrop import PUBLIC_DIR
    return {
        "name": "drop public links — %s" % host,
        "domain": "%s/s/%s" % (host, PUBLIC_DIR),
        "type": "self_hosted",
        "app_launcher_visible": False,
        "policies": [{"name": "links shared as public (#1617)", "decision": "bypass",
                      "precedence": 1, "include": [{"everyone": {}}]}],
    }


def apply_public_share(client, host, dry_run=True):
    """Upsert the `<host>/s/public` app; without it `share --public` gives no link."""
    return _upsert_path_app(client, host, lambda: public_share_payload(host), "public links", dry_run)


def _upsert_path_app(client, host, make_payload, what, dry_run):
    """Create or update (never delete) one app of a path, by its exact domain.
    Returns a one-line summary; a failure also goes to stderr."""
    import cli_webterm_access as acc
    try:
        payload = make_payload()
        app, (st, body) = client.find_app_by_domain(payload["domain"])
        verb = "create" if app is None else "update"
        if st != 200:
            msg = "cannot read Access apps (HTTP %s): %s" % (st, acc._first_err(body))
        elif dry_run:
            return "%s (dry-run): would %s %s" % (what, verb, payload["domain"])
        else:
            st, body = (client.create_app(payload) if app is None
                        else client.update_app(app["id"], payload))
            if acc._ok(st, body):
                return "%s %sd %s" % (what, verb, payload["domain"])
            msg = "%s failed (HTTP %s): %s" % (verb, st, acc._first_err(body))
    except Exception as e:           # a transport/timeout error must not un-live
        msg = "%s: %s" % (type(e).__name__, e)   # the lane — loud, below
    print("drop-lanes: %s %s FAILED: %s" % (host, what, msg), file=sys.stderr)
    return "!!! %s FAILED: %s" % (what, msg)


def _access_client_or_refusal(access_client, dry_run, is_worktree_fn):
    """``(client, None)`` or ``(None, (False, action, msg))`` (#1115 slice E,
    shared with the #1131 service routes). An INJECTED client is returned
    as-is, because a test or caller-supplied client makes no live write. A REAL
    client for a LIVE apply from a git worktree is REFUSED before any token read."""
    if access_client is not None:
        return access_client, None
    import cli_webterm_access as acc
    if not dry_run:
        is_wt = is_worktree_fn if is_worktree_fn is not None \
            else _repo_is_worktree_checkout
        if is_wt():
            return None, (False, "worktree-refused",
                          "REFUSING a LIVE Access apply from a git worktree checkout "
                          "(#1115/#972) — no API call, no token read")
    try:
        token = acc._load_token()
    except OSError as e:
        return None, (False, "token-error", "Access token %s unreadable (%s)"
                      % (acc.WEBTERM_ACCESS_TOKEN_FILE, e))
    if not token:
        return None, (False, "token-error", "Access token file empty")
    return acc.AccessClient(acc.WEBTERM_ACCESS_ACCOUNT_ID, token=token), None


def reconcile_access_spec(spec, dry_run=True, access_client=None,
                          is_worktree_fn=None):
    """Reconcile ONE Access app spec via ``cli_webterm_access.apply_profile``
    and return ``(ok, action, msg)``. This is the shared core of the drop-lane
    Access step (``reconcile_access_for_lane``) and the service-route Access step
    (#1131). The token value is NEVER included in ``msg``."""
    import cli_webterm_access as acc
    client, refusal = _access_client_or_refusal(access_client, dry_run,
                                                is_worktree_fn)
    if refusal is not None:
        return refusal
    res = acc.apply_profile(client, spec, dry_run=dry_run)
    if res.get("error"):
        return False, "error", "Access ERROR: %s" % res["error"]
    verb = "(dry-run)" if dry_run else "applied"
    return (True, "ok",
            "Access %s: %s" % (verb, "; ".join(res.get("actions") or []) or "-"))


def _controller_lanes(drop_lanes):
    """The controller-topology lanes (the ones the controller tunnel fronts and
    whose DNS/Access the controller reconciles), sorted by (node, user)."""
    return [((n, u), lane) for (n, u), lane in sorted(drop_lanes.items())
            if lane.topology == "controller" and lane.origin_host]


def _resolve_access_specs(access_specs):
    """The Access-spec dict to use — the injected one, else DROP_ACCESS_APPS."""
    if access_specs is not None:
        return access_specs
    import cli_drop_gateway as dg
    return dg.DROP_ACCESS_APPS


# #1115 slice E: the go-live eligibility predicate MOVED to the pure leaf
# ``cli_drop_lanes`` (so the leaf's controller-ingress renderer can share it
# without a module-level ``cli_drop_gateway`` import) and is RE-EXPORTED here —
# ONE predicate, ingress and go-live import it, never a copy. cli_drop_lanes
# imports only ``cli_fleet`` and never imports this module back, so this
# module-level import is cycle-safe (tests/test_drop_slice_e_1115.py
# TestGoliveLeafImportBothOrders proves the graph in every import order).
from cli_drop_lanes import (  # noqa: E402,F401 — re-export (ONE shared def in the leaf)
    _lane_go_live_eligible, _refuse_worktree_live_write, _repo_is_worktree_checkout)


def reconcile_drop_lanes(dry_run=True, drop_lanes=None, access_specs=None,
                         dns_client=None, access_client=None, zone="newlevel.media",
                         issue="1115", out=None, is_worktree_fn=None):
    """Reconcile DNS + Access for every controller-topology drop lane (#1115 B).

    Returns ``(all_ok, results, live)`` where ``results`` is a list of per-lane
    dicts ``{host, port, node, user, dns_action, access_action, live, error}``
    and ``live`` is ``{host: port}`` for every LIVE lane (DNS ok AND (Access not
    required OR Access ok)). Every change / failure is printed to ``out``
    (default stdout); a per-lane failure is a LOUD ``drop-lanes: <host>
    DNS/Access FAILED …`` line and sets ``all_ok=False`` but NEVER raises — the
    caller (the controller install step) must never abort the whole install.

    Dependency-injected so tests run offline: ``drop_lanes`` (default
    ``cli_drop_gateway.DROP_LANES``), ``access_specs`` (default
    ``DROP_ACCESS_APPS``), ``dns_client`` / ``access_client`` (default real
    clients built from the on-disk tokens). In ``dry_run`` NOTHING is written
    (DNS reports would_create, Access issues only GETs) and the go-live cache is
    NOT touched.

    Idempotent for the OBSERVABLE state: a 2nd run creates NO DNS record (an
    existing identical CNAME is ``unchanged``, no POST/PUT) and marks the same
    lanes live. The Access side is CONVERGENT rather than a strict no-op — a
    present app is re-PUT with the same include list every run (mirrors
    ``cli_drop_gateway._reconcile_access``), which is harmless.

    #1115 slice E: a LIVE reconcile (``dry_run=False``) is REFUSED when this
    checkout is a git worktree — zero Cloudflare API calls, a loud line, and a
    ``(False, [], {})`` result. This closes the 23.9. incident (comment
    5787949642): a worktree lane must never write live DNS/Access with the
    controller's real tokens. ``is_worktree_fn`` is an injectable seam
    (default ``_repo_is_worktree_checkout``) so tests exercise both branches with
    injected fake clients from inside the repo. A dry-run is never refused.
    """
    out = out if out is not None else sys.stdout
    if not dry_run:
        is_wt = is_worktree_fn if is_worktree_fn is not None \
            else _repo_is_worktree_checkout
        if is_wt():
            _refuse_worktree_live_write("go-live reconcile", out)
            return False, [], {}
    if drop_lanes is None:
        import cli_drop_gateway as dg
        drop_lanes = dg.DROP_LANES

    dns_c = _dns_client_or_none(dns_client, dry_run, "drop-lanes", out)
    if dns_c is None:
        return False, [], {}

    specs = _resolve_access_specs(access_specs)
    results = []
    live = {}
    pending = []
    all_ok = True
    comment = "airuleset #%s — drop lane go-live (controller tunnel)" % issue

    for (node, user), lane in _controller_lanes(drop_lanes):
        row = {"host": lane.host, "port": lane.port, "node": node, "user": user,
               "dns_action": None, "access_action": None, "live": False,
               "pending": False, "error": None}

        # PENDING (not a failure): an access lane whose Access spec has not been
        # provisioned yet — never create its DNS CNAME (that would expose an
        # unprotected public hostname), never mark it live. Reported once as a
        # summary line below, not a per-lane FAILED line (which would be 12 lines
        # of false-failure on EVERY controller push until the specs land).
        if not _lane_go_live_eligible(lane, specs):
            row["pending"] = True
            row["access_action"] = "pending-no-spec"
            row["dns_action"] = "skipped"
            pending.append(lane.host)
            results.append(row)
            continue

        try:
            # Access FIRST (the go-live gate) — for an access lane the DNS CNAME
            # is created ONLY once Access is confirmed, so the hostname is never
            # publicly routable without its Access app (the #983 RED-1 ordering).
            acc_ok, acc_action, acc_msg = reconcile_access_for_lane(
                lane, dry_run=dry_run, access_client=access_client,
                access_specs=specs)
            row["access_action"] = acc_action
            if lane.access and not acc_ok:
                all_ok = False
                row["dns_action"] = "skipped (access gate)"
                row["error"] = acc_msg
                print("  drop-lanes: %s DNS/Access FAILED (Access=%s): %s — DNS "
                      "NOT created (fail-closed)"
                      % (lane.host, acc_action, acc_msg), file=out)
                results.append(row)
                continue

            dns_res = ensure_cname_create_only(
                dns_c, zone, lane.host, _cname_content(lane.tunnel_uuid),
                comment, dry_run=dry_run)
            row["dns_action"] = dns_res["action"]
            if dns_res["ok"]:
                row["live"] = True
                live[lane.host] = lane.port
                print("  drop-lanes: %s DNS=%s Access=%s -> LIVE"
                      % (lane.host, dns_res["action"], acc_msg), file=out)
            else:
                all_ok = False
                row["error"] = dns_res.get("error")
                print("  drop-lanes: %s DNS/Access FAILED (DNS=%s): %s"
                      % (lane.host, dns_res["action"], dns_res.get("error")),
                      file=out)
        except Exception as e:  # noqa: BLE001 — a transport-level error (URLError/
            # timeout: tunnel down, DNS-server unreachable) must NOT abort go-live
            # for EVERY OTHER lane, and must stay a LOUD per-lane line (the module
            # contract). Record this one lane as failed, keep going.
            all_ok = False
            row["error"] = "%s: %s" % (type(e).__name__, e)
            print("  drop-lanes: %s DNS/Access FAILED (%s): %s"
                  % (lane.host, type(e).__name__, e), file=out)
        results.append(row)

    if FLEET_FETCH_SERVICE_TOKEN_ID is None and any(
            r["access_action"] not in (None, "none", "pending-no-spec") for r in results):
        print("  drop-lanes: share-fetch /s/ apps PENDING — set cli_drop_golive."
              "FLEET_FETCH_SERVICE_TOKEN_ID to the fleet-fetch service token id "
              "(#1299)", file=out)
    if pending:
        print("  drop-lanes: %d lane(s) PENDING go-live (no DROP_ACCESS_APPS "
              "spec yet, no DNS/marker): %s"
              % (len(pending), ", ".join(sorted(pending))), file=out)

    if not dry_run:
        try:
            write_golive_live_hosts(live)
            print("  drop-lanes: wrote %d live lane(s) to %s"
                  % (len(live), GOLIVE_CACHE), file=out)
        except Exception as e:  # noqa: BLE001 — best-effort; never fail install
            print("  ⚠ drop-lanes: go-live cache write failed (non-fatal): %r"
                  % e, file=out)
    return all_ok, results, live


def _dns_client_or_none(dns_client, dry_run, what, out):
    """The DNS zone client for a reconcile (shared by the drop lanes and the
    #1131 service routes). An INJECTED client is returned as-is. A LIVE run
    builds a real client from the on-disk token and returns None, with a LOUD
    ``<what>: … SKIPPING go-live`` line, when the token is unreadable or empty.
    A dry-run with no injected client gets a client that only ever issues GETs
    (``would_create`` never POSTs)."""
    if dns_client is not None:
        return dns_client
    import cli_cloudflare_dns as dns
    if not dry_run:
        try:
            token = dns._load_token()
        except OSError as e:
            print("%s: cannot read DNS token %s (%s) — SKIPPING go-live"
                  % (what, dns.DNS_TOKEN_FILE, e), file=out)
            return None
        if not token:
            print("%s: DNS token file empty — SKIPPING go-live" % what, file=out)
            return None
        return dns.DnsClient(token=token)
    try:
        return dns.DnsClient(token=dns._load_token())
    except OSError:
        return dns.DnsClient(token="")


def reconcile_service_routes(dry_run=True, routes=None, dns_client=None,
                             access_client=None, tunnel_uuid=None,
                             zone="newlevel.media", issue="1131", out=None,
                             is_worktree_fn=None):
    """Reconcile Access + DNS for every declared controller SERVICE route
    (#1131, ``cli_drop_lanes.CONTROLLER_SERVICE_ROUTES``). Each route is handled
    exactly like an Access-gated drop lane:

      - an INCOMPLETE spec (``service_route_complete`` False) is PENDING: no
        Access call and no CNAME. This is reported once as a summary line and
        is not a failure;
      - the Access app goes FIRST (``reconcile_access_spec``). Only once it is
        confirmed is the create-only proxied CNAME ``<host> ->
        <controller tunnel>.cfargotunnel.com`` created. If Access fails, the DNS
        step is skipped (fail-closed), so the hostname is never publicly
        routable without its Access app.

    Returns ``(all_ok, results)``; each row is ``{host, dns_action,
    access_action, live, pending, error}``. A per-route failure never raises:
    it is a LOUD ``service-routes: <host> DNS/Access FAILED`` line and the loop
    continues. Only a client-build error outside the loop can propagate, which
    matches ``reconcile_drop_lanes``, and the install caller wraps it. A LIVE run
    from a git worktree is REFUSED with zero API calls (#1115 slice E), even
    with injected clients. Every seam is injectable for offline tests. Service
    routes carry no go-live marker (not a drop lane), so nothing is written to
    the go-live cache.

    Residual, the same as for drop lanes: the ingress rule is rendered from the
    spec before this reconcile runs. So a leftover or hand-made CNAME for a host
    whose Access apply FAILED would reach the origin. The create-only DNS step
    never makes such a record, and the conflict line reports a foreign one."""
    out = out if out is not None else sys.stdout
    if not dry_run:
        is_wt = is_worktree_fn if is_worktree_fn is not None \
            else _repo_is_worktree_checkout
        if is_wt():
            _refuse_worktree_live_write("service-route reconcile", out)
            return False, []
    import cli_drop_lanes as dl
    if routes is None:
        routes = dl.CONTROLLER_SERVICE_ROUTES
    if tunnel_uuid is None:
        import cli_drop_gateway as dg
        tunnel_uuid = dg._CONTROLLER_TUNNEL_UUID
    dns_c = _dns_client_or_none(dns_client, dry_run, "service-routes", out)
    if dns_c is None:
        return False, []

    comment = "airuleset #%s — controller service route (controller tunnel)" % issue
    all_ok, results, pending = True, [], []
    for route in routes:
        host = (route.get("hostname") if isinstance(route, dict) else None) \
            or "<unnamed>"
        row = {"host": host, "dns_action": None, "access_action": None,
               "live": False, "pending": False, "error": None}
        results.append(row)
        if not dl.service_route_complete(route):
            row.update(pending=True, access_action="pending-incomplete",
                       dns_action="skipped")
            pending.append(host)
            continue
        try:
            acc_ok, acc_action, acc_msg = reconcile_access_spec(
                dl.service_route_access_spec(route), dry_run=dry_run,
                access_client=access_client, is_worktree_fn=is_worktree_fn)
            row["access_action"] = acc_action
            if not acc_ok:
                all_ok = False
                row.update(dns_action="skipped (access gate)", error=acc_msg)
                print("  service-routes: %s DNS/Access FAILED (Access=%s): %s — "
                      "DNS NOT created (fail-closed)" % (host, acc_action, acc_msg),
                      file=out)
                continue
            dns_res = ensure_cname_create_only(
                dns_c, zone, host, _cname_content(tunnel_uuid), comment,
                dry_run=dry_run)
            row["dns_action"] = dns_res["action"]
            if dns_res["ok"]:
                row["live"] = True
                print("  service-routes: %s -> %s DNS=%s %s -> LIVE"
                      % (host, route["origin"], dns_res["action"], acc_msg),
                      file=out)
            else:
                all_ok = False
                row["error"] = dns_res.get("error")
                print("  service-routes: %s DNS/Access FAILED (DNS=%s): %s"
                      % (host, dns_res["action"], dns_res.get("error")), file=out)
        except Exception as e:  # noqa: BLE001 — one route's transport error must
            # never abort the others; it stays a LOUD per-route line.
            all_ok = False
            row["error"] = "%s: %s" % (type(e).__name__, e)
            print("  service-routes: %s DNS/Access FAILED (%s): %s"
                  % (host, type(e).__name__, e), file=out)
    if pending:
        print("  service-routes: %d route(s) PENDING (incomplete spec — no "
              "Access, no DNS): %s" % (len(pending), ", ".join(sorted(pending))),
              file=out)
    return all_ok, results


def reconcile_and_report(dry_run=False, out=None):
    """Controller install-step entry point (#1115 slice B).

    Runs ONLY on the controller as the `airuleset` account (the box that holds
    both Cloudflare tokens); a no-op everywhere else. Reconciles every
    controller-topology lane's DNS + Access, writes the go-live cache, and prints
    a LOUD summary line per failure. NEVER raises and NEVER fails the install —
    a reconcile failure is reported, the install continues (the design's
    "never a whole-install abort"). Returns True when nothing failed (or it was a
    benign no-op off the controller), and False when a drop lane's or a
    ``CONTROLLER_SERVICE_ROUTES`` route's reconcile failed (#1131).
    """
    out = out if out is not None else sys.stdout
    try:
        from watchdog.reaper import default_box_class
    except Exception:
        return True  # cannot classify the box — benign no-op
    import pwd
    try:
        user = pwd.getpwuid(os.getuid()).pw_name
    except Exception:
        return True
    if default_box_class() != "controller" or user != "airuleset":
        return True  # not the controller/airuleset — nothing to reconcile

    mode = "DRY-RUN" if dry_run else "APPLY"
    print("drop-lanes go-live [%s] (controller):" % mode, file=out)
    all_ok, _results, live = reconcile_drop_lanes(dry_run=dry_run, out=out)
    if not all_ok:
        print("  drop-lanes: one or more lanes FAILED go-live (see the lines "
              "above) — install continues, those lanes stay private-only",
              file=out)
    # #1115 slice G: the LOCAL controller account is not a deploy target, so the
    # ssh marker leg (marker_snippet_for_entry) never reaches it. Write its
    # go-live marker HERE, on the controller, ONLY when its lane is LIVE — the
    # same fail-closed rule as the ssh leg. A dry-run's `live` is empty, so this
    # is a no-op then. Never fails the install.
    if not dry_run:
        _write_local_controller_marker(live, out=out)
    # #1131: the declared controller SERVICE routes (backup.newlevel.media, …)
    # go live the same Access-first way. Also non-fatal.
    svc_ok, _svc = reconcile_service_routes(dry_run=dry_run, out=out)
    if not svc_ok:
        print("  service-routes: one or more routes FAILED go-live (see the "
              "lines above) — install continues", file=out)
    return all_ok and svc_ok


def _write_local_controller_marker(live, drop_lanes=None, write_marker=None,
                                   out=None):
    """Write the LOCAL controller account's go-live marker when its lane is LIVE
    (#1115 slice G) — the local sibling of ``marker_snippet_for_entry``'s ssh leg.

    ``live`` is the ``{host: port}`` set ``reconcile_drop_lanes`` returned. The
    marker is written ONLY when the controller-local lane's host is in ``live``
    (fail-closed: a lane that did not go live never gets a marker), at the LANE's
    registry port (the value reconcile put in ``live``). Reuses
    ``cli_drop_gateway.write_drop_marker`` (O_NOFOLLOW + 0600) verbatim.
    ``drop_lanes`` / ``write_marker`` are injectable for tests. Best-effort: any
    write error is a LOUD non-fatal line, never a raise."""
    out = out if out is not None else sys.stdout
    if drop_lanes is None:
        import cli_drop_gateway as dg
        drop_lanes = dg.DROP_LANES
    import cli_drop_lanes
    key = (cli_drop_lanes.CONTROLLER_NODENAME, cli_drop_lanes.CONTROLLER_NODENAME)
    lane = drop_lanes.get(key)
    if lane is None:
        return
    port = (live or {}).get(lane.host)
    if port is None:
        return  # not live — fail-closed, no marker
    if write_marker is None:
        import cli_drop_gateway as dg
        write_marker = dg.write_drop_marker
    try:
        write_marker(lane.host, int(port))
        print("  drop-lanes: wrote LOCAL controller go-live marker for %s"
              % lane.host, file=out)
    except Exception as e:  # noqa: BLE001 — best-effort; never fail the install
        print("  ⚠ drop-lanes: LOCAL controller marker write failed "
              "(non-fatal): %r" % e, file=out)


# --------------------------------------------------------------------------- #
# go-live cache (controller-side) — read by the deploy loop.
# --------------------------------------------------------------------------- #

def read_golive_live_hosts(path=None):
    """The go-live cache as ``{host: port}`` (#1115 slice B). Robust: a missing /
    unreadable / malformed file, or a non-int port, yields ``{}`` (the deploy
    loop then writes NO marker). Never raises."""
    p = Path(path) if path is not None else GOLIVE_CACHE
    try:
        data = json.loads(p.read_text())
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    out = {}
    for k, v in data.items():
        try:
            out[str(k)] = int(v)
        except (TypeError, ValueError):
            continue
    return out


def write_golive_live_hosts(live, path=None):
    """Write the go-live cache atomically (#1115 slice B). ``live`` is
    ``{host: port}``; a non-int port is skipped. Returns the path written."""
    p = Path(path) if path is not None else GOLIVE_CACHE
    clean = {}
    for k, v in (live or {}).items():
        try:
            clean[str(k)] = int(v)
        except (TypeError, ValueError):
            continue
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_text(json.dumps(clean, indent=2, sort_keys=True) + "\n")
    tmp.replace(p)
    return p


# --------------------------------------------------------------------------- #
# marker distribution over the deploy ssh session (push).
# --------------------------------------------------------------------------- #

def marker_snippet_for_entry(remote, live_hosts, drop_lanes=None):
    """A pure-shell fragment that writes THIS target account's go-live marker,
    chained into the deploy ssh command RIGHT AFTER the filedrop-port probe
    (#1115 slice B). Returns ``""`` when this account has no LIVE lane (no marker
    is written — fail-closed: a lane that did not go live never gets a marker).

    The marker is written by the target's OWN
    ``cli_drop_gateway.write_drop_marker`` (the deploy shell is already cd'd to
    the repo, so ``import cli_drop_gateway`` resolves), reusing its O_NOFOLLOW +
    0600 write verbatim. host + port reach python as ``argv`` (no python-level
    injection) AND the host is ``shlex.quote``-d before it is spliced into the
    shell command string, so a hostname with a shell metachar cannot break out
    (the values are the git-controlled DROP_LANES registry, but the quoting makes
    the safety a property of the code, not of the data). The group ends with
    ``|| true`` and contains NO ``exit``, so it ALWAYS exits 0 and the ``&& …``
    chain to the later gating post-checks continues (mirrors
    ``filedrop_port_probe_snippet``'s exit-0/exit-free contract — it must precede
    the ``{ … }`` post-check groups that ``exit`` the remote shell).
    """
    if drop_lanes is None:
        import cli_drop_gateway as dg
        drop_lanes = dg.DROP_LANES
    node = _nodename_for_entry(remote)
    user = remote.get("user", "")
    lane = drop_lanes.get((node, user))
    if lane is None or lane.host not in (live_hosts or {}):
        return ""
    port = live_hosts[lane.host]
    return (
        '{ python3 -c '
        '"import cli_drop_gateway,sys; '
        'cli_drop_gateway.write_drop_marker(sys.argv[1], int(sys.argv[2]))" '
        '%s %d 2>/dev/null || true; }' % (shlex.quote(lane.host), int(port))
    )


def _nodename_for_entry(remote):
    """The box nodename for a fleet entry — the SAME derivation the ingress
    consumer + the push filedrop-port harvest use (`cli_drop_lanes`), so the
    marker snippet's lane lookup can never disagree with the DROP_LANES key."""
    import cli_drop_lanes
    return cli_drop_lanes._nodename_for_entry(remote)
