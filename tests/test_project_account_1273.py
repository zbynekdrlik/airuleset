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

    def test_peers_are_dstack_and_dasio_with_topics(self):
        # owner 8.11.2026 added dasio ("sprav peer medzi dasio a dcontroller");
        # owner 18.11.2026 added camera-box (airuleset issue 1364);
        # owner 25.11.2026 added iemmixer (RX latency shown per subscription);
        # owner 28.11.2026 ruled the rig-wide names are agreed with fohmixer
        # (dcontroller#164, fohmixer#287); 30.11.2026 presenter's Dante listen
        # device names (dcontroller#169, presenter#1017); 6.12.2026 songplayer's
        # Dante rename to songplayer-snv (songplayer#356); 7.12.2026 vstack services
        # driven from dcontroller (vstack#51 vdisplay); 7.12.2026 the intercom
        # on dcontroller's map (intercom#69, airuleset 1449); 9.12.2026 mikrotik-nlm,
        # the network side of the SNV Dante devices (dcontroller#224, airuleset 1468);
        # 14.12.2026 tally, the lamps on dcontroller's map (dcontroller#202, airuleset 1482);
        # 22.12.2026 wall-songs, the playback the map drives (airuleset 1390)
        doc = cpc.load_links()
        self.assertEqual(cpc.validate_links(doc, cpc.load_registry()), [])
        pairs = [p for p in doc["hosts"]["dev1"]["links"] if "dcontroller" in p]
        self.assertEqual(pairs, [["dcontroller", "dstack"], ["airuleset", "dcontroller"],
                                 ["dasio", "dcontroller"], ["camera-box", "dcontroller"],
                                 ["dcontroller", "wall-songs"],
                                 ["dcontroller", "iemmixer"], ["dcontroller", "fohmixer"],
                                 ["dcontroller", "presenter"], ["dcontroller", "songplayer"],
                                 ["dcontroller", "vstack"], ["dcontroller", "intercom"],
                                 ["dcontroller", "mikrotik-nlm"], ["dcontroller", "tally"],
                                 ["dcontroller", "obs"], ["dcontroller", "restreamer"],
                                 ["dcontroller", "shading"],   # #1485: the rig moves to dcontroller
                                 ["dcontroller", "vswitcher"],   # owner 22.12.2026, #1508
                                 ["dcontroller", "smixer"],   # owner 24.12.2026, #1548
                                 ["dcontroller", "wstack"],   # owner 25.12.2026, #1568
                                 ["dcontroller", "streamer"]])   # owner 28.12.2026, #1622
        topics = doc["hosts"]["dev1"]["topics"]
        self.assertIn("dstack", topics["dcontroller|dstack"])
        self.assertIn("dasio asks", topics["dasio|dcontroller"])


if __name__ == "__main__":
    unittest.main()
