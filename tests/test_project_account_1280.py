"""#1280: dsync is its own project account, and only dstack and airuleset reach it
(owner 1.11.: it is a critical part of dstack, so nothing changes it unchecked)."""
import json
import unittest
from pathlib import Path

import cli_account_bootstrap as bootstrap
import cli_drop_lanes as drop

ROOT = Path(__file__).resolve().parent.parent


class TestDsyncAccount(unittest.TestCase):
    def test_the_account_is_valid_and_owns_the_repo_alone(self):
        spec = bootstrap.account_spec("dsync")
        self.assertEqual(bootstrap.validate_account("dsync", spec), [])
        self.assertEqual(spec["repo"], "zbynekdrlik/dsync")
        self.assertIs(spec["sudo"], False)
        self.assertNotIn("extra_repos", bootstrap.account_spec("dstack"))

    def test_the_drop_port_is_its_own(self):
        self.assertEqual(drop._GENERATED_DROP_PORTS[("dev1", "dsync")], 8901)

    def test_only_dstack_airuleset_and_dasio_reach_it(self):
        # dasio added by the owner 11.12.2026 (alex-nb PTP investigation)
        hosts = json.loads((ROOT / "peer-links.json").read_text(encoding="utf-8"))["hosts"]
        pairs = [sorted(p) for p in hosts["dev1"]["links"] if "dsync" in p]
        self.assertEqual(sorted(pairs),
                         [["airuleset", "dsync"], ["dasio", "dsync"], ["dstack", "dsync"]])
        self.assertIn("through dstack", hosts["dev1"]["topics"]["dstack|dsync"])

    def test_intercom_reaches_camera_box_dstack_and_airuleset(self):
        hosts = json.loads((ROOT / "peer-links.json").read_text(encoding="utf-8"))["hosts"]
        pairs = sorted(sorted(p) for p in hosts["dev1"]["links"] if "intercom" in p)
        self.assertEqual(pairs, [["airuleset", "intercom"], ["camera-box", "intercom"],
                                 ["dcontroller", "intercom"], ["dstack", "intercom"],
                                 ["intercom", "vstack"], ["intercom", "vswitcher"], ["intercom", "wstack"]])   # owner 25.12.2026, #1557, #1568; 22.12., #1508
        self.assertEqual(drop._GENERATED_DROP_PORTS[("dev1", "intercom")], 8902)
        self.assertEqual(bootstrap.validate_account("intercom", bootstrap.account_spec("intercom")), [])

    def test_obs_reaches_only_camera_box_dstack_and_airuleset(self):
        hosts = json.loads((ROOT / "peer-links.json").read_text(encoding="utf-8"))["hosts"]
        pairs = sorted(sorted(p) for p in hosts["dev1"]["links"] if "obs" in p)
        self.assertEqual(pairs, [["airuleset", "obs"], ["camera-box", "obs"], ["dcontroller", "obs"],
                                 ["dstack", "obs"], ["obs", "streamer"], ["obs", "vstack"],   # dcontroller: owner 14.12.2026, #1485; streamer 28.12., #1622
                                 ["obs", "vswitcher"]])   # owner 22.12.2026, #1508
        self.assertEqual(drop._GENERATED_DROP_PORTS[("dev1", "obs")], 8903)
        self.assertEqual(bootstrap.validate_account("obs", bootstrap.account_spec("obs")), [])

    def test_shading_reaches_only_its_named_peers(self):
        # companion-updater added 18.11.2026 by owner decision (#1363)
        hosts = json.loads((ROOT / "peer-links.json").read_text(encoding="utf-8"))["hosts"]
        pairs = sorted(sorted(p) for p in hosts["dev1"]["links"] if "shading" in p)
        self.assertEqual(pairs, [["airuleset", "shading"], ["autofocus", "shading"], ["blinderkitten", "shading"], ["camera-box", "shading"],
                                 ["companion-updater", "shading"], ["dcontroller", "shading"],
                                 ["nstack", "shading"], ["shading", "vstack"], ["shading", "vswitcher"], ["shading", "wstack"]])   # #1485, #1495, #1557, #1508, #1568
        self.assertEqual(drop._GENERATED_DROP_PORTS[("dev1", "shading")], 8904)
        self.assertEqual(bootstrap.validate_account("shading", bootstrap.account_spec("shading")), [])

    def test_vstack_reaches_camera_box_obs_and_airuleset(self):
        hosts = json.loads((ROOT / "peer-links.json").read_text(encoding="utf-8"))["hosts"]
        pairs = sorted(sorted(p) for p in hosts["dev1"]["links"] if "vstack" in p)
        self.assertEqual(pairs, [["airuleset", "vstack"], ["autofocus", "vstack"], ["camera-box", "vstack"],
                                 ["dcontroller", "vstack"], ["dstack", "vstack"], ["intercom", "vstack"],   # and two more: #1557
                                 ["nstack", "vstack"], ["obs", "vstack"], ["shading", "vstack"], ["songplayer", "vstack"],   # nstack #1542, owner 15.12.2026, autofocus 18.12. (#1495)
                                 ["streamer", "vstack"], ["vstack", "vswitcher"], ["vstack", "wall-bridge"], ["vstack", "wall-songs"]])   # owner 22.12.2026, #1508, #1514
        self.assertEqual(drop._GENERATED_DROP_PORTS[("dev1", "vstack")], 8905)
        self.assertEqual(bootstrap.validate_account("vstack", bootstrap.account_spec("vstack")), [])

    def test_the_gh_shim_gives_each_account_its_own_temp_dir(self):
        # /tmp/gh-cli-cache belonged to the first account that used `gh run view --log-failed`.
        import cli_project_gh_shim as shim
        src = next(v for k, v in vars(shim).items() if isinstance(v, str) and "gh-upstream" in v)
        self.assertIn('_t="$HOME/.cache/gh-tmp"', src)
        self.assertLess(src.index('export TMPDIR="$_t"'), src.index('exec "$_real" "$@"'))

    def test_the_old_name_left_the_registry(self):
        rows = json.loads((ROOT / "projects-registry.json").read_text(encoding="utf-8"))
        rows = rows if isinstance(rows, list) else rows["projects"]
        names = {r["name"]: r for r in rows}
        self.assertNotIn("dantesync", names)
        self.assertEqual(names["dsync"]["account"], "dsync")


if __name__ == "__main__":
    unittest.main()
