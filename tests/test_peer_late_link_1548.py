"""#1548: a session that started before its project or its first link was known (smixer, 24.12.2026)
hears messages once they are there, without a restart."""
import os
import sys
import threading
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_peer_channel_1266 import HOST, ME, _Env, _Recorder, _write_config, pc  # noqa: E402


class LateLink(_Env):
    def session(self, cwd, **kw):
        p = pc.Peer(HOST, ME, os.getuid(), cwd, self.home, sock_dir=self.sock, config_dir=self.cfg,
                    log=_Recorder(), notify=lambda text, meta: None, **dict({"armed": True}, **kw))
        self.addCleanup(p.close)
        return p

    def wait(self, peer, looks=3):
        """What the background thread does, `looks` times and without the pause."""
        class Done(threading.Event):
            left = looks

            def wait(self, timeout=None):
                Done.left -= 1
                return Done.left < 0
        peer.wait_for_link(Done())

    def test_a_project_that_is_registered_later(self):
        cwd = os.path.join(self.home, "devel", "beta")
        os.makedirs(cwd)
        text = Path(self.cfg, pc.REGISTRY_FILE).read_text()
        Path(self.cfg, pc.REGISTRY_FILE).write_text("[]")
        p = self.session(cwd)
        self.assertFalse(p.start_listener())
        self.assertIsNone(p.project)
        self.wait(p)
        self.assertIsNone(p.listener)
        Path(self.cfg, pc.REGISTRY_FILE).write_text(text)
        self.wait(p)
        self.assertEqual((p.project, p.problem, p.listener is not None), ("beta", None, True))

    def test_a_first_link_that_comes_later_and_a_quiet_log_until_then(self):
        p = self.peer("gamma")
        p.start_listener()
        before = len(p.rec.events)
        self.wait(p)
        self.assertEqual((p.listener, len(p.rec.events)), (None, before))
        _write_config(self.cfg, self.LINKS + [["alpha", "gamma"]])
        self.wait(p)
        self.assertIsNotNone(p.listener)

    def test_it_ends_when_it_listens_or_may_not_listen(self):
        self.wait(self.session("/", armed=False), looks=10 ** 9)
        p = self.peer("alpha")
        p.start_listener()
        self.wait(p, looks=10 ** 9)

    def test_two_threads_make_one_listener(self):
        p = self.peer("alpha")
        ts = [threading.Thread(target=p.start_listener) for _ in range(8)]
        [t.start() for t in ts]
        [t.join() for t in ts]
        self.assertEqual(p.log.names().count("register"), 1)

    def test_serve_looks_again_until_the_session_ends(self):
        asked, ended = [], threading.Event()

        def look(peer, done):
            asked.append(peer.project)
            done.wait(5)
            ended.set()
        with mock.patch.object(pc, "active_config_dir", return_value=self.cfg), \
                mock.patch.object(pc.Peer, "wait_for_link", look), \
                mock.patch.object(pc.McpServer, "run", lambda server: None), \
                mock.patch.object(pc.Peer, "start_listener"), mock.patch.object(pc.signal, "signal"), \
                mock.patch.object(pc.pwd, "getpwuid", return_value=mock.Mock(pw_name=ME, pw_dir=self.home)):
            self.assertEqual(pc.main(["serve"]), 0)
            self.assertTrue(ended.wait(5))
        self.assertEqual(asked, [None])


if __name__ == "__main__":
    unittest.main()
