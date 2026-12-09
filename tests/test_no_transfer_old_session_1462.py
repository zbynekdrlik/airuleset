"""#1462 (owner 9.12.2026): `accounts verify --no-transfer` must not pass while the
old newlevel account still holds the project's Claude conversation (blinderkitten:
an empty old checkout, but a 782 KB conversation left behind)."""
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import cli_account_verify as verify  # noqa: E402

SPEC = {"host": "dev1", "repo": "zbynekdrlik/blinderkitten", "project_dir": "devel/blinderkitten"}


def _run(stdout="", rc=0, calls=None):
    def run(argv, **kw):
        if calls is not None:
            calls.append(argv)
        return subprocess.CompletedProcess(argv, rc, stdout, "")
    return run


class TestClaudeKey(unittest.TestCase):
    def test_key_replaces_every_non_alnum(self):
        self.assertEqual(verify.claude_project_key("/home/newlevel/devel/wall_songs"),
                         "-home-newlevel-devel-wall-songs")
        self.assertEqual(verify.claude_project_key("/home/newlevel/devel/blinderkitten"),
                         "-home-newlevel-devel-blinderkitten")


class TestOldSessions(unittest.TestCase):
    def test_counts_per_old_path_and_asks_newlevel(self):
        calls = []
        found, err = verify.old_sessions("blinderkitten", SPEC,
                                         _run("/home/newlevel/devel/blinderkitten 1\n", calls=calls))
        self.assertIsNone(err)
        self.assertEqual(found, {"/home/newlevel/devel/blinderkitten": 1})
        self.assertIn("newlevel@", " ".join(calls[0]))
        self.assertIn("-home-newlevel-devel-blinderkitten", calls[0][-1])

    def test_failed_ssh_is_an_error(self):
        found, err = verify.old_sessions("blinderkitten", SPEC, _run(rc=255))
        self.assertIsNotNone(err)

    def test_host_without_newlevel_has_nothing(self):
        found, err = verify.old_sessions("x", dict(SPEC, host="nohost-1462"), _run(rc=255))
        self.assertEqual((found, err), ({}, None))


class TestSessionCheck(unittest.TestCase):
    def _check(self, old, n="0"):
        sections = {"session": {"count": [n]}}
        return verify._check_session("blinderkitten", SPEC, sections, True, old_sessions=old)

    def test_no_transfer_fails_while_the_old_conversation_exists(self):
        ok, detail = self._check(({"/home/newlevel/devel/blinderkitten": 1}, None))
        self.assertFalse(ok)
        self.assertIn("transfer-session blinderkitten --from-dir /home/newlevel/devel/blinderkitten", detail)

    def test_no_transfer_passes_when_nothing_is_left(self):
        ok, _ = self._check(({}, None))
        self.assertTrue(ok)

    def test_no_transfer_fails_when_the_old_home_cannot_be_read(self):
        ok, detail = self._check(({}, "ssh rc=255"))
        self.assertFalse(ok)
        self.assertIn("ssh rc=255", detail)

    def test_carried_conversation_passes_even_with_old_copy(self):
        ok, _ = self._check(({"/home/newlevel/devel/blinderkitten": 1}, None), n="1")
        self.assertTrue(ok)


if __name__ == "__main__":
    unittest.main()
