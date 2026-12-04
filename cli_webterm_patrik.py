"""airuleset webterm — the PATRIK lane on the controller (#1432, owner 4.12.2026).

The Slovnormal store manager's own webterm. It is a controller-born
single-human lane in the #1205 shape (``lane.controller_lane_spec``, the shape
the retired timo lane used):

  * ``shared_tunnel=True`` — the controller's ONE multi-ingress cloudflared
    tunnel fronts patrik.newlevel.media (an ingress rule is derived from this
    spec by ``cli_webterm._setup_controller_webterm``), so there is no per-lane
    tunnel UUID/creds/unit. DNS is the #983 managed CNAME
    (``cli_cloudflare_dns.MANAGED_RECORDS``), gated on the Access app.
  * ``identity_key=None`` — the #867 choice for a new lane: the
    gateway/dashboard come up as soon as ttyd exists, and the single ssh tab
    fails VISIBLY until the lane key and its forced-command line land.

Session set: exactly ONE tab — the ``sn-patrik@subdev`` project account
(declared in cli_account_bootstrap.SERVICE_ACCOUNTS), attaching its shared tmux
session through the dedicated ``profiles.WEBTERM_PATRIK_IDENTITY`` lane key.

SECURITY NOTE (honest, #612 R1 shape). The PUBLIC Access-gated path reaches ONLY
the one-member set {sn-patrik} — Patrik's connect allowlist can never resolve an
owner-realm box, a stream, or another person's account. Patrik has NO unix
account, NO ssh key and NO password anywhere: his whole authorization is the
Access allow-list. sn-patrik is a separate uid with NO sudo, NO secrets and
issues-only App tokens; its bootstrap bars su/pkexec. In Odoo, Claude acts with
Patrik's own Odoo rights (his own MCP login). The gateway runs under the
controller's `airuleset` account (the accepted #870 F4c residue shared by every
lane); its 0700 runtime-dir UNIX sockets are the local boundary (#663).
"""
import cli_webterm_profiles as profiles
import cli_webterm_lane as lane

PATRIK_GATEWAY_USER = profiles.PATRIK_GATEWAY_USER

# Port pair — the next free pair after zbynek (7686/8084); timo's retired
# 7687/8085 are left unused. #663 the gateway + ttyd bind UNIX sockets in the
# account runtime dir (NOT these TCP ports).
WEBTERM_PATRIK_TTYD_PORT = 7688
WEBTERM_PATRIK_GATEWAY_PORT = 8086

_PATRIK_GO_LIVE = (
    "  webterm(patrik): needs setup to go live (#1432, supervisor) —\n"
    "    1. Mint the LANE key on the controller: ssh-keygen -t ed25519 -N ''\n"
    "       -C webterm-patrik-controller -f %s (0600).\n"
    "       Paste its PUBLIC key into cli_webterm_only.\n"
    "       WEBTERM_CONTROLLER_LANE_PUBKEYS['patrik'] and add 'patrik' to\n"
    "       sn-patrik's webterm_sessions (cli_account_bootstrap).\n"
    "    2. airuleset.py account-bootstrap --apply sn-patrik (writes the\n"
    "       forced-command line for the patrik key on sn-patrik@subdev).\n"
    "    3. AUTH: NO password. `airuleset.py webterm-access --apply` creates the\n"
    "       Access app for patrik.newlevel.media (allow-list = Patrik's e-mail);\n"
    "       the next controller install then upserts the managed DNS CNAME\n"
    "       (it is gated on that Access app) onto the shared controller tunnel.\n"
    "    4. Verify: the patrik dashboard opens the sn-patrik tab (Playwright).\n"
    % profiles.WEBTERM_PATRIK_IDENTITY)


def _spec():
    """Build patrik's LaneSpec through the shared controller-lane helper, read
    FRESH each call so a test that patches a ``WEBTERM_PATRIK_*`` port sees it."""
    return lane.controller_lane_spec(
        "patrik", profile=profiles.PATRIK, gateway_user=PATRIK_GATEWAY_USER,
        ttyd_port=WEBTERM_PATRIK_TTYD_PORT, gateway_port=WEBTERM_PATRIK_GATEWAY_PORT,
        scoped_inventory="Scoped inventory (#1432, owner 4.12.2026):\n"
                         "# ONE tab — the sn-patrik@subdev project account, via\n"
                         "# the dedicated webterm_patrik lane key (a forced-\n"
                         "# command line on sn-patrik only). Patrik has no\n"
                         "# account, key or password anywhere.",
        go_live=_PATRIK_GO_LIVE)


def render_patrik_ttyd_unit():
    return lane.render_ttyd_unit(_spec())


def render_patrik_gateway_unit():
    return lane.render_gateway_unit(_spec())


def _write_patrik_artifacts():
    """Write the scoped inventory + dashboard + launcher + units. NO credential
    and NO ssh key is embedded. Thin wrapper over the shared engine."""
    return lane.write_artifacts(_spec())


def prerequisites_ready():
    """(ok, reason) — True only on the controller as `airuleset` (LANE_HOST
    acceptance branch) with ttyd installed. Every False is a SAFE no-op."""
    return lane.prerequisites_ready(_spec())


def setup_webterm_patrik_tunnel(run=None):
    """No-op: the controller's shared tunnel is provisioned centrally."""
    return True


def setup_webterm_patrik_service(run=None):
    """Controller-only: provision the patrik gateway. Prerequisite-gated so any
    other install is a safe no-op. Returns True on success."""
    return lane.setup_service(
        _spec(), run=run,
        prereq_fn=prerequisites_ready,
        write_artifacts_fn=_write_patrik_artifacts,
        tunnel_fn=setup_webterm_patrik_tunnel)
