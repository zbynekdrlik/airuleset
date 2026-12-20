"""#1493 — a claudy switch must never stop a running session at Claude Code's
"This session belongs to another account" dialog.

Claude Code skips the dialog for a move stored as
`approvedAccountMoves["login:<acct>:<org>>login:<acct>:<org>"] = true` in
`~/.claude.json`. Every install re-adds the moves among the logins the account
already knows (`knownAccounts` + the current `oauthAccount`), never changes a
key that is already there, and writes only when something was missing.
"""
import json
import os
import stat
import sys
import tempfile
from pathlib import Path
from unittest import TestCase, mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import cli_account_moves as am  # noqa: E402

A, OA = "a" * 8 + "-0000-4000-8000-" + "a" * 12, "1" * 8 + "-0000-4000-8000-" + "1" * 12
B, OB = "b" * 8 + "-0000-4000-8000-" + "b" * 12, "2" * 8 + "-0000-4000-8000-" + "2" * 12
OB2 = "3" * 8 + "-0000-4000-8000-" + "3" * 12


def login(acct, org):
    return "login:%s:%s" % (acct, org)


def cfg(known=None, current=(B, OB), moves=None, **extra):
    c = {"knownAccounts": known if known is not None else {
        A: {"emailAddress": "a@x.invalid", "organizations": {OA: "Org A"}},
        B: {"emailAddress": "b@x.invalid", "organizations": {OB: "Org B"}}}}
    if current:
        c["oauthAccount"] = {"accountUuid": current[0], "organizationUuid": current[1]}
    if moves is not None:
        c["approvedAccountMoves"] = moves
    c.update(extra)
    return c


class MissingMoves(TestCase):
    def test_every_ordered_pair_of_two_logins(self):
        self.assertEqual(am.missing_moves(cfg()), {
            login(A, OA) + ">" + login(B, OB): True,
            login(B, OB) + ">" + login(A, OA): True})

    def test_an_account_in_two_organizations_is_two_logins(self):
        known = {A: {"organizations": {OA: "A"}}, B: {"organizations": {OB: "B", OB2: "B2"}}}
        got = am.missing_moves(cfg(known=known))
        self.assertEqual(len(got), 6)
        self.assertIn(login(B, OB) + ">" + login(B, OB2), got)
        self.assertIn(login(B, OB2) + ">" + login(A, OA), got)

    def test_the_current_login_counts_even_when_not_yet_known(self):
        known = {A: {"organizations": {OA: "A"}}}
        self.assertEqual(set(am.missing_moves(cfg(known=known))), {
            login(A, OA) + ">" + login(B, OB), login(B, OB) + ">" + login(A, OA)})

    def test_an_existing_key_is_never_changed(self):
        mine = login(A, OA) + ">" + login(B, OB)
        got = am.missing_moves(cfg(moves={mine: False}))
        self.assertNotIn(mine, got)
        self.assertEqual(set(got), {login(B, OB) + ">" + login(A, OA)})

    def test_nothing_missing_is_empty(self):
        full = {login(A, OA) + ">" + login(B, OB): True, login(B, OB) + ">" + login(A, OA): True}
        self.assertEqual(am.missing_moves(cfg(moves=full)), {})

    def test_one_login_has_no_move(self):
        self.assertEqual(am.missing_moves(cfg(known={B: {"organizations": {OB: "B"}}})), {})

    def test_odd_shapes_are_skipped_not_raised(self):
        for known in ([], "x", {A: "x"}, {A: {"organizations": ["x"]}}, {"": {"organizations": {OA: 1}}}):
            self.assertEqual(am.missing_moves(cfg(known=known, current=None)), {}, known)
        self.assertEqual(am.missing_moves({"oauthAccount": "x", "knownAccounts": None}), {})
        self.assertEqual(am.missing_moves(cfg(moves=["x"])), {})

    def test_an_id_with_a_separator_is_not_a_login(self):
        known = {"a:b": {"organizations": {OA: "A"}}, A: {"organizations": {"o>p": "A"}}}
        self.assertEqual(am.missing_moves(cfg(known=known, current=None)), {})


class ReconcileFile(TestCase):
    def setUp(self):
        self.td = tempfile.mkdtemp(prefix="am1493-")
        self.path = Path(self.td) / ".claude.json"

    def tearDown(self):
        for p in Path(self.td).iterdir():
            p.unlink()
        os.rmdir(self.td)

    def write(self, data, text=None):
        self.path.write_text(text if text is not None else json.dumps(data), encoding="utf-8")
        os.chmod(self.path, 0o600)

    def test_adds_the_missing_moves_and_keeps_every_other_key(self):
        self.write(cfg(moves={"keep": True}, projects={"/p": {"x": "ž"}}, numStartups=7))
        self.assertEqual(am.reconcile_account_moves(self.path), 2)
        got = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual(got["numStartups"], 7)
        self.assertEqual(got["projects"], {"/p": {"x": "ž"}})
        self.assertTrue(got["approvedAccountMoves"]["keep"])
        self.assertTrue(got["approvedAccountMoves"][login(A, OA) + ">" + login(B, OB)])
        self.assertIn("ž", self.path.read_text(encoding="utf-8"))

    def test_keeps_the_file_mode(self):
        self.write(cfg())
        am.reconcile_account_moves(self.path)
        self.assertEqual(stat.S_IMODE(os.stat(self.path).st_mode), 0o600)

    def test_no_write_when_nothing_is_missing(self):
        full = {login(A, OA) + ">" + login(B, OB): True, login(B, OB) + ">" + login(A, OA): True}
        self.write(None, text=json.dumps(cfg(moves=full), indent=4))
        before = self.path.read_text(encoding="utf-8")
        with mock.patch.object(am, "_atomic_write_text") as w:
            self.assertEqual(am.reconcile_account_moves(self.path), 0)
        w.assert_not_called()
        self.assertEqual(self.path.read_text(encoding="utf-8"), before)

    def test_invalid_json_is_left_alone(self):
        self.write(None, text="{not json")
        self.assertIsNone(am.reconcile_account_moves(self.path))
        self.assertEqual(self.path.read_text(encoding="utf-8"), "{not json")

    def test_a_missing_file_is_left_alone(self):
        self.assertEqual(am.reconcile_account_moves(Path(self.td) / "nope.json"), 0)
        self.assertFalse((Path(self.td) / "nope.json").exists())

    def test_a_non_object_is_left_alone(self):
        self.write([1, 2])
        self.assertIsNone(am.reconcile_account_moves(self.path))


class InstallStep(TestCase):
    def test_never_raises_and_reports(self):
        with mock.patch.object(am, "reconcile_account_moves", side_effect=RuntimeError("boom")):
            self.assertFalse(am.install_step("/x"))
        with mock.patch.object(am, "reconcile_account_moves", return_value=3):
            self.assertTrue(am.install_step("/x"))
        with mock.patch.object(am, "reconcile_account_moves", return_value=None):
            self.assertFalse(am.install_step("/x"))

    def test_install_calls_it(self):
        import inspect
        import airuleset
        self.assertIn('__import__("cli_account_moves").install_step()',
                      inspect.getsource(airuleset.cmd_install))


class RealHomeUnderPytest(TestCase):
    """#1196 pattern: many install tests run cmd_install for real with only
    CLAUDE_DIR patched, so the step must leave the real ~/.claude.json alone
    when a test did not hand it a path."""

    def test_the_default_path_is_not_touched_under_pytest(self):
        with mock.patch.dict(os.environ, {"PYTEST_CURRENT_TEST": "x"}), \
                mock.patch.object(am, "reconcile_account_moves") as r:
            self.assertTrue(am.install_step())
        r.assert_not_called()

    def test_an_explicit_path_still_runs_under_pytest(self):
        with mock.patch.dict(os.environ, {"PYTEST_CURRENT_TEST": "x"}), \
                mock.patch.object(am, "reconcile_account_moves", return_value=2) as r:
            self.assertTrue(am.install_step("/nonexistent/x.json"))
        r.assert_called_once_with("/nonexistent/x.json")
