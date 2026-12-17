"""songplayer#403 (owner 17.12.2026, answered "1" in the airuleset session):
fohmixer and songplayer are linked on dev1. songplayer needs SNV's scene levels
(fohmixer scenes.json, rule per Companion scene) and their mapping to its playlists
from fohmixer itself, instead of reading the FOH PC or Companion directly."""
import json
import unittest
from pathlib import Path

import cli_peer_channel as cpc

ROOT = Path(__file__).resolve().parent.parent


def _json(name):
    return json.loads((ROOT / name).read_text(encoding="utf-8"))


class TestFohmixerSongplayerLink(unittest.TestCase):
    def test_link_and_topic(self):
        dev1 = _json("peer-links.json")["hosts"]["dev1"]
        self.assertIn(["fohmixer", "songplayer"], [sorted(p) for p in dev1["links"]])
        self.assertIn("songplayer#403", dev1["topics"]["fohmixer|songplayer"])

    def test_config_stays_valid(self):
        self.assertEqual(cpc.validate_links(_json("peer-links.json"),
                                            _json("projects-registry.json")), [])


if __name__ == "__main__":
    unittest.main()
