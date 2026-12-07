"""#1446: a live #1184 project account's pings belong to owner zbynek.

dstack@dev1 (7.12.2026): `notify --run-card` exited 1 `no-config` (no-token).
The account's tmux session is named after the account (`dstack`, no group), so
`resolve_owner()` returned `dstack`, which is not on the #1137 policy, and the
send fell through to the token check. A live project account (the root render's
`/etc/airuleset/project-accounts/<user>` marker) resolves to `zbynek`, so the
policy suppresses the run-card like on every other zbynek box.
"""

import os
import shutil
import sys
import tempfile
import unittest
import unittest.mock as m
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import cli_account_hardening  # noqa: E402
import notify  # noqa: E402


class TestMarkerDir(unittest.TestCase):
    def test_marker_dir_matches_the_root_render(self):
        self.assertEqual(notify.PROJECT_ACCOUNT_MARKER_DIR, cli_account_hardening.MARKER_DIR)


class TestProjectAccountOwner(unittest.TestCase):
    def setUp(self):
        self.markers = Path(tempfile.mkdtemp(prefix="airuleset-1446-"))
        self.addCleanup(shutil.rmtree, self.markers, True)
        self.home = self.markers / "home"
        (self.home / ".claude").mkdir(parents=True)
        env = {"HOME": str(self.home), "TMUX": "/tmp/fake,1,0"}
        for p in (m.patch.dict(os.environ, env),
                  m.patch.object(notify, "PROJECT_ACCOUNT_MARKER_DIR", str(self.markers)),
                  m.patch.object(notify, "_current_user", lambda: "dstack"),
                  m.patch.object(notify, "_claude_dir", lambda: str(self.home / ".claude"))):
            p.start()
            self.addCleanup(p.stop)
        os.environ.pop("AIRULESET_NOTIFY_OWNER", None)
        self.posts = []
        p = m.patch.object(notify, "_post_discord",
                           lambda *a, **k: self.posts.append(a) or "1446001")
        p.start()
        self.addCleanup(p.stop)

    def _tmux_says(self, name):
        done = m.Mock(stdout=name + "\n", returncode=0)
        return m.patch.object(notify.subprocess, "run", return_value=done)

    def test_live_project_account_resolves_to_zbynek(self):
        (self.markers / "dstack").write_text("")
        with self._tmux_says("dstack"):
            self.assertEqual(notify.resolve_owner(), "zbynek")

    def test_unmarked_account_keeps_the_tmux_fallback(self):
        with self._tmux_says("dstack"):
            self.assertEqual(notify.resolve_owner(), "dstack")

    def test_stream_map_still_wins_over_a_marker(self):
        (self.markers / "dstack").write_text("")
        with m.patch.dict(notify.STREAM_NOTIFY_OWNER, {"dstack": "david"}):
            self.assertEqual(notify.resolve_owner(), "david")

    def test_forced_owner_still_wins(self):
        (self.markers / "dstack").write_text("")
        with m.patch.dict(os.environ, {"AIRULESET_NOTIFY_OWNER": "david"}):
            self.assertEqual(notify.resolve_owner(), "david")

    def test_run_card_send_is_suppressed_without_a_token(self):
        (self.markers / "dstack").write_text("")
        with self._tmux_says("dstack"):
            status = notify.send("card body", dedup_key="dstack#465", env={})
        self.assertEqual(status, "suppressed")
        self.assertEqual(self.posts, [])


if __name__ == "__main__":
    unittest.main()
