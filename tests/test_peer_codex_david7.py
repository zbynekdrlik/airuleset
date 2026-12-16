"""odoo-erp#11478 (owner 16.12.2026, answered "1" in the airuleset session):
david7 joins ``hosts.subdev.streams`` and is linked to codex-bridge, like
david3 (#1334). david7 imports Fakturix e-invoices into Odoo (odoo-erp#7114)
while codex-bridge mirrors Codex supplier invoices into the same Odoo, so the
two sessions agree the dedupe directly."""
import json
import unittest
from pathlib import Path

import cli_fleet
import cli_peer_channel as cpc

ROOT = Path(__file__).resolve().parent.parent


def _json(name):
    return json.loads((ROOT / name).read_text(encoding="utf-8"))


class TestCodexDavid7Link(unittest.TestCase):
    def setUp(self):
        self.subdev = _json("peer-links.json")["hosts"]["subdev"]

    def test_david7_is_a_reduced_stream_on_subdev(self):
        self.assertEqual(self.subdev["streams"]["david7"],
                         {"account": "david7", "path": "~/devel/odoo/odoo-erp"})
        self.assertIn("david7", cli_fleet.AUTHORITY_BY_USER)

    def test_link_and_topic(self):
        pairs = sorted(sorted(p) for p in self.subdev["links"] if "david7" in p)
        self.assertEqual(pairs, [["codex-bridge", "david7"]])
        self.assertIn("odoo-erp#11478", self.subdev["topics"]["codex-bridge|david7"])

    def test_config_is_valid_and_the_root_leg_includes_david7(self):
        self.assertEqual(cpc.validate_links(_json("peer-links.json"),
                                            _json("projects-registry.json")), [])
        self.assertIn("david7", cpc.accounts_for_host("subdev"))


if __name__ == "__main__":
    unittest.main()
