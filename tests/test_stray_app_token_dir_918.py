"""#918: _stream_self_login() returns wrong identity on a PAT box with a
stray App-token directory.

Root cause: _stream_self_login() checks _is_gh_app_token_box() (directory
existence only), and when True returns STREAM_APP_BOT_LOGIN unconditionally
— even when the active gh auth is a PAT (kvaskodev), not an App token.
This made _issue_comment_ages() unable to match own prior comments
(authored by the PAT login). _bounce_round() no longer depends on
self_login (it counts BOUNCE verdict comments, #1474), but the identity
fix remains important for _issue_comment_ages().

The fix validates the App-token-box detection: if _gh_login() returns a
real login (not None), the box is operating as a PAT box and the stray
directory should be ignored.
"""

import json
import os
import unittest
from unittest import mock

import airuleset
import cli_quals


PAT_LOGIN = "kvaskodev"
APP_BOT = "app/odoo-erp-stream-tokens"


class TestStrayAppTokenDir(unittest.TestCase):
    """_stream_self_login must return the PAT login, not the App bot login,
    when the App-token directory exists but the active auth is a PAT."""

    def test_pat_box_with_stray_dir_returns_pat_login(self):
        """On a PAT box where _is_gh_app_token_box() is True (stray dir),
        _stream_self_login() must return the real PAT login, not
        STREAM_APP_BOT_LOGIN."""
        with mock.patch.object(cli_quals, "_is_gh_app_token_box",
                               return_value=True), \
             mock.patch.object(airuleset, "_gh_login",
                               return_value=PAT_LOGIN):
            result = cli_quals._stream_self_login()
        self.assertEqual(PAT_LOGIN, result,
                         "_stream_self_login must prefer the real PAT login "
                         "over the App bot login when the active auth is a PAT")

    @mock.patch.dict(os.environ, {"GH_APP_TOKEN_DIR": "/nonexistent/918"})  # no .app (1129)
    def test_genuine_app_token_box_returns_bot_login(self):
        """On a genuine App-token box (_gh_login returns None because
        gh api user 403s), _stream_self_login must still return
        STREAM_APP_BOT_LOGIN."""
        with mock.patch.object(cli_quals, "_is_gh_app_token_box",
                               return_value=True), \
             mock.patch.object(airuleset, "_gh_login",
                               return_value=None):
            result = cli_quals._stream_self_login()
        self.assertEqual(APP_BOT, result,
                         "Genuine App-token box must still return "
                         "STREAM_APP_BOT_LOGIN")

    def test_no_app_dir_returns_gh_login(self):
        """When _is_gh_app_token_box() is False, _stream_self_login must
        return _gh_login() as before (the unchanged baseline)."""
        with mock.patch.object(cli_quals, "_is_gh_app_token_box",
                               return_value=False), \
             mock.patch.object(airuleset, "_gh_login",
                               return_value=PAT_LOGIN):
            result = cli_quals._stream_self_login()
        self.assertEqual(PAT_LOGIN, result)


class TestBounceRoundStrayDir(unittest.TestCase):
    """_bounce_round never depends on self_login: it counts gatekeeper BOUNCE
    verdict comments (#1474; label events before it, #942). The stray-directory
    identity mismatch (#918) cannot affect the round."""

    def test_round_independent_of_self_login(self):
        verdict = {"body": "## Gatekeeper review verdict: BOUNCE\n- x"}
        def runner(*args, **kwargs):
            if args and args[0] == "api":
                return json.dumps([verdict, {"body": "READY-FOR-REVIEW"}, verdict])
            return json.dumps({"labels": [{"name": "prio:bounce"}]})
        rnd_app = cli_quals._bounce_round(1, APP_BOT, runner=runner,
                                           repo="o/n")
        rnd_pat = cli_quals._bounce_round(1, PAT_LOGIN, runner=runner,
                                           repo="o/n")
        self.assertEqual(rnd_app, rnd_pat,
                         "Round must be identical regardless of self_login")
        self.assertEqual(3, rnd_app, "Two BOUNCE verdicts -> round 3")


if __name__ == "__main__":
    unittest.main()
