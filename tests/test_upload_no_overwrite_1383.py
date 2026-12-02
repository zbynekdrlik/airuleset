"""#1383 review round: the no-overwrite upload keeps working where hard links
do not exist, and the page tells the owner the name a file was saved under.

The base behaviour (second same-name upload lands as `<stem> (2)<ext>`) is
locked in tests/test_upload_url.py::TestUploadCli.
"""
import http.client
import shutil
import sys
import tempfile
import urllib.error
import urllib.request
from pathlib import Path
from unittest import TestCase

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_upload_url import SERVER, _serve  # noqa: E402

# Runs the real server with os.link failing the way vfat/exFAT/some FUSE
# mounts fail it (EPERM), never with FileExistsError.
_NO_LINK = [sys.executable, "-c",
            "import errno,os,runpy,sys\n"
            "def _no_link(*a, **k):\n"
            "    raise OSError(errno.EPERM, 'Operation not permitted')\n"
            "os.link = _no_link\n"
            "sys.argv = sys.argv[1:]\n"
            "runpy.run_path(sys.argv[0], run_name='__main__')",
            str(SERVER)]


def _put(port, token, name, body):
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}/{token}/{name}", data=body, method="PUT")
    r = urllib.request.urlopen(req, timeout=5)
    return r.status, r.read().decode()


class NoHardLinkFs(TestCase):
    def test_same_name_uploads_work_without_hard_links(self):
        dest = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, dest, True)
        _, port = _serve(self, "tokNoLink", dest, ttl=30, launcher=_NO_LINK)
        self.assertEqual(_put(port, "tokNoLink", "a.txt", b"one")[0], 200)
        status, text = _put(port, "tokNoLink", "a.txt", b"two")
        self.assertEqual(status, 200)
        self.assertIn("a (2).txt", text)
        self.assertEqual((dest / "a.txt").read_bytes(), b"one")
        self.assertEqual((dest / "a (2).txt").read_bytes(), b"two")
        self.assertEqual(sorted(p.name for p in dest.iterdir()),
                         ["a (2).txt", "a.txt"])     # no staging leftovers


class PageShowsSavedName(TestCase):
    def test_page_reads_the_saved_name_from_the_response(self):
        dest = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, dest, True)
        _, port = _serve(self, "tokPage1383", dest, ttl=30)
        html = urllib.request.urlopen(
            f"http://127.0.0.1:{port}/tokPage1383/", timeout=5).read().decode()
        # The 200 body is `saved <path> (<n> bytes)`; the row must show that
        # name when it differs from the dropped file's name.
        self.assertIn("savedName(xhr.responseText)", html)
        self.assertIn("uložené ako", html)


# os.link fails (no hard links) AND os.replace fails after the O_EXCL claim.
_REPLACE_FAILS = [sys.executable, "-c",
                  "import errno,os,runpy,sys\n"
                  "def _no(*a, **k):\n"
                  "    raise OSError(errno.EPERM, 'Operation not permitted')\n"
                  "os.link = _no\n"
                  "os.replace = _no\n"
                  "sys.argv = sys.argv[1:]\n"
                  "runpy.run_path(sys.argv[0], run_name='__main__')",
                  str(SERVER)]


# Same as _REPLACE_FAILS, with a slow unlink: a reply sent before the
# staging cleanup then reaches the client while the `.part` file still exists.
_SLOW_CLEANUP = [sys.executable, "-c",
                 "import errno,os,runpy,sys,time\n"
                 "def _no(*a, **k):\n"
                 "    raise OSError(errno.EPERM, 'Operation not permitted')\n"
                 "_unlink = os.unlink\n"
                 "def _slow(p, *a, **k):\n"
                 "    time.sleep(0.5)\n"
                 "    return _unlink(p, *a, **k)\n"
                 "os.link = _no\n"
                 "os.replace = _no\n"
                 "os.unlink = _slow\n"
                 "sys.argv = sys.argv[1:]\n"
                 "runpy.run_path(sys.argv[0], run_name='__main__')",
                 str(SERVER)]


class ReviewRound2(TestCase):
    def _dest(self):
        dest = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, dest, True)
        return dest

    def test_failed_fallback_leaves_no_empty_claimed_file(self):
        dest = self._dest()
        _, port = _serve(self, "tokRepl1383", dest, ttl=30,
                         launcher=_REPLACE_FAILS)
        with self.assertRaises(urllib.error.HTTPError) as cm:
            _put(port, "tokRepl1383", "x.pdf", b"data")
        self.assertEqual(cm.exception.code, 500)
        self.assertEqual(list(dest.iterdir()), [])

    def test_renamed_header_only_on_a_real_collision(self):
        dest = self._dest()
        _, port = _serve(self, "tokHdr1383", dest, ttl=30)

        def put(name, body):
            req = urllib.request.Request(
                f"http://127.0.0.1:{port}/tokHdr1383/{name}", data=body,
                method="PUT")
            with urllib.request.urlopen(req, timeout=5) as r:
                return r.headers.get("X-Upload-Renamed")
        # A sanitised name (`#` -> `_`) is not a collision.
        self.assertIsNone(put("Fakt%C3%BAra%20%235.pdf", b"one"))
        self.assertEqual(put("Fakt%C3%BAra%20%235.pdf", b"two"), "1")
        html = urllib.request.urlopen(
            f"http://127.0.0.1:{port}/tokHdr1383/", timeout=5).read().decode()
        self.assertIn("getResponseHeader('X-Upload-Renamed')", html)

    def test_error_reply_closes_the_connection(self):
        dest = self._dest()
        outside = self._dest()
        (dest / "a.txt").symlink_to(outside / "a.txt")   # realpath leaves DEST
        _, port = _serve(self, "tokConn1383", dest, ttl=30)
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        self.addCleanup(conn.close)
        conn.request("PUT", "/tokConn1383/a.txt", body=b"x" * 64)
        r = conn.getresponse()
        r.read()
        self.assertEqual(r.status, 400)
        self.assertEqual(r.getheader("Connection"), "close")

    def test_staging_file_is_gone_before_the_error_reply(self):
        # push gate 2.12.2026: the 500 went out before `finally` removed `.part`
        dest = self._dest()
        _, port = _serve(self, "tokSlow1383", dest, ttl=30, launcher=_SLOW_CLEANUP)
        with self.assertRaises(urllib.error.HTTPError) as cm:
            _put(port, "tokSlow1383", "x.pdf", b"data")
        self.assertEqual(cm.exception.code, 500)
        self.assertEqual(list(dest.iterdir()), [])
