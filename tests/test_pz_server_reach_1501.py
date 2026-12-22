"""#1501 (owner 21.12.2026: pz-server stays on subdev, "no nesmie mi vypisovat
take hluposti ze nevie vytvorit issue, nevie pouzivat peer, nevie nahrat subor").

An account on another box than its linked project files issues there, reaches it
over the peer channel, and ``accounts verify`` proves both instead of printing
ALL CHECKS OK while neither works."""
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import cli_account_bootstrap as bootstrap  # noqa: E402
import cli_account_verify as verify  # noqa: E402
import cli_peer_channel as cpc  # noqa: E402
import cli_project_gh_shim as shim  # noqa: E402
from test_accounts_verify_1201 import _Base  # noqa: E402

ACCT = "pz-server"
SUBDEV_IP = "100.118.174.27"
OWNER = "zbynekdrlik/"

LINKS = {
    "bridges": {
        "far": {"account": "far", "home": "one", "path": "/home/far/devel/far",
                "hosts": {"two": {"account": "far-peer"}}},
        "sot": {"account": "sot", "home": "zero", "path": "~/devel/sot",
                "hosts": {"two": {"account": "sot-peer"}}},
        "nogit": {"account": "nogit", "home": "one", "path": "~/s",
                  "hosts": {"two": {"account": "nogit-peer"}}}},
    "hosts": {"two": {"links": [["a", "far"], ["a", "sot"], ["a", "nogit"], ["a", "dev"],
                                ["b", "far"]],
                      "streams": {"dev": {"account": "dev", "path": "~/devel/x"}}}}}
REGISTRY = [
    {"name": "a", "host": "two", "account": "a", "path": "/home/a/devel/a"},
    {"name": "b", "host": "two", "account": "b", "path": "/home/b/devel/b"},
    {"name": "far", "host": "one", "account": "far", "path": "/home/far/devel/far"},
    {"name": "nogit", "host": "one", "account": "nogit", "path": "~/s", "overrides": ["no-git"]},
]


class TestPeerReposAcrossHosts(unittest.TestCase):

    def test_a_bridged_project_gives_its_repo(self):
        # not airuleset ("sot": no registry row), not a no-git project, not a stream
        self.assertEqual(cpc.peer_repos("a", LINKS, REGISTRY), [OWNER + "far"])

    def test_only_the_row_on_the_declared_home_counts(self):
        # review: a same-named row on a third box must neither grant nor hide the repo
        other = {"name": "far", "host": "three", "account": "x", "path": "/x", "overrides": ["no-git"]}
        for reg in (REGISTRY + [other], [other] + REGISTRY):
            self.assertEqual(cpc.peer_repos("a", LINKS, reg), [OWNER + "far"])
        stray = [{"name": "sot", "host": "three", "account": "x", "path": "/x"}]
        self.assertEqual(cpc.peer_repos("a", LINKS, REGISTRY + stray), [OWNER + "far"])

    def test_the_bridged_project_gets_the_far_side_repos(self):
        self.assertEqual(cpc.peer_repos("far", LINKS, REGISTRY), [OWNER + "a", OWNER + "b"])

    def test_the_live_declaration(self):
        self.assertEqual(cpc.peer_repos(ACCT), [OWNER + "devbridge", OWNER + "remoteos-mcp"])

    def test_airuleset_keeps_its_own_issues_token(self):
        for account in bootstrap.SERVICE_ACCOUNTS:
            self.assertNotIn(OWNER + "airuleset", cpc.peer_repos(account), account)


class TestSubdevBridges(unittest.TestCase):

    def setUp(self):
        self.doc, self.reg = cpc.load_links(), cpc.load_registry()
        self.sub = self.doc["hosts"]["subdev"]

    def test_pz_server_is_linked_to_airuleset_and_remoteos(self):
        pairs = sorted(sorted(p) for p in self.sub["links"] if ACCT in p)
        self.assertEqual(pairs, [["airuleset", ACCT], ["devbridge", ACCT], [ACCT, "remoteos-mcp"]])
        self.assertEqual(self.sub["topics"]["airuleset|pz-server"],
                         self.doc["hosts"]["dev1"]["topics"]["airuleset|remoteos-mcp"])
        self.assertIn("fleet", self.sub["topics"]["pz-server|remoteos-mcp"])

    def test_the_two_far_ends_on_subdev(self):
        for project, home in (("airuleset", cpc.CONTROLLER_HOME), ("remoteos-mcp", "dev1")):
            spec = self.doc["bridges"][project]
            self.assertEqual(spec["home"], home)
            far = spec["hosts"]["subdev"]
            self.assertEqual(far["account"], project + "-peer")
            self.assertEqual(far["ssh"], "%s-peer@%s" % (project, SUBDEV_IP))
            self.assertEqual(far["path"], cpc.SNAPSHOT_DIR)
            self.assertTrue(cpc.far_key_ok(far["key"]), project)
        self.assertEqual(self.doc["bridges"]["remoteos-mcp"]["hosts"]["subdev"]["identity"],
                         "~/.ssh/remoteos-mcp_peer_ed25519")

    def test_the_controller_uses_one_key_for_both_far_ends(self):
        hosts = self.doc["bridges"]["airuleset"]["hosts"]
        self.assertEqual(sorted(hosts), ["dev1", "subdev"])
        for field in ("key", "identity"):
            self.assertEqual(hosts["dev1"][field], hosts["subdev"][field])

    def test_the_config_is_valid_and_no_other_subdev_account_is_named(self):
        self.assertEqual(cpc.validate_links(self.doc, self.reg), [])
        accounts = cpc.accounts_for_host("subdev", self.doc, self.reg)
        for acct in (ACCT, "airuleset-peer", "remoteos-mcp-peer"):
            self.assertIn(acct, accounts)
        for acct in ("sn-david",):   # sn-patrik is linked to david3 since #1520
            self.assertNotIn(acct, accounts)

    def test_the_far_end_keys_are_forced_to_their_own_project(self):
        script = cpc.render_root_script(cpc.accounts_for_host("subdev", self.doc, self.reg),
                                        self.doc, self.reg, "subdev")
        for project in ("airuleset", "remoteos-mcp"):
            key = self.doc["bridges"][project]["hosts"]["subdev"]["key"]
            self.assertIn('restrict,command="exec python3 -I /etc/airuleset/peer/peer_channel.py '
                          'bridge --project %s" %s' % (project, key), script)


class TestShimSaysWhatTheAccountCanDo(unittest.TestCase):

    def run_shim(self, tokens, *argv, expired=(), links=()):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            real = home / ".local" / "bin" / "gh-upstream"
            real.parent.mkdir(parents=True)
            real.write_bytes(Path("/bin/true").resolve().read_bytes())
            real.chmod(0o755)
            tokdir = home / ".config" / "gh-app-tokens"
            tokdir.mkdir(parents=True)
            for name in tokens:
                (tokdir / name).write_text("t\n")
                (tokdir / (name + ".expires")).write_text(
                    "%d-01-01T00:00:00Z\n" % (2020 if name in expired else 2099))
                (tokdir / (name + ".app")).write_text("app\n")
            for name, target in links:
                (tokdir / name).symlink_to(target)
            path = home / "shim"
            path.write_text(shim._SHIM)
            path.chmod(path.stat().st_mode | stat.S_IXUSR)
            return subprocess.run([str(path), *argv], env={"HOME": tmp, "PATH": "/usr/bin:/bin"},
                                  text=True, capture_output=True, timeout=30)

    def test_a_repo_less_account_reads_where_it_can_file(self):
        r = self.run_shim(["zbynekdrlik__airuleset", "zbynekdrlik__devbridge"],
                          "issue", "list", "-R", "zbynekdrlik/songplayer")
        self.assertIn("zbynekdrlik/airuleset zbynekdrlik/devbridge", r.stderr)
        self.assertIn("-R", r.stderr)
        self.assertIn("peer_send", r.stderr)
        self.assertNotIn(".expires", r.stderr)
        self.assertNotIn("project-gh-token mint", r.stderr)

    def test_an_account_with_no_token_at_all_still_names_the_mint(self):
        r = self.run_shim([], "issue", "list")
        self.assertIn("project-gh-token mint", r.stderr)

    def test_expired_tokens_are_never_offered_and_name_the_mint(self):
        both = ["zbynekdrlik__airuleset", "zbynekdrlik__devbridge"]
        r = self.run_shim(both, "issue", "create", "-R", "zbynekdrlik/devbridge", expired=both)
        self.assertIn("project-gh-token mint", r.stderr)
        self.assertNotIn("name one", r.stderr)
        r = self.run_shim(both, "issue", "list", expired=both[1:])
        self.assertIn("on: zbynekdrlik/airuleset (", r.stderr)

    def test_a_repo_account_that_lost_its_token_still_reads_the_mint(self):
        r = self.run_shim(["zbynekdrlik__airuleset"], "issue", "list",
                          links=[("primary", "zbynekdrlik__gone")])
        self.assertIn("project-gh-token mint", r.stderr)

    def test_a_routed_call_prints_nothing(self):
        r = self.run_shim(["zbynekdrlik__airuleset", "zbynekdrlik__devbridge"],
                          "issue", "create", "-R", "zbynekdrlik/devbridge")
        self.assertEqual((r.returncode, r.stderr), (0, ""))


class TestVerifyProvesTheReach(unittest.TestCase):

    def setUp(self):
        import cli_account_verify_reach
        self.reach = cli_account_verify_reach

    def issues(self, repos, rows):
        with mock.patch.object(self.reach, "linked_repos", return_value=repos):
            return self.reach.check_peer_issues("acct", {"peerissues": {"status": rows}} if rows else {})

    def test_every_linked_repo_must_answer_422(self):
        ok, why = self.issues(["o/a", "o/b"], ["o/a 422", "o/b 422"])
        self.assertTrue(ok, why)
        self.assertIn("2", why)

    def test_a_repo_without_a_token_fails_and_is_named(self):
        ok, why = self.issues(["o/a", "o/b"], ["o/a 422", "o/b "])
        self.assertFalse(ok)
        self.assertIn("o/b", why)
        self.assertNotIn("o/a", why)
        ok, why = self.issues(["o/a"], ["o/a 403"])
        self.assertFalse(ok)
        self.assertIn("403", why)

    def test_a_probe_that_did_not_run_fails(self):
        self.assertFalse(self.issues(["o/a"], [])[0])

    def test_no_link_is_ok(self):
        self.assertTrue(self.issues([], [])[0])

    def call(self, spec=None, **section):
        base = {"which": ["/usr/local/bin/remoteos-call"], "version": ["remoteos-call, version 1"],
                "config": ["yes"], "servers": ["fleet"], "rc": ["0"], "machines": ["3"]}
        base.update(section)
        return self.reach.check_fleet_call(spec or {"host": "dev1"}, {"fleetcall": base}, "/home/acct")

    def test_the_file_copy_command_answers(self):
        ok, why = self.call()
        self.assertTrue(ok, why)
        self.assertIn("3 machines", why)

    def test_a_missing_command_or_a_home_copy_fails(self):
        self.assertFalse(self.call(which=[""])[0])
        ok, why = self.call(which=["/home/acct/.local/bin/remoteos-call"])
        self.assertFalse(ok)
        self.assertIn("home", why)

    def test_a_box_that_gets_no_install_is_not_blamed(self):
        # claudy lives on the controller: no root leg, no fleet machines
        ok, why = self.call({"host": "controller"}, which=[""], config=["no"])
        self.assertTrue(ok, why)

    def test_the_project_that_builds_the_command_may_run_its_own_copy(self):
        spec = {"host": "dev1", "repo": OWNER + "remoteos-mcp"}
        home = ["/home/acct/.local/bin/remoteos-call"]
        self.assertTrue(self.call(spec, which=home)[0])
        self.assertFalse(self.call(spec, which=home, rc=["126"], error=["Unauthorized"])[0])

    def test_a_refused_gateway_fails(self):
        ok, why = self.call(rc=["126"], machines=["0"], error=["remoteos-call: Unauthorized"])
        self.assertFalse(ok)
        self.assertIn("Unauthorized", why)

    def test_no_mcp_config_needs_only_a_command_that_starts(self):
        ok, why = self.call(config=["no"], rc=[], machines=[])
        self.assertTrue(ok, why)
        self.assertFalse(self.call(config=["no"], version=[""])[0], "a broken install")

    def test_a_declared_config_that_is_gone_fails(self):
        spec = {"host": "dev1", "remote_writers": [{"path": "~/.claude/mcp-configs/x.mcp.json"}]}
        ok, why = self.call(spec, config=["no"], rc=[], machines=[])
        self.assertFalse(ok)
        self.assertIn("MCP config", why)

    def test_an_answer_without_a_gateway_call_is_no_proof(self):
        # `--list` with a direct entry prints the names in the file and asks nobody
        self.assertFalse(self.call(servers=["fleet win-a"])[0])
        self.assertTrue(self.call({"host": "dev1", "repo": OWNER + "remoteos-mcp"},
                                  servers=["fleet win-a"])[0])
        self.assertFalse(self.call(machines=["0"])[0], "a gateway that offers no machine")

    def test_a_config_without_the_fleet_says_so(self):
        ok, why = self.call(servers=["companion-pp companion-snv"], machines=["0"])
        self.assertTrue(ok, why)
        self.assertIn("no fleet", why)

    def test_the_probe_did_not_run(self):
        self.assertFalse(self.reach.check_fleet_call({"host": "dev1"}, {}, "/home/acct")[0])

    def test_both_checks_are_part_of_the_gate(self):
        for name in ("peer-issues", "fleet-call"):
            self.assertIn(name, verify.CHECKS)
        probe = verify.render_probe(ACCT, bootstrap.account_spec(ACCT))
        self.assertIn(OWNER + "remoteos-mcp", probe)
        self.assertIn("@@fleetcall", probe)
        self.assertLess(probe.index("@@fleetcall"), probe.index("@@end"))

    def test_the_probe_reads_the_real_answers(self):
        """The rendered bash against a fake gh and a fake remoteos-call."""
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            (home / "bin").mkdir()
            (home / "proj").mkdir()
            (home / "proj" / ".mcp.json").write_text('{"mcpServers": {"fleet": {}, "other": {}}}')
            for name, body in (
                    ("gh", 'case "$*" in *repos/o/good/issues*) echo "gh: Validation Failed (HTTP 422)" >&2 ;; '
                           '*) echo "To get started with GitHub CLI, please run: gh auth login" >&2 ;; esac; exit 1'),
                    ("remoteos-call", 'if [ "$1" = --version ]; then echo "remoteos-call, version 9"; '
                                      'else echo "a warning" >&2; [ -r .mcp.json ] && printf "a\\nb\\n"; fi')):
                p = home / "bin" / name
                p.write_text("#!/bin/bash\n%s\n" % body)
                p.chmod(0o755)
            script = 'cd "$HOME"\n' + self.reach.render_probe(["o/good", "o/bad"], "proj") + "echo @@end\n"
            r = subprocess.run(["bash", "-c", script], text=True, capture_output=True, timeout=30,
                               env={"HOME": tmp, "PATH": "%s/bin:/usr/bin:/bin" % tmp})
            s = verify.parse_probe(r.stdout)
        self.assertEqual(s["peerissues"]["status"], ["o/good 422", "o/bad "])
        self.assertEqual(s["fleetcall"]["machines"], ["2"])
        self.assertEqual(s["fleetcall"]["rc"], ["0"])
        self.assertEqual(s["fleetcall"]["servers"], ["fleet other"])
        self.assertIn("end", s)


class TestTheGateFailsWithTheChecks(_Base):
    """Through ``verify_account``: a check that ``evaluate`` ignores proves nothing."""

    def test_a_refused_issue_write_fails_the_account(self):
        self.w.knobs["ISSUES_HTTP"] = "403"
        self.assertEqual(self.verify(), 1)
        self.assertIn("FAIL", self.line("peer-issues"))

    def test_a_missing_command_fails_the_account(self):
        (self.w.sysbin / "remoteos-call").unlink()
        self.assertEqual(self.verify(), 1)
        self.assertIn("FAIL", self.line("fleet-call"))


if __name__ == "__main__":
    unittest.main()
