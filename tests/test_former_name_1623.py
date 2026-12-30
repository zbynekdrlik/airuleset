"""#1623: a renamed project still answers to its old name: a session that was told the old one at its
start, a program that sends by itself, and the workflow that reads the old secret's name."""
import json
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]

import cli_account_bootstrap as bootstrap  # noqa: E402
import cli_account_policy as policy  # noqa: E402
import cli_peer_channel as cpc  # noqa: E402
import cli_project_gh_token as tok  # noqa: E402
import cli_project_start_token as start  # noqa: E402
import peer_channel as pc  # noqa: E402
import peer_home as ph  # noqa: E402
from test_peer_channel_1266 import HOST  # noqa: E402
from test_peer_program_send_1498 import _Cli  # noqa: E402


class TheOldPeerName(_Cli):
    def setUp(self):
        super().setUp()
        links = Path(self.cfg) / pc.LINKS_FILE
        doc = json.loads(links.read_text())
        doc["hosts"][HOST]["former"] = {"oldbeta": "beta", "aleph": "alpha", "stray": "delta"}
        links.write_text(json.dumps(doc))

    def test_a_message_reaches_the_project_and_its_new_name_is_said(self):
        a, b = self.peer("alpha"), self.peer("beta")
        b.start_listener()
        ok, said = a.send("oldbeta", "the ask")
        self.assertTrue(ok, said)
        self.assertEqual(b.delivered, [("the ask", {"from": "alpha"})])
        self.assertIn("oldbeta is called beta now", said)

    def test_a_failure_says_the_new_name_too(self):
        ok, said = self.peer("alpha").send("oldbeta", "the ask")
        self.assertFalse(ok)
        self.assertIn("oldbeta is called beta now", said)

    def test_the_new_name_is_answered_as_before(self):
        a, b = self.peer("alpha"), self.peer("beta")
        b.start_listener()
        self.assertEqual(a.send("beta", "the ask"), (True, "delivered to 1 beta session(s)"))

    def test_a_program_may_use_the_old_name_for_itself_and_for_the_other(self):
        b = self.peer("beta")
        b.start_listener()
        rc, said = self.run_send("--project", "aleph", "--to", "oldbeta")
        self.assertEqual(rc, 0, said)
        self.assertEqual(b.delivered[0][1], {"from": "alpha"})

    def test_it_opens_no_link(self):
        """The old name of a project this one is not linked with, and one that leads nowhere."""
        for project, name in (("gamma", "aleph"), ("alpha", "stray")):
            ok, said = self.peer(project).send(name, "the ask")
            self.assertFalse(ok, said)
            self.assertIn("not linked", said)

    def test_a_malformed_table_renames_nothing(self):
        for table in (None, [], "x", {"oldbeta": 7}, {"oldbeta": ["beta"]}):
            self.assertEqual(pc.today({"hosts": {HOST: {"former": table}}}, HOST, "oldbeta"), "oldbeta")
        self.assertEqual(pc.today({}, HOST, None), None)


class TheOldNameElsewhere(_Cli):
    """Review of 30.12.2026: the bridge home and the controller's `tell` choose the way by the name."""

    def test_the_bridge_asks_the_box_of_the_new_name(self):
        spec = {"hosts": {"a": {}, "b": {}}}
        home = ph.BridgeHome("home", spec, self.home, True, log=lambda *a, **k: None)
        links = {"hosts": {"a": {"links": [["home", "beta"]], "former": {"oldbeta": "beta"}}, "b": {"links": [["home", "x"]]}}}
        with mock.patch.object(ph.pc, "load_json", lambda _p: links):
            self.assertEqual((home._hosts_of("oldbeta"), home._hosts_of("beta")), (["a"], ["a"]))

    def test_a_local_partner_is_reached_by_its_old_name(self):
        path = Path(self.cfg) / pc.LINKS_FILE
        doc = json.loads(path.read_text())
        doc["hosts"][HOST]["former"] = {"oldbeta": "beta"}
        path.write_text(json.dumps(doc))
        b = self.peer("beta")
        b.start_listener()
        home = ph.BridgeHome("alpha", {"hosts": {}}, self.home, True, log=lambda *a, **k: None, local=self.peer("alpha"))
        ok, said = home.send("oldbeta", "the ask")
        self.assertTrue(ok, said)
        self.assertEqual(len(b.delivered), 1)

    def test_tell_finds_the_relay(self):
        links = {"hosts": {"h": {"links": [["a", "b"]], "former": {"old": "a"}}}}
        self.assertEqual(cpc.relay_for("old", links, TheTable.REG, usable=lambda _a: True), ("b", "b", "/b"))


class TheTable(unittest.TestCase):
    REG = [{"name": n, "host": "h", "account": n, "path": "/" + n} for n in ("a", "b")]

    def errors(self, former):
        doc = {"hosts": {"h": {"links": [["a", "b"]], "topics": {"a|b": "t"}, "former": former}}}
        return cpc.validate_links(doc, self.REG, root_hosts={"h"})

    def test_a_good_row(self):
        self.assertEqual(self.errors({"old": "a"}), [])

    def test_a_name_in_use_or_one_that_leads_nowhere_is_refused(self):
        self.assertIn("in use", " ".join(self.errors({"b": "a"})))
        self.assertIn("'c'", " ".join(self.errors({"old": "c"})))
        for bad in ([], {"old": 3}, {"o/d": "a"}):
            self.assertTrue(self.errors(bad), bad)


class TheOldSecret(unittest.TestCase):
    TARGET = "zbynekdrlik/newrig"

    def mint(self, former, fail=()):
        sent = []

        def run(argv, **kw):
            if argv[:2] == ["gh", "api"]:
                return SimpleNamespace(returncode=0, stderr=b"", stdout=json.dumps({"branch_policies": [{"name": "main", "type": "branch"}]}).encode())
            sent.append(argv[3])
            return SimpleNamespace(returncode=int(argv[3] in fail), stdout=b"", stderr=b"HTTP 403")
        accounts = {"newrig": {"repo": self.TARGET, "former_repos": former}}
        out = StringIO()
        with mock.patch.object(bootstrap, "SERVICE_ACCOUNTS", accounts), redirect_stdout(out), redirect_stderr(out), \
                mock.patch.object(tok, "mint_token", lambda *a, **k: {"token": "t", "expires_at": "2030-01-01T01:00:00Z"}):
            rc, records = start.mint_start_tokens("x", "zbynekdrlik/x", 7, "jwt", 0, targets=[self.TARGET], run=run)
        return sent, rc, records, out.getvalue()

    def test_the_token_is_set_under_the_old_name_too(self):
        sent, rc, records, out = self.mint(["zbynekdrlik/old-rig"])
        self.assertEqual((sent, rc), (["START_NEWRIG_TOKEN", "START_OLD_RIG_TOKEN"], 0))
        self.assertTrue(records[self.TARGET]["ok"])
        self.assertIn("START_OLD_RIG_TOKEN", out)

    def test_without_a_former_name_nothing_changes(self):
        self.assertEqual(self.mint([])[0], ["START_NEWRIG_TOKEN"])

    def test_a_refused_old_name_is_a_failure(self):
        _sent, rc, records, out = self.mint(["zbynekdrlik/old-rig"], fail=("START_OLD_RIG_TOKEN",))
        self.assertEqual((rc, records[self.TARGET]["ok"]), (1, False))
        self.assertIn("FAILED", out)

    def test_a_rename_of_the_hyphen_alone_sets_it_once(self):
        self.assertEqual(self.mint(["zbynekdrlik/new.rig", "zbynekdrlik/new_rig"])[0], ["START_NEWRIG_TOKEN", "START_NEW_RIG_TOKEN"])

    def test_two_targets_never_share_a_secret_through_a_former_name(self):
        accounts = {"newrig": {"repo": self.TARGET, "former_repos": ["zbynekdrlik/old-rig"]}}
        spec = {"repo": "zbynekdrlik/x", "github_app": True, "starts_runs_in": [self.TARGET, "zbynekdrlik/old_rig"]}
        with mock.patch.object(bootstrap, "SERVICE_ACCOUNTS", accounts):
            self.assertIn("START_OLD_RIG_TOKEN", " ".join(policy.validate_starts_runs(spec)))


if __name__ == "__main__":
    unittest.main()
