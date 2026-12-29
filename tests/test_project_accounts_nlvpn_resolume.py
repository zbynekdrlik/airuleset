"""#1187 (was #1211 and #1212): nlvpn and resolume leave the shared `newlevel` account,
live since 23.12.2026. Nothing ran in either checkout, so no pending step. resolume came
from dev2, which is not the owner's machine: no account is added there.

#1542 (owner 23.12.2026): nstack, the own library for network video, private, a new
project on the model of dstack; vstack writes its first part and hands it over.

#1548 (owner 24.12.2026): smixer (stream mixer), our own mixer in place of Ableton Live
on the computer mbc; he named its links and its one machine.

#1568 (owner 25.12.2026): wstack and astack, the shared parts that each application had for
itself: wstack what is around a page, server and browser half together, astack what happens to sound.

#1600 (owner 27.12.2026): content-creator makes short clips from the Sunday recordings.

#1622 (owner 28.12.2026): streamer replaces OBS on the stream computers, as vswitcher does on the strih."""
import json
import unittest
from pathlib import Path

import cli_account_bootstrap as bootstrap
import cli_account_policy as policy
import cli_drop_lanes as drop
import cli_fleet
import cli_peer_channel as cpc
import cli_webterm as w
import cli_webterm_profiles as profiles

ROOT = Path(__file__).resolve().parent.parent
ACCOUNTS = {
    "nlvpn": ("dev1", "100.104.8.125", "devel/nlvpn", 8883),
    "resolume": ("dev1", "100.104.8.125", "devel/resolume", 8884),
    "nstack": ("dev1", "100.104.8.125", "devel/nstack", 8885),
    "smixer": ("dev1", "100.104.8.125", "devel/smixer", 8886),
    "astack": ("dev1", "100.104.8.125", "devel/astack", 8888),
    "wstack": ("dev1", "100.104.8.125", "devel/wstack", 8889),
    "content-creator": ("dev1", "100.104.8.125", "devel/content-creator", 8930),
    "streamer": ("dev1", "100.104.8.125", "devel/streamer", 8932),
}


def _json(name):
    return json.loads((ROOT / name).read_text(encoding="utf-8"))


class TestTheAccounts(unittest.TestCase):
    def test_declared_without_sudo_secrets_or_grants(self):
        for acct, (box, _ip, folder, _port) in ACCOUNTS.items():
            with self.subTest(acct):
                spec = bootstrap.account_spec(acct)
                self.assertEqual(bootstrap.validate_account(acct, spec), [])
                self.assertEqual((spec["host"], spec["repo"], spec["project_dir"], spec["tmux_session"]),
                                 (box, "zbynekdrlik/" + acct, folder, acct))
                self.assertIs(spec["sudo"], False)
                self.assertIs(spec["github_app"], True)
                # nlvpn keeps its keys in `state/` of the checkout; resolume reaches its
                # machines through the gateway alone
                self.assertEqual((spec["repo_secrets"], spec["secrets"]),
                                 ([], {"smixer": ["fohmixer-happening-token", "rig-lease-token"], "streamer": ["rig-lease-token"], "content-creator": ["presenter-transcripts-key"]}.get(acct, [])))   # #1595, #1615
                # smixer has a web page and wstack makes parts of pages, so they need the browsers of their tests
                self.assertEqual(spec["tools"], ["playwright:1.66.1/chromium", "playwright:1.66.1/webkit"] if acct in ("smixer", "wstack", "streamer") else [])
                self.assertNotIn("meta skuid", bootstrap.render_root_bootstrap(acct))   # #1232

    def test_a_live_target_with_full_authority(self):
        for acct, (box, ip, _folder, _port) in ACCOUNTS.items():
            with self.subTest(acct):
                (entry,) = [h for h in cli_fleet.REMOTE_HOSTS if h.get("user") == acct]
                self.assertEqual((entry["name"], entry["host"]), ("%s@%s" % (acct, box), ip))
                self.assertFalse(bootstrap.is_pending(acct))
                self.assertIn(acct, cli_fleet.FULL_AUTHORITY_USERS)

    def test_the_drop_port_is_its_own(self):
        for acct, (box, _ip, _folder, port) in ACCOUNTS.items():
            self.assertEqual(drop._GENERATED_DROP_PORTS[(box, acct)], port)
            self.assertEqual(list(drop._GENERATED_DROP_PORTS.values()).count(port), 1)
            self.assertNotIn(port, drop._RESERVED_PORTS)

    def test_the_registry_row_names_the_account(self):
        for acct, (box, _ip, folder, _port) in ACCOUNTS.items():
            (row,) = [r for r in _json("projects-registry.json") if r["name"] == acct]
            self.assertEqual((row["host"], row["path"], row["account"], row["default_branch"], row["work_branch"]),
                             (box, "/home/%s/%s" % (acct, folder), acct, "main", "dev"))

    def test_the_owner_has_a_tab_in_the_project_folder(self):
        inventory = {e["id"]: e for e in profiles.zbynek_inventory()}
        for acct, (_box, ip, folder, _port) in ACCOUNTS.items():
            self.assertIn(acct, w.WEBTERM_DASHBOARD_TABS["zbynek"])
            self.assertEqual((inventory[acct]["user"], inventory[acct]["host"], inventory[acct]["start_dir_chain"]),
                             (acct, ip, [folder]))
            self.assertEqual(bootstrap.account_spec(acct)["webterm_sessions"]["zbynek"],
                             {"preferred": acct, "start_dir_chain": [folder]})

    def test_nstack_talks_with_those_that_use_it(self):
        """songplayer: nstack builds and tests on the PC it runs on (owner 24.12.2026, #1549); the five others 25.12. (#1557)."""
        dev1 = _json("peer-links.json")["hosts"]["dev1"]
        self.assertEqual({o for p in dev1["links"] if "nstack" in p for o in p} - {"nstack"}, {
            "airuleset", "vstack", "songplayer", "wall-songs", "shading", "vswitcher", "mediabox", "presenter", "streamer"})
        self.assertIn("resolume-snv", dev1["topics"]["nstack|songplayer"])
        self.assertIn("vdisplay", dev1["topics"]["nstack|vstack"])

    def test_smixer_talks_with_those_the_owner_named(self):
        dev1 = _json("peer-links.json")["hosts"]["dev1"]
        others = {o for p in dev1["links"] if "smixer" in p for o in p} - {"smixer"}
        self.assertEqual(others, {"airuleset", "dstack", "dasio", "dcontroller", "mediabox", "fohmixer", "astack", "wstack", "streamer"})
        for other in others:
            self.assertIn("|".join(sorted(("smixer", other))), dev1["topics"])

    def test_the_two_stacks_talk_with_every_project_that_has_their_parts(self):
        """The owner, 25.12.2026, #1568: all at once; 26.12.: every project of ours with a page. dsync is reached through dstack (#1280)."""
        dev1 = _json("peer-links.json")["hosts"]["dev1"]
        for stack, others in (("astack", {"smixer", "iemmixer", "fohmixer", "dfb", "wstack", "streamer"}),
                              ("wstack", {"wall-songs", "smixer", "fohmixer", "iemmixer", "songplayer", "intercom",
                                          "vswitcher", "shading", "restreamer", "dcontroller", "astack",
                                          "presenter", "wall-bridge", "dstack", "streamer"})):
            self.assertEqual({o for p in dev1["links"] if stack in p for o in p} - {stack}, {"airuleset", *others})

    def test_the_gateway_may_write_the_config_of_smixer(self):
        self.assertEqual(policy.REMOTEOS_GATEWAY_TARGETS["smixer"], "~/.claude/mcp-configs/smixer.mcp.json")

    def test_content_creator_reads_the_recordings_through_the_gateway(self):
        """The owner, 27.12.2026, #1600: it takes Sunday's recording from strih-snv."""
        self.assertEqual(policy.REMOTEOS_GATEWAY_TARGETS["content-creator"], "~/.claude/mcp-configs/content-creator.mcp.json")

    def test_streamer_talks_with_those_of_vswitcher_and_reaches_its_machines(self):
        """The owner, 28.12.2026, #1622: "podobne ako vswitcher"; 29.12.: restreamer, smixer, astack."""
        dev1 = _json("peer-links.json")["hosts"]["dev1"]
        others = {o for p in dev1["links"] if "streamer" in p for o in p} - {"streamer"}
        self.assertEqual(others, {"airuleset", "vswitcher", "vstack", "nstack", "dstack", "dasio", "obs", "mediabox",
                                  "dcontroller", "presenter", "companion-updater", "wstack", "restreamer", "smixer", "astack"})
        for other in others:
            self.assertIn("|".join(sorted(("streamer", other))), {"|".join(sorted(k.split("|"))) for k in dev1["topics"]})
        self.assertEqual(policy.REMOTEOS_GATEWAY_TARGETS["streamer"], "~/.claude/mcp-configs/streamer.mcp.json")
        self.assertEqual(bootstrap.SERVICE_ACCOUNTS["streamer"]["release_reads"], ["zbynekdrlik/nstack"])

    def test_each_can_ask_airuleset(self):
        links = _json("peer-links.json")
        for acct in ACCOUNTS:
            self.assertIn(["airuleset", acct], [sorted(p) for p in links["hosts"]["dev1"]["links"]])
        self.assertEqual(cpc.validate_links(links, _json("projects-registry.json")), [])

    def test_dev2_gets_no_account(self):
        """Owner, 23.12.2026: dev2 is not our machine, its projects move to dev1."""
        self.assertEqual([a for a, s in bootstrap.SERVICE_ACCOUNTS.items() if s["host"] == "dev2"], [])

    def test_the_table_stays_clean(self):
        self.assertEqual(bootstrap.validate_all(), {})


if __name__ == "__main__":
    unittest.main()
