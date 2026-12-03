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


if __name__ == "__main__":
    unittest.main()
