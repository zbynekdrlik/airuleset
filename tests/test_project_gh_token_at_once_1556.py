"""#1556: one account after the other took 249 s of the unit's 300, and the CI secrets never had their turn."""
import contextlib
import io
import sys
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import cli_project_ci_sync as ci_sync  # noqa: E402
import cli_project_gh_token as pgt  # noqa: E402


class SeveralAtOnce(unittest.TestCase):
    def test_accounts_do_not_wait_for_each_other_and_the_secrets_come_last(self):
        lock, two, now, most, done = threading.Lock(), threading.Barrier(2), [0], [0], []

        def mint(account, **_kw):
            with lock:
                now[0] += 1
                most[0] = max(most[0], now[0])
            if account in ("akcie", "autofocus"):
                two.wait(timeout=5)             # breaks when the second begins only after the first
            time.sleep(0.02)
            with lock:
                now[0] -= 1
                done.append(account)
            return 0
        args = mock.Mock(action="mint", account=None, all=True, dry_run=False, key=None)
        with mock.patch.object(pgt, "mint_account", side_effect=mint), \
                mock.patch.object(ci_sync, "run_after_mint", side_effect=lambda *_: done.append("secrets") or 0):
            self.assertEqual(pgt.cmd_project_gh_token(args), 0)
        self.assertEqual(most[0], 2)            # six at once would pass GitHub's points for a minute
        self.assertEqual((done[-1], sorted(done[:-1])), ("secrets", pgt.github_app_accounts()))

    def test_one_account_that_breaks_takes_no_other_with_it(self):
        done = []

        def mint(account, **_kw):
            if account == "akcie":
                raise RuntimeError("private words")
            done.append(account)
            return 0
        args = mock.Mock(action="mint", account=None, all=True, dry_run=False, key=None)
        with mock.patch.object(pgt, "mint_account", side_effect=mint), \
                mock.patch.object(ci_sync, "run_after_mint", side_effect=lambda *_: done.append("secrets") or 0), \
                contextlib.redirect_stderr(io.StringIO()) as said:
            self.assertEqual(pgt.cmd_project_gh_token(args), 1)
        self.assertEqual(sorted(done), sorted(["secrets", *pgt.github_app_accounts()[1:]]))
        self.assertIn("akcie: FAILED — unexpected RuntimeError", said.getvalue())
        self.assertNotIn("private words", said.getvalue())


if __name__ == "__main__":
    unittest.main()
