"""airuleset webterm: the DOMINIKA lane on the controller (#1553, owner 24.12.2026).

The shape of ``cli_webterm_patrik.py``: a controller-born lane for one person behind the shared
tunnel. ONE tab, the presenter window of the owner's tmux session on newlevel@dev2
(``profiles.dominika_inventory``, ``cli_webterm.LINK_WINDOW_SH``).

SECURITY NOTE. The connect allowlist and the forced-command key open that one tmux session.
Inside it a new tmux window is a shell of the shared account ``newlevel``, which holds other
projects and sudo: the owner was told so and chose the tab. It ends when presenter has an
account of its own (#1408). The person has no account and no key; the Access allow-list, read
from the controller's private ``webterm-people.json``, is the whole authorization.
"""
import cli_webterm_lane as lane
import cli_webterm_profiles as profiles

DOMINIKA_GATEWAY_USER = profiles.DOMINIKA_GATEWAY_USER

# The next free pair after patrik (7688/8086); #663: UNIX sockets, not these TCP ports.
WEBTERM_DOMINIKA_TTYD_PORT = 7689
WEBTERM_DOMINIKA_GATEWAY_PORT = 8087

_DOMINIKA_GO_LIVE = (
    "  webterm(dominika): needs setup to go live (#1553):\n"
    "    1. The lane key %s and its public half in\n"
    "       cli_webterm_only.WEBTERM_CONTROLLER_LANE_PUBKEYS.\n"
    "    2. Its line on newlevel@dev2: cli_webterm_only.lane_key_line +\n"
    "       append_controller_lane_pubkey_command.\n"
    "    3. The address in ~/.config/airuleset/webterm-people.json, then\n"
    "       `airuleset.py webterm-access --apply`; the next install adds the CNAME.\n"
    % profiles.WEBTERM_DOMINIKA_IDENTITY)


def _spec():
    """Read FRESH each call, so a test that patches a port sees it."""
    return lane.controller_lane_spec(
        "dominika", profile=profiles.DOMINIKA, gateway_user=DOMINIKA_GATEWAY_USER,
        ttyd_port=WEBTERM_DOMINIKA_TTYD_PORT, gateway_port=WEBTERM_DOMINIKA_GATEWAY_PORT,
        scoped_inventory="Scoped inventory (#1553, owner 24.12.2026):\n"
                         "# ONE tab, the presenter window on newlevel@dev2, via\n"
                         "# the dedicated webterm_dominika lane key.",
        go_live=_DOMINIKA_GO_LIVE)


def render_dominika_ttyd_unit():
    return lane.render_ttyd_unit(_spec())


def render_dominika_gateway_unit():
    return lane.render_gateway_unit(_spec())


def _write_dominika_artifacts():
    return lane.write_artifacts(_spec())


def prerequisites_ready():
    """(ok, reason): True only on the controller as `airuleset` with ttyd installed."""
    return lane.prerequisites_ready(_spec())


def setup_webterm_dominika_tunnel(run=None):
    """No-op: the controller's shared tunnel is provisioned centrally."""
    return True


def setup_webterm_dominika_service(run=None):
    """Controller-only; on any other box a safe no-op. True on success."""
    return lane.setup_service(
        _spec(), run=run,
        prereq_fn=prerequisites_ready,
        write_artifacts_fn=_write_dominika_artifacts,
        tunnel_fn=setup_webterm_dominika_tunnel)
