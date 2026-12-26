"""airuleset webterm: the ALEX lane on the controller (#1583, owner 26.12.2026).

The shape of ``cli_webterm_patrik.py``: a controller-born lane for one person behind the shared
tunnel. ONE tab, the session of the project account wall-songs@dev1, the same one the owner
opens (``profiles.alex_inventory``).

SECURITY NOTE. The connect allowlist and the forced-command key open that one account, without
sudo. In its window the person can do what the project can: its Claude, its write access to the
wall-songs repository, its computers behind the fleet gateway, the certificate and the service
token of its page, its peer links. The person has no account and no key; the Access allow-list,
read from the controller's private ``webterm-people.json``, is the whole authorization.
"""
import cli_webterm_lane as lane
import cli_webterm_profiles as profiles

ALEX_GATEWAY_USER = profiles.ALEX_GATEWAY_USER

# The next free pair after dominika (7689/8087); #663: UNIX sockets, not these TCP ports.
WEBTERM_ALEX_TTYD_PORT = 7690
WEBTERM_ALEX_GATEWAY_PORT = 8088

_ALEX_GO_LIVE = (
    "  webterm(alex): needs setup to go live (#1583):\n"
    "    1. The lane key %s and its public half in\n"
    "       cli_webterm_only.WEBTERM_CONTROLLER_LANE_PUBKEYS.\n"
    "    2. Its line on wall-songs@dev1: airuleset.py account-bootstrap\n"
    "       --apply wall-songs.\n"
    "    3. The address in ~/.config/airuleset/webterm-people.json, then\n"
    "       `airuleset.py webterm-access --apply`; the next install adds the CNAME.\n"
    % profiles.WEBTERM_ALEX_IDENTITY)


def _spec():
    """Read FRESH each call, so a test that patches a port sees it."""
    return lane.controller_lane_spec(
        "alex", profile=profiles.ALEX, gateway_user=ALEX_GATEWAY_USER,
        ttyd_port=WEBTERM_ALEX_TTYD_PORT, gateway_port=WEBTERM_ALEX_GATEWAY_PORT,
        scoped_inventory="Scoped inventory (#1583, owner 26.12.2026):\n"
                         "# ONE tab, wall-songs@dev1, via the dedicated\n"
                         "# webterm_alex lane key.",
        go_live=_ALEX_GO_LIVE)


def render_alex_ttyd_unit():
    return lane.render_ttyd_unit(_spec())


def render_alex_gateway_unit():
    return lane.render_gateway_unit(_spec())


def _write_alex_artifacts():
    return lane.write_artifacts(_spec())


def prerequisites_ready():
    """(ok, reason): True only on the controller as `airuleset` with ttyd installed."""
    return lane.prerequisites_ready(_spec())


def setup_webterm_alex_tunnel(run=None):
    """No-op: the controller's shared tunnel is provisioned centrally."""
    return True


def setup_webterm_alex_service(run=None):
    """Controller-only; on any other box a safe no-op. True on success."""
    return lane.setup_service(
        _spec(), run=run,
        prereq_fn=prerequisites_ready,
        write_artifacts_fn=_write_alex_artifacts,
        tunnel_fn=setup_webterm_alex_tunnel)
