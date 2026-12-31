"""#1273: dcontroller is a declared project account on dev1 (owner 31.10.: a web
Dante controller in its own project), peer of dstack, which owns the
protocol."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import cli_account_bootstrap as bootstrap  # noqa: E402
import cli_drop_lanes as drop  # noqa: E402
import cli_peer_channel as cpc  # noqa: E402


class TestDcontroller(unittest.TestCase):

    def test_declaration(self):
        spec = bootstrap.account_spec("dcontroller")
        self.assertEqual(bootstrap.validate_account("dcontroller", spec), [])
        self.assertEqual(spec["host"], "dev1")
        self.assertIs(spec["sudo"], False)
        self.assertEqual(spec["repo"], "zbynekdrlik/dcontroller")
        self.assertIs(spec["github_app"], True)
        self.assertEqual(set(spec["webterm_sessions"]), {"zbynek", "marek"})
        self.assertEqual(spec["handover"], "docs/HANDOVER.md")
        self.assertIn("rust-target:wasm32-unknown-unknown", spec["tools"])
        self.assertIn("playwright:1.64.1/chromium", spec["tools"])
        self.assertEqual(spec["secrets"], ["cloudflared-dcontroller-token",
                                           "cloudflared-dcontroller-pp-token",  # #1366
                                           "cloudflare-dcontroller-acme",  # #1476
                                           "rig-obs-websocket.env", "rig-lease-token",
                                           "rig-cam-login",  # #1485: the rig moves from camera-box
                                           "pp-mikrotik-ro"])  # #1485: PP read-only counters (a copy)

    def test_rig_test_drives_obs_with_the_distro_websocket_module(self):
        # dcontroller#259: the on-demand rig test runs camera-box's obs_phase2.py
        # as dcontroller, which imports `websocket` (websocket-client).
        spec = bootstrap.account_spec("dcontroller")
        self.assertEqual(spec["system_packages"], ["python3-websocket"])
        self.assertIn("for pkg in python3-websocket; do",
                      bootstrap.render_root_bootstrap("dcontroller"))

    def test_drop_lane_port_is_unique_and_not_reserved(self):
        port = drop._GENERATED_DROP_PORTS[("dev1", "dcontroller")]
        self.assertNotIn(port, drop._RESERVED_PORTS)
        ports = list(drop._GENERATED_DROP_PORTS.values())
        self.assertEqual(ports.count(port), 1)

    def test_the_links_are_valid_and_reach_the_dante_side(self):
        """Which projects are linked is airuleset's own decision (owner 31.12.2026, #1640), so the list stands only in peer-links.json."""
        doc = cpc.load_links()
        self.assertEqual(cpc.validate_links(doc, cpc.load_registry()), [])
        for other in ("dstack", "dasio", "mediabox"):
            self.assertIn(sorted(["dcontroller", other]), [sorted(p) for p in doc["hosts"]["dev1"]["links"]])
        topics = doc["hosts"]["dev1"]["topics"]
        self.assertIn("dstack", topics["dcontroller|dstack"])
        self.assertIn("dasio asks", topics["dasio|dcontroller"])


if __name__ == "__main__":
    unittest.main()
