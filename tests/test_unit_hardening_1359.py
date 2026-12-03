"""#1359: the internet-facing units that never need sudo carry NoNewPrivileges.

cloudflared (the tunnel and its #1189 overlap replica) and the webterm gateway
run as the controller's `airuleset` account, which has NOPASSWD sudo; a
remote-code bug in either must not be able to escalate.
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import cli_tunnel_apply  # noqa: E402
import cli_webterm  # noqa: E402
import cli_webterm_tunnel  # noqa: E402


def _service_section(unit):
    body = unit.split("[Service]", 1)[1]
    return body.split("\n[", 1)[0]


class NoNewPrivileges(unittest.TestCase):
    def test_tunnel_unit(self):
        unit = cli_webterm_tunnel.render_cloudflared_tunnel_unit(
            "t", "/x/c.yml", "/usr/bin/cloudflared")
        self.assertIn("NoNewPrivileges=yes", _service_section(unit))

    def test_overlap_unit(self):
        unit = cli_tunnel_apply.render_overlap_unit("t", "/x/c.yml", "/usr/bin/cloudflared")
        self.assertIn("NoNewPrivileges=yes", _service_section(unit))

    def test_gateway_template(self):
        tmpl = cli_webterm.WEBTERM_GATEWAY_SERVICE_TEMPLATE.read_text(encoding="utf-8")
        self.assertIn("NoNewPrivileges=yes", _service_section(tmpl))


class LaneTtyd(unittest.TestCase):
    """A ttyd lane whose tabs are all ssh never needs sudo; a lane with the local
    `ar` tab may start the airuleset tmux server, whose sessions need it."""

    def _unit(self, mod_name):
        import importlib
        import cli_webterm_lane as lane
        return lane.render_ttyd_unit(importlib.import_module(mod_name)._spec())

    def test_remote_only_lanes_carry_it(self):
        for mod in ("cli_webterm_david", "cli_webterm_dominika", "cli_webterm_timo"):
            with self.subTest(mod=mod):
                self.assertIn("NoNewPrivileges=yes", _service_section(self._unit(mod)))

    def test_lanes_with_the_local_tab_do_not(self):
        for mod in ("cli_webterm_marek", "cli_webterm_zbynek"):
            with self.subTest(mod=mod):
                self.assertNotIn("NoNewPrivileges", self._unit(mod))


class DecisionFollowsTheInventory(unittest.TestCase):
    def test_a_local_tab_added_to_a_remote_lane_drops_the_hardening(self):
        import cli_webterm_david as d
        import cli_webterm_lane as lane
        from unittest import mock
        real = cli_webterm.webterm_inventory

        def with_local(profile=None, **k):
            return real(profile=profile, **k) + [{"id": "ar", "local": True}]
        with mock.patch.object(cli_webterm, "webterm_inventory", with_local):
            unit = lane.render_ttyd_unit(d._spec())
        self.assertNotIn("NoNewPrivileges", unit)


if __name__ == "__main__":
    unittest.main()
