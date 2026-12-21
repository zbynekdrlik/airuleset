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
        for known in ([], "x", {A: "x"}, {A: {"organizations": ["x"]}},
                      {"": {"organizations": {OA: 1}}, B: {"organizations": {OB: 1}}},
                      {A: {"organizations": {"": 1}}, B: {"organizations": {OB: 1}}}):
            self.assertEqual(am.missing_moves(cfg(known=known, current=None)), {}, known)
        one = {B: {"organizations": {OB: 1}}}
        for bad in ({"accountUuid": 5, "organizationUuid": OB}, {"accountUuid": A, "organizationUuid": None}):
            self.assertEqual(am.missing_moves({"knownAccounts": one, "oauthAccount": bad}), {}, bad)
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
        import shutil
        shutil.rmtree(self.td)

    def write(self, data, text=None, mode=0o600):
        self.path.write_text(text if text is not None else json.dumps(data), encoding="utf-8")
        os.chmod(self.path, mode)

    @property
    def lock(self):
        return Path(str(self.path) + ".lock")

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
        # 0644, not 0600: mkstemp creates 0600, so 0600 could not tell a kept mode from a lost one.
        self.write(cfg(), mode=0o644)
        self.assertEqual(am.reconcile_account_moves(self.path), 2)
        self.assertEqual(stat.S_IMODE(os.stat(self.path).st_mode), 0o644)

    def test_a_new_file_is_swapped_in(self):
        self.write(cfg())
        before = os.stat(self.path).st_ino
        self.assertEqual(am.reconcile_account_moves(self.path), 2)
        self.assertNotEqual(os.stat(self.path).st_ino, before)
        self.assertEqual([p.name for p in Path(self.td).iterdir()], [".claude.json"])

    def test_writes_under_claude_codes_lock_and_releases_it(self):
        # Claude Code saves ~/.claude.json under proper-lockfile's `<file>.lock` directory.
        self.write(cfg())
        real = am._atomic_write_text
        held = []

        def spy(*a, **k):
            held.append(self.lock.is_dir())
            return real(*a, **k)
        with mock.patch.object(am, "_atomic_write_text", side_effect=spy):
            self.assertEqual(am.reconcile_account_moves(self.path), 2)
        self.assertEqual(held, [True])
        self.assertFalse(self.lock.exists())

    def test_a_held_lock_is_waited_on_and_never_taken(self):
        self.write(cfg())
        before = self.path.read_bytes()
        self.lock.mkdir()
        with self.assertRaises(TimeoutError):
            am.reconcile_account_moves(self.path, wait=0.2)
        self.assertTrue(self.lock.is_dir())
        self.assertEqual(self.path.read_bytes(), before)

    def test_a_dead_lock_is_cleared(self):
        self.write(cfg())
        self.lock.mkdir()
        old = os.stat(self.lock).st_mtime - 3600
        os.utime(self.lock, (old, old))
        self.assertEqual(am.reconcile_account_moves(self.path, wait=0.2), 2)
        self.assertFalse(self.lock.exists())

    def test_a_change_made_meanwhile_is_kept(self):
        # A writer that ignores the lock changes the file between our read and our swap.
        self.write(cfg())
        real = am._atomic_write_text
        calls = []

        def racer(*a, **k):
            if not calls:
                d = json.loads(self.path.read_text(encoding="utf-8"))
                d["other"] = 1
                self.path.write_text(json.dumps(d) + "   ", encoding="utf-8")
            calls.append(1)
            return real(*a, **k)
        with mock.patch.object(am, "_atomic_write_text", side_effect=racer):
            self.assertEqual(am.reconcile_account_moves(self.path), 2)
        got = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual(len(calls), 2)
        self.assertEqual(got["other"], 1)
        self.assertEqual(len(got["approvedAccountMoves"]), 2)

    def test_a_lone_surrogate_does_not_block_the_moves(self):
        # Node writes a cut emoji as a lone \\udXXX escape; Python cannot encode it as UTF-8.
        self.write(None, text=json.dumps(cfg())[:-1] + ', "cut": "x\\ud83d"}')
        self.assertEqual(am.reconcile_account_moves(self.path), 2)
        got = json.loads(self.path.read_bytes().decode("utf-8"))
        self.assertEqual(got["cut"], "x\ud83d")
        self.assertEqual(len(got["approvedAccountMoves"]), 2)

    def test_a_symlinked_file_is_written_through(self):
        real = Path(self.td) / "dotfiles" / "claude.json"
        real.parent.mkdir()
        real.write_text(json.dumps(cfg()), encoding="utf-8")
        self.path.symlink_to(real)
        self.assertEqual(am.reconcile_account_moves(self.path), 2)
        self.assertTrue(self.path.is_symlink())
        self.assertEqual(len(json.loads(real.read_text(encoding="utf-8"))["approvedAccountMoves"]), 2)

    def test_root_gives_the_file_back_to_its_owner(self):
        self.write(cfg())
        st = os.stat(self.path)
        with mock.patch.object(os, "geteuid", return_value=0), mock.patch.object(os, "chown") as ch:
            self.assertEqual(am.reconcile_account_moves(self.path), 2)
        self.assertEqual(ch.call_count, 1)
        self.assertEqual(ch.call_args[0][1:], (st.st_uid, st.st_gid))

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

    def test_the_warning_is_one_short_line(self):
        # A UnicodeEncodeError carries the whole serialized config; never print it.
        import io
        err = io.StringIO()
        with mock.patch.object(am, "reconcile_account_moves", side_effect=RuntimeError("secret" * 2000)), \
                mock.patch.object(sys, "stderr", err):
            self.assertFalse(am.install_step("/x"))
        self.assertIn("RuntimeError", err.getvalue())
        self.assertLess(len(err.getvalue()), 300)

    def test_install_calls_it_and_a_failure_fails_the_install(self):
        import inspect
        import airuleset
        self.assertIn('install_failed |= not __import__("cli_account_moves").install_step()',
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
