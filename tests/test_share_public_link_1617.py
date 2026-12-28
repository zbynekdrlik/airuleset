"""`share --public`: a link that opens without a login, made by the project itself (#1617).

The owner, 28.12.2026: "ma vediet vytvarat aj verejne linky". One Access app per lane lets
everybody through on `<host>/s/public/`; the file server serves there only what was shared
with `--public`, so an ordinary link never opens by changing its address.
"""
import contextlib
import http.client
import io
import os
import socket
import tempfile
import threading
import time
import types
import unittest
from pathlib import Path
from unittest import mock

import cli_drop_gateway as dg
import cli_drop_golive as gl
import cli_filedrop_watchdog as fw
import cli_webterm_access as acc
import filedrop
from filedrop import server as fserver
from filedrop import share as fshare

HOST = "drop-dev1-fohmixer.newlevel.media"


class Files(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.base = Path(td.name) / "drop"
        self.clip = Path(td.name) / "clip.mp4"
        self.clip.write_bytes(bytes(range(256)) * 40)

    def share(self, public):
        """The path of a new link, as the browser asks for it."""
        url, _dest = fshare.share(self.clip, base_dir=self.base, public=public)
        return "/s/" + url.split("/", 3)[3]


class TestWhatThePublicPathServes(Files):
    def test_a_public_file_opens_there(self):
        path = self.share(True)
        self.assertRegex(path, r"^/s/public/[A-Za-z0-9_-]{16,}/clip\.mp4$")
        self.assertEqual(fserver.safe_resolve(path, self.base).read_bytes(), self.clip.read_bytes())

    def test_an_ordinary_link_does_not_open_as_public_nor_the_other_way(self):
        ordinary, public = self.share(False), self.share(True)
        self.assertIsNotNone(fserver.safe_resolve(ordinary, self.base))
        self.assertIsNone(fserver.safe_resolve(ordinary.replace("/s/", "/s/public/"), self.base))
        self.assertIsNone(fserver.safe_resolve(public.replace("/public/", "/"), self.base))

    def test_no_way_around_from_the_public_path(self):
        token_name = self.share(False)[len("/s/"):]
        for bad in ("/s/public/../%s", "/s/public/..%%2f%s", "/s/public/%%2e%%2e/%s", "/s/public//../%s",
                    "/s/public/public/%s", "/s/public/./%s", "/s/s/%s"):
            self.assertIsNone(fserver.safe_resolve(bad % token_name, self.base), bad)
        for bad in ("/s/public", "/s/public/", "/s/public/clip.mp4"):
            self.assertIsNone(fserver.safe_resolve(bad, self.base), bad)

    def test_a_public_link_ends_after_14_days_also_when_nothing_is_shared_any_more(self):
        path, ordinary = self.share(True), self.share(False)
        for p in (path, ordinary):
            folder = fserver.safe_resolve(p, self.base).parent
            os.utime(folder, (time.time() - 15 * 86400,) * 2)
        self.assertIsNone(fserver.safe_resolve(path, self.base))
        self.assertIsNotNone(fserver.safe_resolve(ordinary, self.base))       # behind the login, as before

    def test_old_public_files_go_and_fresh_ones_stay(self):
        old, fresh = self.share(True), self.share(True)
        folder = fserver.safe_resolve(old, self.base).parent
        os.utime(folder, (1, 1))
        os.utime(self.base / "public", (1, 1))          # its own age says nothing about the files
        fshare.prune(now=time.time(), base_dir=self.base)
        self.assertIsNone(fserver.safe_resolve(old, self.base))
        self.assertIsNotNone(fserver.safe_resolve(fresh, self.base))


class TestPartsOfAFile(Files):
    """A phone's video player asks for parts of the file and may give up without them."""

    def get(self, wanted=None, method="GET", **more):
        path = self.share(True)
        srv = fserver.make_server("127.0.0.1", 0, base_dir=self.base)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        con = http.client.HTTPConnection("127.0.0.1", srv.server_address[1], timeout=10)
        self.addCleanup(con.close)
        con.request(method, path, headers={**({"Range": wanted} if wanted else {}), **more})
        r = con.getresponse()
        return r.status, r.headers, r.read()

    def test_parts(self):
        data = self.clip.read_bytes()
        for wanted, start, end in (("bytes=0-1", 0, 1), ("bytes=100-", 100, 10239), ("bytes=-5", 10235, 10239),
                                   ("bytes=10-99999", 10, 10239), ("bytes=-99999", 0, 10239)):
            status, headers, body = self.get(wanted)
            self.assertEqual((status, headers["Content-Range"]), (206, "bytes %d-%d/10240" % (start, end)), wanted)
            self.assertEqual((body, headers["Content-Length"]), (data[start:end + 1], str(end + 1 - start)), wanted)

    def test_a_part_that_is_not_there(self):
        for wanted in ("bytes=10240-", "bytes=-0"):
            status, headers, body = self.get(wanted)
            self.assertEqual((status, headers["Content-Range"], body), (416, "bytes */10240", b""), wanted)

    def test_everything_else_is_the_whole_file(self):
        for wanted in (None, "bytes=5-2", "bytes=0-1,4-5", "bytes=-", "lines=1-2", "bytes=a-b"):
            status, headers, body = self.get(wanted)
            self.assertEqual((status, headers["Accept-Ranges"], len(body)), (200, "bytes", 10240), wanted)
        status, _headers, body = self.get("bytes=0-1", **{"If-Range": '"another"'})
        self.assertEqual((status, len(body)), (200, 10240))

    def test_head_of_a_part(self):
        status, headers, body = self.get("bytes=0-1", method="HEAD")
        self.assertEqual((status, headers["Content-Length"], body), (206, "2", b""))


class TestOneRequestIsOneRequest(Files):
    """What a request carries is never read as the next one: behind the tunnel the visitors share
    a connection, so a body could ask for a file its sender may not see (review of #1617)."""

    def talk(self, raw):
        srv = fserver.make_server("127.0.0.1", 0, base_dir=self.base)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        with socket.create_connection(("127.0.0.1", srv.server_address[1]), timeout=10) as s:
            s.sendall(raw)
            s.shutdown(socket.SHUT_WR)
            got = b""
            while chunk := s.recv(1 << 16):
                got += chunk
        return got

    def test_a_body_is_not_the_next_request(self):
        inner = b"GET %s HTTP/1.1\r\nHost: x\r\n\r\n" % self.share(False).encode()
        for line in (b"POST /s/public/x", b"GET /s/public/x", b"HEAD /healthz/s", b"PUT /healthz/s"):
            for size in (b"Content-Length: %d\r\n" % len(inner), b"Transfer-Encoding: chunked\r\n",
                         b"Content-Length: 0\r\nContent-Length: %d\r\n" % len(inner)):
                got = self.talk(line + b" HTTP/1.1\r\nHost: x\r\n" + size + b"\r\n" + inner)
                self.assertEqual(got.count(b"HTTP/1.1 "), 1, (line, size, got[:300]))
                self.assertEqual(got.count(b"Connection: close"), 1, got[:300])

    def test_a_header_the_parser_gives_up_on_does_not_hide_a_body(self):
        inner = b"GET %s HTTP/1.1\r\nHost: x\r\n\r\n" % self.share(False).encode()
        n = b"%d" % len(inner)
        for bad in (b"Content-Length : " + n, b"Content-Length\t: " + n, b"Transfer-Encoding : chunked",
                    b"no colon here\r\nContent-Length: " + n, b"A b: 1\r\nContent-Length: " + n,
                    b"X\x00: 1\r\nContent-Length: " + n, b"X\xe1: 1\r\nContent-Length: " + n,
                    b"X: 1\r\r\nContent-Length: " + n, b"Host: x\r\n Content-Length: " + n,
                    b"Content-Length: 0\xa0", b"Content-Length: 0\r\n " + n):
            got = self.talk(b"POST /healthz/s HTTP/1.1\r\nA: b\r\n" + bad + b"\r\n\r\n" + inner)
            self.assertEqual(got.count(b"HTTP/1.1 "), 1, (bad, got[:300]))

    def test_the_answer_says_that_the_connection_ends_not_the_go_ahead_before_it(self):
        got = self.talk(b"POST /x HTTP/1.1\r\nHost: x\r\nConnection: close\r\nExpect: 100-continue\r\nContent-Length: 1\r\n\r\nx")
        go, _sep, answer = got.partition(b"\r\n\r\n")
        self.assertIn(b"100 Continue", go)
        self.assertNotIn(b"Connection", go)
        self.assertEqual(answer.count(b"Connection: close"), 1)

    def test_requests_without_a_body_still_share_a_connection(self):
        one = b"GET %s HTTP/1.1\r\nHost: x\r\nContent-Length: 0\r\n\r\n" % self.share(False).encode()
        got = self.talk(one * 3)
        self.assertEqual((got.count(b"HTTP/1.1 200"), got.count(b"Connection: close")), (3, 0))

    def test_every_small_server_has_it(self):
        folder = Path(fserver.__file__).parent
        found = [p.name for p in sorted(folder.glob("*.py")) if "BaseHTTPRequestHandler)" in p.read_text(encoding="utf-8")]
        self.assertEqual(found, ["one_request.py"])


class TestCommand(unittest.TestCase):
    TOKEN = "TOKTOKTOKTOKTOKTOK12"

    def run_share(self, status, public=True, access=True):
        def fake_share(path, base_dir=None, public=False):
            return "http://100.64.0.1:8790/%s%s/rec.wav" % ("public/" if public else "", self.TOKEN), Path("/x")
        out, err, code = io.StringIO(), io.StringIO(), None
        with mock.patch.object(fshare, "share", fake_share), \
                mock.patch.object(fw, "_filedrop_is_live", lambda u, timeout=2: True), \
                mock.patch.object(dg, "resolve_public_lane_full", lambda *a, **k: (HOST, 8870, "100.64.0.1")), \
                mock.patch.object(dg, "drop_lane_for_account", lambda *a, **k: types.SimpleNamespace(access=access)), \
                mock.patch.object(fw, "_public_share_status", lambda u, timeout=3: status), \
                mock.patch.object(fw, "_public_share_probe", lambda u, timeout=3: (204, fserver.instance_id(8790))), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                fw.cmd_share(types.SimpleNamespace(path="/tmp/rec.wav", public=public))
            except SystemExit as e:
                code = e.code
        return code, out.getvalue(), err.getvalue()

    def test_a_public_link_says_that_anybody_can_open_it(self):
        code, out, _err = self.run_share(200)
        self.assertIsNone(code)
        self.assertTrue(out.startswith("https://%s/s/public/%s/rec.wav " % (HOST, self.TOKEN)), out)
        self.assertIn("bez prihlásenia", out)
        self.assertIn("14 dní", out)

    def test_a_link_that_asks_for_a_login_is_not_given_out_as_public(self):
        code, out, err = self.run_share(302)
        self.assertEqual((code, out), (1, ""))
        self.assertIn("login", err)

    def test_an_ordinary_link_stays_as_it_was(self):
        code, out, _err = self.run_share(302, public=False)
        self.assertIsNone(code)
        self.assertTrue(out.startswith("https://%s/s/%s/rec.wav " % (HOST, self.TOKEN)), out)
        self.assertNotIn("bez prihlásenia", out)

    def test_the_flag(self):
        import airuleset
        seen = []
        with mock.patch.dict(airuleset.SUBCOMMANDS, share=lambda args: seen.append(args.public)), \
                contextlib.redirect_stderr(io.StringIO()):
            for flags in ([], ["--public"], ["--public", "--private"]):
                with mock.patch("sys.argv", ["airuleset.py", "share", *flags, "x"]), contextlib.suppress(SystemExit):
                    airuleset.main()
        self.assertEqual(seen, [False, True])           # both flags together are refused


class TestAccessApp(unittest.TestCase):
    def test_everybody_on_exactly_the_public_path(self):
        p = gl.public_share_payload(HOST)
        self.assertEqual(p["domain"], HOST + "/s/public")
        self.assertEqual([(x["decision"], x["include"]) for x in p["policies"]], [("bypass", [{"everyone": {}}])])
        for bad in ("*.newlevel.media", HOST + "/x", HOST + ":443", "", None):
            with self.assertRaises(ValueError):
                gl.public_share_payload(bad)

    def test_the_path_is_the_one_the_server_knows_and_no_token_can_be_it(self):
        self.assertEqual(gl.public_share_payload(HOST)["domain"], "%s/s/%s" % (HOST, filedrop.PUBLIC_DIR))
        self.assertIsNone(fserver._TOKEN_RE.match(filedrop.PUBLIC_DIR))

    def test_a_failure_is_loud_and_leaves_the_lane_live(self):
        def refuses(method, path, body):
            if method == "GET":
                return 200, {"success": True, "result": []}
            return 500, {"success": False, "errors": [{"message": "boom"}]}
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            line = gl.apply_public_share(acc.AccessClient("a", token="t", transport=refuses), HOST, dry_run=False)
        self.assertIn("FAILED", line)
        self.assertIn(HOST, err.getvalue())


if __name__ == "__main__":
    unittest.main()
