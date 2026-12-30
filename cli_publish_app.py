"""#1370 — `airuleset.py publish-app`: the ONE path to publish an app.

A published app = its box's Cloudflare tunnel + a Cloudflare Access app (owner
18.11.2026: "ak to pozerám na zborovej sieti tak bez hesla, ak z internetu tak
cez cloudflare auth"). Never a router change.

    airuleset.py publish-app <host> --tunnel <uuid> --origin <url>
        [--origin-server-name X] [--apply]

The order is fixed, and a failed step stops the chain:
  1. Access app FIRST (self_hosted, 730h, allow = the people list below, owner +
     marek for a host that is not in it). An existing app is left as is.
  2. A look at the tunnel, remotely managed (`cli_tunnel_remote_config`): the
     line `tunnel:` names what stands behind the UUID. A locally managed
     tunnel is refused (a PUT would convert it and its local ingress would stop
     counting); so is a host routed elsewhere, and a tunnel that leads every
     name to an app (a wildcard, a last rule that is no `http_status:`).
  3. Proxied CNAME `<uuid>.cfargotunnel.com`, create-only
     (`cli_drop_golive.ensure_cname_create_only`); an existing A/AAAA record or
     a CNAME pointing elsewhere is a conflict, never overwritten. A new name for
     a way that is open already is refused, it would open it before its login.
  4. The way in the tunnel LAST, and only when the login answers at the name:
     Cloudflare takes up to a minute to put a new Access app in front (#1633),
     and until this write the tunnel gives the name a 404. The rule goes before
     the catch-all, every other rule and config key is kept.

`--public` (issue 1403) replaces step 1: only a host in the owner-confirmed
`cli_published_apps.PUBLIC_APPS` table, and the host must have NO Access app
(an existing one stops the chain, untouched). The app limits what it serves.

Dry-run by default (reads only, prints the plan). `--apply` writes, and is
refused from a git worktree checkout (#1115). Idempotent: a second run reports
every step unchanged.

    airuleset.py publish-app --sync-people [--apply]

`--sync-people` (issue 1442) keeps WHO may log in to each app: the allow
policy of every host in the PRIVATE controller config `ACCESS_PEOPLE_FILE`
(`{"<host>": ["<address>", ...]}`, never in git: the repo is public) gets the
e-mail includes default pair + that host's extra addresses, nothing else.
`{"<host>": {"only": ["<address>", ...]}}` is the whole list, without the
default pair: for an app whose readers the owner named one by one.
The people policy is the one named `PUBLISH_ALLOW_POLICY_NAME`, or (apps from
before publish-app) the one allow policy with e-mail includes; not exactly one
is refused, and so is a host whose allow list another declared table owns
(webterm, drop lanes, service routes). Bypass and service-token rules and
every non-e-mail include are never touched; the payload is the policy as read
on its own, with only the e-mail includes replaced. Output is counts only,
never an address; `--apply` reads each written policy back and compares every
field. A project asks for a person through an airuleset ticket, never edits
Access.
"""
from __future__ import annotations

import http.client
import json
import os
import re
import socket
import sys
import time
import urllib.parse

import cli_published_apps as table
import cli_webterm_access as wa

ZONE = "newlevel.media"
_UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
_LABEL_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")
_ORIGIN_RE = re.compile(r"^(?:https?://[^\s]+|unix:/[^\s]+|http_status:\d{3})$")

REFUSE_PUBLIC = (
    "REFUSED: %s is not in PUBLIC_APPS (cli_published_apps.py). A public app "
    "(no Cloudflare Access) is an opt-in PER APP that the OWNER confirms (issue "
    "1403). Default = Cloudflare Access only; nothing was changed.")


class ListingError(Exception):
    """The list of Access apps cannot be trusted: nothing is judged by it."""


def list_apps(client):
    st, body = client._call("GET", client._base("/apps?per_page=1000"))
    if not wa._ok(st, body):
        raise ListingError("cannot read Access apps (HTTP %s): %s"
                           % (st, wa._first_err(body)))
    apps = body.get("result") or []
    total = (body.get("result_info") or {}).get("total_count")
    if isinstance(total, int) and total > len(apps):
        raise ListingError("Access app listing is paged (%d of %d) — refusing "
                           "to judge a partial listing" % (len(apps), total))
    return apps


def load_client():
    """The Access client, token never printed. None + a stderr line on failure."""
    try:
        token = wa._load_token()
    except OSError as e:
        print("publish-app: cannot read token %s: %s"
              % (wa.WEBTERM_ACCESS_TOKEN_FILE, e), file=sys.stderr)
        return None
    if not token:
        print("publish-app: token file %s is empty"
              % wa.WEBTERM_ACCESS_TOKEN_FILE, file=sys.stderr)
        return None
    return wa.AccessClient(wa.WEBTERM_ACCESS_ACCOUNT_ID, token=token)


def refused_from_worktree(what, is_worktree_fn=None):
    """True (after the shared LOUD line) when a live write runs from a git
    worktree checkout (#1115/#972)."""
    import cli_drop_lanes as dl
    if (is_worktree_fn or dl._repo_is_worktree_checkout)():
        dl._refuse_worktree_live_write(what)
        return True
    return False


def _host_error(host, zone=ZONE):
    """None when `host` is ONE flat label under the zone, else the refusal."""
    suffix = "." + zone
    if not host.endswith(suffix):
        return "host %r is not in the zone %s" % (host, zone)
    if not _LABEL_RE.match(host[:-len(suffix)]):
        # *.newlevel.media Universal SSL covers ONE level only (#664).
        return ("host %r must be ONE flat label under %s (the edge certificate "
                "covers one level only)" % (host, zone))
    return None


def validate(host, tunnel_id, origin, zone=ZONE):
    """None when the arguments are publishable, else the refusal text."""
    host = (host or "").strip().lower()
    err = _host_error(host, zone)
    if err:
        return err
    if not _UUID_RE.match((tunnel_id or "").lower()):
        return "--tunnel %r is not a tunnel UUID" % tunnel_id
    if not _ORIGIN_RE.match(origin or ""):
        return "--origin %r is not an http(s)://, unix:/ or http_status: service" % origin
    return None


def access_payload(host, extras=None):
    """The new app with its allow policy inline."""
    allow = {"name": table.PUBLISH_ALLOW_POLICY_NAME, "decision": "allow",
             "precedence": 1,
             "include": [{"email": {"email": e}} for e in allowed(extras)]}
    return {"name": "app — %s" % host, "domain": host, "type": "self_hosted",
            "session_duration": table.PUBLISH_SESSION_DURATION,
            "auto_redirect_to_identity": False, "allowed_idps": [],
            "app_launcher_visible": False, "policies": [allow]}


def ingress_rule(host, origin, origin_server_name=None):
    rule = {"hostname": host, "service": origin}
    if origin_server_name:
        rule["originRequest"] = {"originServerName": origin_server_name}
    return rule


def plan_ingress(ingress, rule):
    """`(new_ingress | None, action, error)`: None + `unchanged` when the host
    already routes exactly there; an error when it routes elsewhere or the
    list has no catch-all last."""
    ingress = list(ingress or [{"service": "http_status:404"}])     # a new tunnel has none yet
    if ingress[-1].get("hostname"):
        return None, "", "tunnel ingress has no catch-all last rule — refusing"
    if not str(ingress[-1].get("service")).startswith("http_status:") or any("*" in str(r.get("hostname")) for r in ingress):
        return None, "", "the tunnel leads every name to an app, a new one would be open before its login — refusing"
    for r in ingress:
        if (r.get("hostname") or "").lower() == rule["hostname"]:
            same = (r.get("service") == rule["service"] and not r.get("path")
                    and ((r.get("originRequest") or {}).get("originServerName")
                         == (rule.get("originRequest") or {}).get("originServerName")))
            if same:
                return None, "unchanged", ""
            return None, "", ("%s already routes to %r — left UNTOUCHED (refusing "
                              "to overwrite a route)" % (rule["hostname"], r))
    return ingress[:-1] + [rule] + ingress[-1:], "insert", ""


# --------------------------------------------------------------------------- #
# Steps (each returns True on ok and prints its line)
# --------------------------------------------------------------------------- #

def step_access(client, host, *, dry_run, out, extras=None):
    app, (st, body) = client.find_app_by_domain(host)
    if st != 200:
        print("  [ERROR] access: cannot read Access apps (HTTP %s): %s"
              % (st, wa._first_err(body)), file=out)
        return False
    if app is not None:
        allows = [p for p in app.get("policies") or [] if p.get("decision") == "allow"]
        if not allows:
            print("  [ERROR] access: app %s exists with NO allow policy — fix by hand"
                  % host, file=out)
            return False
        have = set().union(*(_email_keys(p.get("include")) for p in allows))
        if extras is not None and have != {e.casefold() for e in allowed(extras)}:
            print("  [ERROR] access: app %s exists with another list of people than the "
                  "people config — run --sync-people --apply first" % host, file=out)
            return False
        if isinstance(extras, WholeList) and (wide := lets_in_others(app, people_policy(app)[0] or {})):
            print("  [ERROR] access: app %s: %s lets in others than the `only` list — fix "
                  "by hand" % (host, wide), file=out)
            return False
        print("  [ok] access: app %s exists (id %s) — unchanged" % (host, app.get("id")),
              file=out)
        return True
    if dry_run:
        print("  [would] access: create app %s (730h, allow %d address(es)%s)"
              % (host, len(allowed(extras)), ", the whole list from the people config"
                 if isinstance(extras, WholeList) else ", the default pair included"), file=out)
        return True
    st, body = client.create_app(access_payload(host, extras))
    if not wa._ok(st, body):
        print("  [ERROR] access: create app FAILED (HTTP %s): %s"
              % (st, _safe_err(body)), file=out)
        return False
    app = body.get("result") or {}
    print("  [changed] access: created app %s (id %s)" % (host, app.get("id")), file=out)
    return True


def _covers(domain, host):
    """True when an Access app on `domain` gates `host` or a path under it."""
    d = (domain or "").strip().lower().rstrip("/")
    return d == host or d.startswith(host + "/")


def step_no_access(client, host, *, out):
    """`--public`: there must be NO Access app on the host or on any path under
    it (one would make the "public" app a login page, or gate part of it). The
    listing is the paged-guarded `list_apps`, so a partial listing fails closed.
    An existing app is left untouched and stops the chain."""
    try:
        apps = list_apps(client)
    except ListingError as e:
        print("  [ERROR] access: %s" % e, file=out)
        return False
    hits = [a for a in apps if _covers(a.get("domain"), host)]
    if hits:
        print("  [ERROR] access: %s is declared PUBLIC but has Access app(s) %s — "
              "left UNTOUCHED; resolve by hand"
              % (host, ", ".join("%s (id %s)" % (a.get("domain"), a.get("id"))
                                 for a in hits)), file=out)
        return False
    print("  [ok] access: no Access app on %s or its paths — PUBLIC by owner "
          "confirmation: %s" % (host, table.PUBLIC_APPS[host]), file=out)
    return True


def tunnel_line(tunnel, connectors, ingress):
    """What stands behind the UUID, for the reader of the plan: a wrong tunnel gives the
    same login page as the right one, so nothing after it shows the mistake (#1561)."""
    names = [str(r["hostname"]) for r in ingress or [] if isinstance(r, dict) and r.get("hostname")]
    boxes = sorted({str(c.get("id") or "?")[:8] for c in connectors or [] if isinstance(c, dict)})
    return "%s, %s, serves %s, connector %s" % (
        tunnel.get("name") or "?", tunnel.get("status") or "?",
        ", ".join(names) or "nothing yet", ", ".join(boxes) or "NONE")


def look_at_tunnel(client, tunnel_id, rule, *, out, say=True):
    """`(config, changes)`: the tunnel's config with `rule` in it, and whether that is new;
    `(None, False)` when the rule cannot go there. Reads only."""
    st, t = client.get_tunnel(tunnel_id)
    if not wa._ok(st, t):
        print("  [ERROR] ingress: cannot read tunnel %s (HTTP %s): %s"
              % (tunnel_id, st, wa._first_err(t)), file=out)
        return None, False
    if not (t.get("result") or {}).get("remote_config"):
        print("  [ERROR] ingress: tunnel %s is LOCALLY managed — refusing (a PUT "
              "would convert it and drop its local ingress)" % tunnel_id, file=out)
        return None, False
    st, c = client.get_config(tunnel_id)
    if not wa._ok(st, c):
        print("  [ERROR] ingress: cannot read config (HTTP %s): %s"
              % (st, wa._first_err(c)), file=out)
        return None, False
    config = dict(((c.get("result") or {}).get("config")) or {})
    st, n = client.get_connectors(tunnel_id)
    if not wa._ok(st, n):
        print("  [ERROR] ingress: cannot read the connectors of %s (HTTP %s): %s"
              % (tunnel_id, st, wa._first_err(n)), file=out)
        return None, False
    if say:
        print("  [look] tunnel: %s" % tunnel_line(t["result"], n.get("result"), config.get("ingress")), file=out)
    new, action, err = plan_ingress(config.get("ingress"), rule)
    if err:
        print("  [ERROR] ingress: " + err, file=out)
        return None, False
    if action == "unchanged":
        return config, False
    return {**config, "ingress": new}, True       # every other key (warp-routing, ...) kept


def step_ingress(client, tunnel_id, rule, *, dry_run, out):
    """Write the way. The config is read again: the write replaces all of it, and the wait for
    the login is long enough for another change."""
    config, changes = look_at_tunnel(client, tunnel_id, rule, out=out, say=False)
    if config is None:
        return False
    if not changes:
        print("  [ok] ingress: %s -> %s on %s — unchanged"
              % (rule["hostname"], rule["service"], tunnel_id), file=out)
        return True
    line = "insert %s -> %s before the catch-all of %s" % (
        rule["hostname"], rule["service"], tunnel_id)
    if dry_run:
        print("  [would] ingress: " + line, file=out)
        return True
    st, p = client._call("PUT", client._tunnel(tunnel_id, "/configurations"),
                         {"config": config})
    if not wa._ok(st, p):
        print("  [ERROR] ingress: PUT FAILED (HTTP %s): %s" % (st, wa._first_err(p)),
              file=out)
        return False
    print("  [changed] ingress: " + line, file=out)
    return True


LOGIN_IN_A_ROW, LOGIN_PAUSE_S, LOGIN_WAIT_S = 5, 3, 90     # with its last question under the 120 s of a command of Claude Code
BESIDE = "zbynek." + ZONE       # a name of the same zone that is always there


class _At(http.client.HTTPSConnection):
    """HTTPS to `host` at one given address."""

    def __init__(self, address, host):
        super().__init__(host, timeout=4)
        self._address = address

    def connect(self):
        self.sock = self._context.wrap_socket(
            socket.create_connection((self._address, 443), self.timeout), server_hostname=self.host)


def _ask(address, host):
    """`(status, Location)` of the first page of `host` at `address`."""
    conn = _At(address, host)
    try:
        conn.request("GET", "/", headers={"User-Agent": "airuleset"})
        r = conn.getresponse()
        return r.status, r.getheader("Location") or ""
    finally:
        conn.close()


def _edges():
    """Where Cloudflare answers for the zone. Not looked up by a new name: a resolver that is asked
    too early remembers for long that there is none."""
    return sorted({a[4][0] for a in socket.getaddrinfo(BESIDE, 443, socket.AF_INET, socket.SOCK_STREAM)})


def login_answers(host):
    """Does the login of Cloudflare answer for `host`, at every address of the zone?"""
    try:
        where = _edges()
        for address in where:
            status, to = _ask(address, host)
            if status != 302 or not (urllib.parse.urlsplit(to).hostname or "").endswith(".cloudflareaccess.com"):
                return False
        return bool(where)
    except _TRANSPORT_ERRORS:      # airuleset:script-ok it is asked again, and no answer keeps the way shut
        return False


def step_login(host, *, way_open, dry_run, login, clock, out):
    """Wait until the login is in front of `host`; the way to the app opens only then."""
    if dry_run:
        print("  [would] login: wait until it answers at %s" % host, file=out)
        return True
    print("  [wait] login: until it answers at %s, up to %d s" % (host, LOGIN_WAIT_S), file=out)
    out.flush()                    # a command that is cut off here has said what it did
    end, in_a_row = clock.monotonic() + LOGIN_WAIT_S, 0
    while in_a_row < LOGIN_IN_A_ROW:
        clock.sleep(LOGIN_PAUSE_S)
        in_a_row = in_a_row + 1 if login(host) else 0
        if clock.monotonic() >= end:
            print("  [ERROR] login: does not answer at %s — %s" % (
                host, "the way to the app was open before this run, so the app is OPEN: look at it now" if way_open
                else "the way to the app stays shut; run it again"), file=out)
            return False
    print("  [ok] login: answers at %s" % host, file=out)
    return True


def step_dns(client, host, tunnel_id, *, dry_run, out, zone=ZONE, way_open=False):
    import cli_cloudflare_dns as dns
    import cli_drop_golive as golive
    zone_id, (st, body) = client.get_zone_id(zone)
    if zone_id is None:
        print("  [ERROR] dns: zone %s (HTTP %s): %s" % (zone, st, dns._first_err(body)),
              file=out)
        return False
    for rtype in ("A", "AAAA"):
        rec, (st, body) = client.find_record(zone_id, host, rtype)
        if st != 200:
            print("  [ERROR] dns: cannot list %s records (HTTP %s)" % (rtype, st), file=out)
            return False
        if rec is not None:
            print("  [ERROR] dns: %s already has an %s record %r — left UNTOUCHED; "
                  "remove it by hand, then re-run" % (host, rtype, rec.get("content")),
                  file=out)
            return False
    content = golive._cname_content(tunnel_id)
    for plan in (True, False) if not dry_run else (True,):
        r = golive.ensure_cname_create_only(
            client, zone, host, content, "published app, issue 1370 publish-app",
            dry_run=plan)
        if way_open and r["action"] == "would_create":
            print("  [ERROR] dns: the tunnel leads %s to the app already, so its name would open it before the "
                  "login — take the rule out of the tunnel, then run it again" % host, file=out)
            return False
        if not r["ok"]:
            break
    if not r["ok"]:
        print("  [ERROR] dns: %s" % r["error"], file=out)
        return False
    tag = {"unchanged": "ok", "would_create": "would"}.get(r["action"], "changed")
    print("  [%s] dns: CNAME %s -> %s (proxied) %s" % (tag, host, content, r["action"]),
          file=out)
    return True


def publish(host, tunnel_id, origin, *, origin_server_name=None,
            dry_run=True, access_client, tunnel_client, dns_client, out=None,
            public=False, public_table=None, extras=None, login=login_answers, clock=None):
    """Run the steps in order; returns the exit code. `extras`: the host's
    entry of the people config, so a new app never opens to anybody else."""
    out = out if out is not None else sys.stdout
    public_table = table.PUBLIC_APPS if public_table is None else public_table
    host = (host or "").strip().lower()
    tunnel_id = (tunnel_id or "").strip().lower()
    err = validate(host, tunnel_id, origin)
    if err:
        print("publish-app: REFUSED: " + err, file=out)
        return 2
    if public and host not in public_table:
        print("publish-app: " + REFUSE_PUBLIC % host, file=out)
        return 2
    print("publish-app %s [%s]" % (host, "DRY-RUN (no writes)" if dry_run else "APPLY"),
          file=out)
    rule = ingress_rule(host, origin, origin_server_name)
    try:
        if public:
            ok = step_no_access(access_client, host, out=out)
        else:
            ok = step_access(access_client, host, dry_run=dry_run, out=out, extras=extras)
        if ok:
            config, changes = look_at_tunnel(tunnel_client, tunnel_id, rule, out=out)
            ok, way_open = config is not None, not changes and not public
        ok = ok and step_dns(dns_client, host, tunnel_id, dry_run=dry_run, out=out, way_open=way_open)
        if not public:
            ok = ok and step_login(host, way_open=way_open, dry_run=dry_run, login=login, clock=clock or time, out=out)
        ok = ok and step_ingress(tunnel_client, tunnel_id, rule, dry_run=dry_run, out=out)
    except _TRANSPORT_ERRORS as e:
        print("  [ERROR] Cloudflare did not answer (%s), the last write may have landed — run it again, "
              "it goes on from there" % type(e).__name__, file=out)
        ok = False
    if not ok:
        print("  stopped: a later step never runs after a failed one", file=out)
        return 1
    if dry_run:
        print("  (dry-run — nothing changed; re-run with --apply)", file=out)
    return 0


# --------------------------------------------------------------------------- #
# --sync-people (issue 1442): who may log in to each app
# --------------------------------------------------------------------------- #

ACCESS_PEOPLE_FILE = "~/.config/airuleset/access-people.json"
# Fields Cloudflare sets itself: never sent back on the PUT.
_POLICY_READ_ONLY = ("id", "uid", "created_at", "updated_at", "app_count", "reusable")
_ADDRESS_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_HOSTISH_RE = re.compile(r"^[a-z0-9.-]{1,253}$")
_REDACT_RE = re.compile(r"\S*@\S*")
# A transport failure of one call: URLError / timeout (OSError), a non-JSON or
# non-UTF-8 body (ValueError), a truncated response (HTTPException).
_TRANSPORT_ERRORS = (OSError, ValueError, http.client.HTTPException)


class PeopleConfigError(Exception):
    """The people config is unusable. The message never carries an address."""


class WholeList(tuple):
    """The addresses of an `only` entry: all who may log in, no default pair."""


def allowed(extras):
    """Every address of a host's allow list."""
    pair = () if isinstance(extras, WholeList) else tuple(table.PUBLISH_ALLOWED_EMAILS)
    return pair + tuple(extras or ())


class _JsonObject(list):
    """A JSON object kept as its (key, value) pairs, so a repeated key is seen
    (a plain dict drops it) and `{}` never passes for an empty list."""


def _redact(text):
    """Any address-shaped token in a message from elsewhere -> `<address>`."""
    return _REDACT_RE.sub("<address>", str(text))


def _safe_err(body):
    """The first error of a Cloudflare body, redacted BEFORE it is cut: a cut
    first could keep the head of an address that `_redact` no longer sees."""
    errs = body.get("errors") if isinstance(body, dict) else None
    first = errs[0] if isinstance(errs, list) and errs else body
    text = first.get("message", first) if isinstance(first, dict) else first
    return _redact(text)[:200]


def declared_elsewhere(host):
    """The table whose own tool already sets `host`'s allow list, else None.
    A second writer would undo that tool on every run, and the default pair
    must never land on a person's terminal or drop lane."""
    import cli_drop_gateway as dg
    import cli_service_routes as sr
    tables = (("cli_webterm_access.WEBTERM_ACCESS_APPS",
               [s.get("hostname") for s in wa.WEBTERM_ACCESS_APPS.values()]),
              ("cli_drop_gateway.DROP_ACCESS_APPS", list(dg.DROP_ACCESS_APPS)),
              ("cli_service_routes.CONTROLLER_SERVICE_ROUTES",
               [r.get("hostname") for r in sr.CONTROLLER_SERVICE_ROUTES]))
    for name, hosts in tables:
        if host in {wa._norm_domain(h) for h in hosts}:
            return name
    return None


def _people_entries(path, data):
    """Validated `{host: (address, ...)}`. A host is named only when it is
    shaped like a host name (an address can never hide in it); an address is
    only ever named by its position."""
    if not isinstance(data, _JsonObject):
        raise PeopleConfigError("%s must be a JSON object {\"<host>\": [\"<address>\", "
                                "...]}" % path)
    pair = {e.casefold() for e in table.PUBLISH_ALLOWED_EMAILS}
    people = {}
    for i, (key, value) in enumerate(data, 1):
        host = key.strip().lower()
        name = host if _HOSTISH_RE.match(host) else "entry #%d" % i
        if _host_error(host):
            raise PeopleConfigError("%s is not a flat <name>.newlevel.media host" % name)
        if host in people:
            raise PeopleConfigError("%s is listed twice" % name)
        owner = declared_elsewhere(host)
        if owner:
            raise PeopleConfigError("%s is declared in %s, whose own tool sets its "
                                    "allow list — remove it here" % (name, owner))
        whole = isinstance(value, _JsonObject) and [k for k, _v in value] == ["only"]
        if whole:
            value = value[0][1]
        if type(value) is not list:
            raise PeopleConfigError("%s: the value must be a list of addresses, or "
                                    "{\"only\": [...]} for the whole list" % name)
        if whole and not value:
            raise PeopleConfigError("%s: an empty `only` list lets nobody in" % name)
        addresses, seen = [], set()
        for j, raw in enumerate(value, 1):
            address = raw.strip() if isinstance(raw, str) else ""
            key_ = address.casefold()
            if not _ADDRESS_RE.match(address):
                raise PeopleConfigError("%s: address #%d is not an e-mail address"
                                        % (name, j))
            if key_ in pair and not whole:
                raise PeopleConfigError("%s: address #%d is already in the default pair "
                                        "(always included) — remove it" % (name, j))
            if key_ in seen:
                raise PeopleConfigError("%s: address #%d is listed twice" % (name, j))
            seen.add(key_)
            addresses.append(address)
        people[host] = WholeList(addresses) if whole else tuple(addresses)
    return people


def load_people(path=ACCESS_PEOPLE_FILE):
    """The extra addresses per host from the private config (the default pair
    is added by the sync). Raises PeopleConfigError, never naming an address."""
    try:
        with open(os.path.expanduser(path), encoding="utf-8") as f:
            raw = f.read()
    except FileNotFoundError:
        raise PeopleConfigError(
            "no people config at %s — it lives only on the controller, never in "
            "git: {\"<host>.newlevel.media\": [\"<address>\", ...]}" % path) from None
    except (OSError, UnicodeDecodeError) as e:
        raise PeopleConfigError("cannot read %s: %s"
                                % (path, getattr(e, "strerror", None) or type(e).__name__)
                                ) from None
    try:
        data = json.loads(raw, object_pairs_hook=_JsonObject)
    except json.JSONDecodeError as e:
        raise PeopleConfigError("%s is not valid JSON (line %d column %d)"
                                % (path, e.lineno, e.colno)) from None
    return _people_entries(path, data)


def extras_of(host, path=ACCESS_PEOPLE_FILE):
    """The entry of one host, None when there is no config or no entry. An
    unusable config raises: publishing must not guess who may log in."""
    real = os.path.expanduser(path)
    try:
        os.lstat(real)
    except FileNotFoundError:
        return None
    except OSError as e:
        raise PeopleConfigError("cannot read %s: %s" % (path, e.strerror)) from None
    return load_people(path).get(host)


def _email_of(include):
    """The address of a plain e-mail include, else None: every other kind
    (service token, group, domain, list, ...) is kept as it is."""
    if isinstance(include, dict) and len(include) == 1:
        inner = include.get("email")
        if isinstance(inner, dict) and isinstance(inner.get("email"), str):
            return inner["email"]
    return None


def _email_keys(include):
    return {e.casefold() for e in map(_email_of, include or []) if e is not None}


def _others(include):
    return sorted(json.dumps(i, sort_keys=True) for i in include or []
                  if _email_of(i) is None)


def people_policy(app):
    """`(policy, error)`: THE allow policy that holds the people. Exactly one
    allow policy may be named PUBLISH_ALLOW_POLICY_NAME or carry an e-mail
    include; none or several, a reusable or an id-less one = an error."""
    found = [p for p in app.get("policies") or [] if p.get("decision") == "allow"
             and (p.get("name") == table.PUBLISH_ALLOW_POLICY_NAME
                  or _email_keys(p.get("include")))]
    if len(found) != 1:
        return None, ("%d allow policies hold people (named %r or with an e-mail "
                      "include), need exactly one — fix by hand"
                      % (len(found), table.PUBLISH_ALLOW_POLICY_NAME))
    pol = found[0]
    if pol.get("reusable"):
        return None, ("allow policy %s is a REUSABLE policy shared with other apps — "
                      "refusing" % pol.get("id"))
    if not pol.get("id"):
        return None, "the allow policy carries no id — refusing"
    return pol, None


def lets_in_others(app, policy):
    """What lets in people outside an `only` list, or None: another allow or
    bypass policy, or an include that is no address and no service token."""
    for pol in app.get("policies") or []:
        if pol.get("id") != policy.get("id") and pol.get("decision") in ("allow", "bypass"):
            return "policy %s (%s)" % (pol.get("id"), pol.get("decision"))
    for i in policy.get("include") or []:
        if _email_of(i) is None and "service_token" not in i:
            return "the include %s" % "+".join(sorted(i))
    return None


def plan_people(policy, extras):
    """`(new_include, added, removed, kept)`: every non-e-mail include kept as
    read (`kept` of them), the e-mail includes = `allowed(extras)`."""
    target = allowed(extras)
    include = policy.get("include") or []
    have, want = _email_keys(include), {e.casefold() for e in target}
    kept = [i for i in include if _email_of(i) is None]
    new = kept + [{"email": {"email": e}} for e in target]
    return new, len(want - have), len(have - want), len(kept)


def _policy_path(client, app_id, policy_id):
    return client._base("/apps/%s/policies/%s" % (app_id, policy_id))


class _ObjectReplies:
    """The client, but a reply that is not a JSON object (null, a list) raises
    ValueError, a transport-class failure its host reports, instead of an
    AttributeError deep in a helper that stops the whole run."""

    def __init__(self, client):
        self._client = client

    def _base(self, suffix):
        return self._client._base(suffix)

    def _call(self, method, path, body=None):
        st, reply = self._client._call(method, path, body)
        if not isinstance(reply, dict):
            raise ValueError("the API reply is not a JSON object")
        return st, reply


def _read_policy(client, app_id, policy_id):
    """`(policy | None, http_status, body)` for one app-scoped policy."""
    st, body = client._call("GET", _policy_path(client, app_id, policy_id))
    pol = body.get("result") if wa._ok(st, body) else None
    return (pol if isinstance(pol, dict) and pol else None), st, body


def _guarded(fn, *args):
    """`(result, None)`, or `(None, <exception type>)` on a transport failure;
    only the type is ever printed (the exception text could carry a body)."""
    try:
        return fn(*args), None
    except _TRANSPORT_ERRORS as e:
        return None, type(e).__name__


def _same(a, b):
    """Read-back equality that lets Cloudflare fill in an empty default on
    write (null -> {}, missing -> false); a value it really changed differs."""
    return a == b or (not a and not b)


def sync_people_host(client, app, host, extras, *, dry_run, out):
    """Reconcile one app's people policy. The policy is picked from the app
    listing, then read on its own: the payload is built from that read (the
    listing may leave fields out). A transport failure is reported for what
    it is: before the PUT nothing was written, during it a write may have
    landed. Prints counts only; True on ok."""
    listed, err = people_policy(app)
    fresh = None
    if not err:
        res, broke = _guarded(_read_policy, client, app.get("id"), listed["id"])
        fresh, st, body = res or (None, None, None)
        if broke:
            err = "cannot read allow policy %s (%s)" % (listed["id"], broke)
        elif fresh is None:
            err = "cannot read allow policy %s (HTTP %s): %s" % (
                listed["id"], st, _safe_err(body))
        elif fresh.get("decision") != "allow" or fresh.get("reusable"):
            err = "allow policy %s changed since the listing — re-run" % listed["id"]
        elif isinstance(extras, WholeList) and lets_in_others(app, fresh):
            err = "%s lets in others than the `only` list — fix by hand" % lets_in_others(app, fresh)
    if err:
        print("  [ERROR] %s: %s — nothing written" % (host, _redact(err)), file=out)
        return False
    new, added, removed, kept = plan_people(fresh, extras)
    line = "%s: allow policy %s %r +%d -%d (%d e-mails%s)" % (
        host, listed["id"], _redact(fresh.get("name")), added, removed,
        len(allowed(extras)),
        ", %d other include(s) kept" % kept if kept else "")
    if not added and not removed:
        print("  [ok] %s — unchanged" % line, file=out)
        return True
    if dry_run:
        print("  [would] %s (dry run)" % line, file=out)
        return True
    payload = {k: v for k, v in fresh.items() if k not in _POLICY_READ_ONLY}
    payload["include"] = new
    # A PUT to the policy's own path: an update only, a create is impossible.
    res, broke = _guarded(client._call, "PUT",
                          _policy_path(client, app.get("id"), listed["id"]), payload)
    if broke:
        print("  [ERROR] %s: the write broke off (%s) — it may have landed; check "
              "by hand" % (line, broke), file=out)
        return False
    st, body = res
    if not wa._ok(st, body):
        # A 5xx can come from the edge after the API took the write.
        maybe = " — it may have landed; check by hand" if st >= 500 else ""
        print("  [ERROR] %s FAILED (HTTP %s): %s%s" % (line, st, _safe_err(body), maybe),
              file=out)
        return False
    res, broke = _guarded(_read_policy, client, app.get("id"), listed["id"])
    got, st, body = res or (None, None, None)
    if got is None:
        why = broke or "HTTP %s: %s" % (st, _safe_err(body))
        print("  [ERROR] %s written, but the read-back FAILED (%s) — check by hand"
              % (line, why), file=out)
        return False
    differs = [k for k in sorted(payload)
               if k != "include" and not _same(got.get(k), payload[k])]
    if (_email_keys(got.get("include")) != _email_keys(new)
            or _others(got.get("include")) != _others(new)):
        differs.insert(0, "include")
    if differs:
        print("  [ERROR] %s written, but the read-back DIFFERS in %s — check by hand"
              % (line, ", ".join(differs)), file=out)
        return False
    print("  [changed] %s, read back OK" % line, file=out)
    return True


def sync_people(client, people, *, dry_run=True, out=None):
    """Reconcile every host of `people`; a host that fails, its transport or
    a malformed reply included, never stops the others. Returns the exit
    code (1 when any host failed)."""
    out = out if out is not None else sys.stdout
    client = _ObjectReplies(client)
    print("publish-app --sync-people [%s]: %d host(s) from %s"
          % ("DRY-RUN (no writes)" if dry_run else "APPLY", len(people),
             ACCESS_PEOPLE_FILE), file=out)
    if not people:
        print("  nothing listed", file=out)
        return 0
    try:
        apps = list_apps(client)
    except ListingError as e:
        print("  [ERROR] %s — nothing written" % _redact(e), file=out)
        return 1
    except _TRANSPORT_ERRORS as e:
        print("  [ERROR] cannot read Access apps (%s) — nothing written"
              % type(e).__name__, file=out)
        return 1
    rc = 0
    for host in sorted(people):
        hits = [a for a in apps if wa._norm_domain(a.get("domain")) == host]
        if len(hits) != 1:
            print("  [ERROR] %s: %s" % (host, "%d Access apps on this domain — fix by "
                                        "hand" % len(hits) if hits else
                                        "no Access app — publish it first "
                                        "(airuleset.py publish-app)"), file=out)
            rc = 1
            continue
        if not sync_people_host(client, hits[0], host, people[host],
                                dry_run=dry_run, out=out):
            rc = 1
    if dry_run:
        print("  (dry-run — nothing changed; re-run with --apply)", file=out)
    return rc


def _cmd_sync_people(args, dry_run):
    given = [flag for flag, attr in (("<host>", "host"), ("--tunnel", "tunnel"),
                                     ("--origin", "origin"),
                                     ("--origin-server-name", "origin_server_name"),
                                     ("--public", "public"))
             if getattr(args, attr, None)]
    if given:
        print("publish-app: REFUSED: --sync-people syncs every host of %s and takes "
              "no %s" % (ACCESS_PEOPLE_FILE, ", ".join(given)))
        return 2
    try:
        people = load_people(getattr(args, "_people_file", None) or ACCESS_PEOPLE_FILE)
    except PeopleConfigError as e:
        print("publish-app --sync-people: %s" % e)
        return 1
    if not dry_run and refused_from_worktree(
            "publish-app --sync-people --apply", getattr(args, "_is_worktree_fn", None)):
        return 1
    client = getattr(args, "_access_client", None)
    if client is None and os.environ.get("PYTEST_CURRENT_TEST"):
        print("publish-app --sync-people: REFUSING the real Cloudflare API under "
              "pytest — inject a client")
        return 1
    client = client or load_client()
    if client is None:
        return 1
    return sync_people(client, people, dry_run=dry_run)


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #

def _clients():
    import cli_cloudflare_dns as dns
    import cli_tunnel_remote_config as trc
    access = load_client()
    tunnel = trc.load_client()
    if tunnel is None:
        print("publish-app: no tunnel token at %s" % trc.TOKEN_FILE, file=sys.stderr)
    try:
        dns_token = dns._load_token()
    except OSError as e:
        print("publish-app: cannot read DNS token %s: %s" % (dns.DNS_TOKEN_FILE, e),
              file=sys.stderr)
        dns_token = None
    if access is None or tunnel is None or not dns_token:
        return None
    return access, tunnel, dns.DnsClient(token=dns_token)


def cmd_publish_app(args):
    dry_run = not getattr(args, "apply", False)
    if getattr(args, "sync_people", False):
        return _cmd_sync_people(args, dry_run)
    if not (args.host and args.tunnel and args.origin):
        print("publish-app: REFUSED: <host>, --tunnel and --origin are required "
              "(only --sync-people takes none)")
        return 2
    host = (args.host or "").strip().lower()
    if not dry_run and refused_from_worktree(
            "publish-app --apply", getattr(args, "_is_worktree_fn", None)):
        return 1
    try:
        extras = extras_of(host, getattr(args, "_people_file", None) or ACCESS_PEOPLE_FILE)
    except PeopleConfigError as e:
        print("publish-app: %s" % e)
        return 1
    if extras is not None and getattr(args, "public", False):
        print("publish-app: REFUSED: %s has a list of people in the people config, so it "
              "is never opened without a login" % host)
        return 2
    clients = getattr(args, "_clients", None) or _clients()
    if clients is None:
        return 1
    access, tunnel, dns_client = clients
    return publish(host, args.tunnel, args.origin,
                   origin_server_name=getattr(args, "origin_server_name", None),
                   public=getattr(args, "public", False),
                   dry_run=dry_run, access_client=access, tunnel_client=tunnel,
                   dns_client=dns_client, extras=extras)


def register_parser(sub):
    p = sub.add_parser(
        "publish-app",
        help="#1370: publish an app = Access app (owner+marek, 730h) FIRST, then a "
             "proxied CNAME, then the tunnel ingress once the login answers; or "
             "--sync-people (issue 1442); dry-run by default")
    p.add_argument("host", nargs="?", default=None,
                   help="flat <name>.newlevel.media hostname (required to publish)")
    p.add_argument("--tunnel", default=None,
                   help="the box's tunnel UUID (required to publish)")
    p.add_argument("--origin", default=None,
                   help="ingress service, e.g. https://127.0.0.1:443 (required to "
                        "publish)")
    p.add_argument("--origin-server-name", dest="origin_server_name", default=None,
                   help="originRequest.originServerName (TLS SNI to the origin)")
    p.add_argument("--public", action="store_true",
                   help="NO Access app (only for a host in PUBLIC_APPS — the "
                        "owner confirms each app, issue 1403)")
    p.add_argument("--sync-people", dest="sync_people", action="store_true",
                   help="issue 1442: set the allow policy of every host in the "
                        "private %s to the default pair + its extra addresses, or "
                        "to its `only` list (prints counts only, never an address)"
                        % ACCESS_PEOPLE_FILE)
    p.add_argument("--apply", action="store_true",
                   help="write (default: read and print the plan)")
    return p
