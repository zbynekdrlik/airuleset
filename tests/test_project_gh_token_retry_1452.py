"""#1452: a failed token delivery is retried every 5 min, not every 30.

songplayer@dev1 sat at its memory cap for ~85 min (7.12.2026); three 30-min
`mint --all` ticks timed out on ssh and its 1 h token expired. The retry timer
mints only DUE accounts: no state, a failed last mint, or a token expiring
within 25 min. A healthy fleet costs no GitHub call.
"""
import io
import json
import sys
import tempfile
import time
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import cli_project_gh_token as pgt  # noqa: E402
import cli_project_gh_token_retry as retry  # noqa: E402

NOW = 1_800_000_000


def _iso(epoch):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(epoch))


class _StateDir(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)

    def state(self, acct, record):
        (self.dir / ("%s.json" % acct)).write_text(json.dumps(record))


class TestDue(_StateDir):
    def due(self, accounts, pending=()):
        with mock.patch.object(retry, "_is_pending", lambda a: a in pending):
            return retry.due_accounts(accounts, now=NOW, directory=self.dir)

    def test_failed_last_mint_is_due(self):
        self.state("songplayer", {"ok": False, "error": "delivery failed (TimeoutExpired)"})
        self.assertEqual(self.due(["songplayer"]), ["songplayer"])

    def test_token_expiring_within_25_min_is_due(self):
        self.state("fohmixer", {"ok": True, "expires_at": _iso(NOW + 20 * 60)})
        self.assertEqual(self.due(["fohmixer"]), ["fohmixer"])

    def test_expired_token_is_due(self):
        self.state("fohmixer", {"ok": True, "expires_at": _iso(NOW - 60)})
        self.assertEqual(self.due(["fohmixer"]), ["fohmixer"])

    def test_never_minted_is_due(self):
        self.assertEqual(self.due(["varos"]), ["varos"])

    def test_fresh_token_is_not_due(self):
        # the 30-min timer re-mints at 30 min left; the retry must not double it
        self.state("dstack", {"ok": True, "expires_at": _iso(NOW + 31 * 60)})
        self.assertEqual(self.due(["dstack"]), [])

    def test_pending_account_is_never_due(self):
        self.state("songplayer", {"ok": False})
        self.assertEqual(self.due(["songplayer"], pending=("songplayer",)), [])

    def test_unreadable_expiry_is_due(self):
        self.state("dstack", {"ok": True, "expires_at": "garbage"})
        self.assertEqual(self.due(["dstack"]), ["dstack"])


class TestRun(_StateDir):
    def test_mints_only_due_accounts_and_reports_rc(self):
        self.state("songplayer", {"ok": False})
        self.state("dstack", {"ok": True, "expires_at": _iso(NOW + 50 * 60)})
        minted = []

        def mint(acct, **_kw):
            minted.append(acct)
            return 1

        out = io.StringIO()
        with mock.patch.object(retry, "_is_pending", lambda a: False), \
                mock.patch.object(pgt, "github_app_accounts", lambda: ["dstack", "songplayer"]), \
                redirect_stdout(out):
            rc = retry.run(now=NOW, directory=self.dir, mint=mint)
        self.assertEqual(minted, ["songplayer"])
        self.assertEqual(rc, 1)
        self.assertIn("songplayer", out.getvalue())

    def test_nothing_due_mints_nothing(self):
        self.state("dstack", {"ok": True, "expires_at": _iso(NOW + 50 * 60)})
        minted = []
        out = io.StringIO()
        with mock.patch.object(retry, "_is_pending", lambda a: False), \
                mock.patch.object(pgt, "github_app_accounts", lambda: ["dstack"]), \
                redirect_stdout(out):
            rc = retry.run(now=NOW, directory=self.dir,
                           mint=lambda a, **k: minted.append(a) or 0)
        self.assertEqual((minted, rc), ([], 0))


class TestTimer(unittest.TestCase):
    def test_controller_installs_the_5_min_retry_timer_too(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        units, calls = Path(tmp.name), []

        def systemctl(args):
            calls.append(list(args))
            return 0, "", ""
        with redirect_stdout(io.StringIO()):
            self.assertTrue(pgt.setup_timer(box_class_fn=lambda: "controller", user="airuleset",
                                            systemctl=systemctl, unit_dir=units))
        service = (units / "project-gh-token-retry.service").read_text()
        timer = (units / "project-gh-token-retry.timer").read_text()
        self.assertIn("%s/cli_project_gh_token_retry.py" % ROOT, service)
        self.assertIn("Type=oneshot", service)
        self.assertIn("OnUnitActiveSec=5min", timer)
        self.assertIn("Unit=project-gh-token-retry.service", timer)
        self.assertIn(["enable", "--now", "project-gh-token-retry.timer"], calls)
        # the main 30-min timer is unchanged
        self.assertIn(["enable", "--now", "project-gh-token.timer"], calls)


if __name__ == "__main__":
    unittest.main()
