"""#1469: one failed remote deploy must not skip the fleet's root legs.

`_deploy_to_all_remotes` ends a run with a failed target in `sys.exit(1)`.
Before #1469 that exit left `cmd_push` before step 4 (shared-stream resource
guards) and step 5 (disk-guard root legs incl. #1391 autorecover, peer channel,
newlevel writer), so a single transient github.com timeout on one account
(companion-updater@dev1, 10.12.2026) skipped every root change of that push on
every box. The push must still exit non-zero."""
import io
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import airuleset  # noqa: E402
import cli_newlevel_writer  # noqa: E402
import cli_peer_channel  # noqa: E402
import cli_toolchain_root  # noqa: E402

HOSTS = [{"name": "dev2", "host": "1.2.3.4", "user": "u", "repo_path": "~/x"}]


def _run(rc):
    """`rc` only for the remote deploy's ssh; every local step succeeds."""
    def fake_run(cmd, *a, **k):
        remote = bool(cmd) and cmd[0] in ("ssh", "sshpass")
        return mock.Mock(returncode=rc if remote else 0, stdout="ok", stderr="")
    return fake_run


class TestRootLegsRunAfterAFailedRemote(unittest.TestCase):

    def _push(self, rc):
        with mock.patch("subprocess.run", side_effect=_run(rc)), \
                mock.patch.object(airuleset, "cmd_install"), \
                mock.patch.object(airuleset, "REMOTE_HOSTS", HOSTS), \
                mock.patch.object(airuleset, "provision_shared_stream_guards") as guards, \
                mock.patch.object(airuleset, "provision_disk_guard_root") as root, \
                mock.patch.object(cli_peer_channel, "provision_peer_channel_root") as peer, \
                mock.patch.object(cli_newlevel_writer, "provision_root") as writer, \
                mock.patch.object(cli_toolchain_root, "provision_root") as tools, \
                mock.patch("sys.stderr", io.StringIO()):
            code = None
            try:
                airuleset.cmd_push(mock.Mock())
            except SystemExit as e:
                code = e.code
        return code, guards, root, peer, writer, tools

    def test_a_failed_remote_still_runs_every_root_leg_and_exits_1(self):
        code, *legs = self._push(rc=1)
        self.assertEqual(code, 1)
        for leg in legs:
            leg.assert_called_once()

    def test_a_clean_run_runs_each_root_leg_once(self):
        code, *legs = self._push(rc=0)
        self.assertIn(code, (None, 0))
        for leg in legs:
            leg.assert_called_once()

    def test_a_leg_exiting_cannot_turn_the_failed_push_green(self):
        # review 1: a SystemExit(0) from a leg must not replace the exit 1
        with mock.patch("cli_remote._apply_root_legs", side_effect=SystemExit(0)):
            code = self._push(rc=1)[0]
        self.assertEqual(code, 1)

    def test_another_exit_from_the_deploy_loop_skips_the_legs(self):
        # review 1: only the failed-remote exit (code 1) runs the legs
        with mock.patch("cli_remote._deploy_to_all_remotes", side_effect=SystemExit(2)), \
                mock.patch("cli_remote._apply_root_legs") as legs:
            code = self._push(rc=0)[0]
        self.assertEqual(code, 2)
        legs.assert_not_called()


if __name__ == "__main__":
    unittest.main()
