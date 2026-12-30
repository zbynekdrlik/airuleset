"""airuleset webterm: the STEPAN lane on the controller (#1638, owner 30.12.2026).

The shape of ``cli_webterm_patrik.py``: a controller-born lane for one person behind the shared
tunnel. ONE tab, the session of the project account shading@dev1, the same one the owner
opens (``profiles.stepan_inventory``).

SECURITY NOTE. The connect allowlist and the forced-command key open that one account, without
sudo. In its window the person can do what the project can: its Claude, its write access to the
shading repository, its computers behind the fleet gateway, the certificate of its page, its
peer links (a message it sends reaches other projects as shading's). The person has no account
and no key; the Access allow-list, read from the controller's private ``webterm-people.json``,
is the whole authorization. To take the access away delete the Access app: an emptied list is
refused by the apply and changes nothing at Cloudflare.
"""
import cli_webterm_lane as lane
import cli_webterm_profiles as profiles

STEPAN_GATEWAY_USER = profiles.STEPAN_GATEWAY_USER

# The next free pair after alex (7690/8088); #663: UNIX sockets, not these TCP ports.
WEBTERM_STEPAN_TTYD_PORT = 7691
WEBTERM_STEPAN_GATEWAY_PORT = 8089

_STEPAN_GO_LIVE = (
    "  webterm(stepan): needs setup to go live (#1638):\n"
    "    1. The lane key %s and its public half in\n"
    "       cli_webterm_only.WEBTERM_CONTROLLER_LANE_PUBKEYS.\n"
    "    2. Its line on shading@dev1: airuleset.py account-bootstrap\n"
    "       --apply shading.\n"
    "    3. The address in ~/.config/airuleset/webterm-people.json, then\n"
    "       `airuleset.py webterm-access --apply`; the next install adds the CNAME.\n"
    % profiles.WEBTERM_STEPAN_IDENTITY)


def _spec():
    """Read FRESH each call, so a test that patches a port sees it."""
    return lane.controller_lane_spec(
        "stepan", profile=profiles.STEPAN, gateway_user=STEPAN_GATEWAY_USER,
        ttyd_port=WEBTERM_STEPAN_TTYD_PORT, gateway_port=WEBTERM_STEPAN_GATEWAY_PORT,
        scoped_inventory="Scoped inventory (#1638, owner 30.12.2026):\n"
                         "# ONE tab, shading@dev1, via the dedicated\n"
                         "# webterm_stepan lane key.",
        go_live=_STEPAN_GO_LIVE)


def render_stepan_ttyd_unit():
    return lane.render_ttyd_unit(_spec())


def render_stepan_gateway_unit():
    return lane.render_gateway_unit(_spec())


def _write_stepan_artifacts():
    return lane.write_artifacts(_spec())


def prerequisites_ready():
    """(ok, reason): the lane's own check; only the controller's install calls it."""
    return lane.prerequisites_ready(_spec())


def setup_webterm_stepan_tunnel(run=None):
    """No-op: the controller's shared tunnel is provisioned centrally."""
    return True


def setup_webterm_stepan_service(run=None):
    """Called by the controller's install alone. True on success."""
    return lane.setup_service(
        _spec(), run=run,
        prereq_fn=prerequisites_ready,
        write_artifacts_fn=_write_stepan_artifacts,
        tunnel_fn=setup_webterm_stepan_tunnel)
