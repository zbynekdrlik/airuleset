"""#1383 review round: the no-overwrite upload keeps working where hard links
do not exist, and the page tells the owner the name a file was saved under.

The base behaviour (second same-name upload lands as `<stem> (2)<ext>`) is
locked in tests/test_upload_url.py::TestUploadCli.
"""
import shutil
import sys
import tempfile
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
