"""#1299 — `airuleset.py fetch <share-url> [<dest>]`: a box-to-box download of
another session's `share` URL with the fleet Access service token.

Hermetic: the HTTP layer is an injected fake (no network), the token file and
the uploads dir live in a temp HOME-like dir.
"""
import argparse
import io
import json
import os
import stat
import tempfile
import unittest
import urllib.error
from email.message import Message
from pathlib import Path
from unittest import mock

import cli_fetch as cf

URL = "https://drop-subdev-david3.newlevel.media/s/Tok3n_abc/report%20v2.zip"
CID = "fake-client-id.access"
CSEC = "fake-client-value-xyz"


class FakeResp:
    def __init__(self, body, length=True):
        self._buf = io.BytesIO(body)
        self.status = 200
        self.headers = Message()
        if length is True:
            self.headers["Content-Length"] = str(len(body))
        elif length is not None:
            self.headers["Content-Length"] = str(length)

    def read(self, n=-1):
        return self._buf.read(n)

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _http_error(code):
    return urllib.error.HTTPError(URL, code, "x", Message(), io.BytesIO(b""))


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(__import__("shutil").rmtree, self.tmp, True)
        self.creds = self.tmp / "cf-fleet-fetch"
        self.creds.write_text(json.dumps({"client_id": CID, "client_secret": CSEC}))
        os.chmod(self.creds, 0o600)
        self.uploads = self.tmp / "uploads"
        self.requests = []

    def opener(self, resp=None, exc=None):
        def urlopen(req, timeout=None):
            self.requests.append(req)
            if exc is not None:
                raise exc
            return resp
        return urlopen

    def fetch(self, url=URL, dest=None, **kw):
        return cf.fetch(url, dest, creds_path=self.creds,
                        uploads_dir=self.uploads, **kw)


class TestUrlGuard(Base):
    def test_only_drop_share_urls(self):
        for bad in ("http://drop-x.newlevel.media/s/t/f",
                    "https://drop-x.newlevel.media/t/f",          # upload path
                    "https://drop-x.newlevel.media/s/t/",          # no name
                    "https://evil.example/s/t/f",
                    "https://drop-x.newlevel.media.evil.example/s/t/f",
                    "https://drop-x.newlevel.media:8443/s/t/f",
                    "https://u:p@drop-x.newlevel.media/s/t/f",
                    "https://drop-x.newlevel.media/s/t/f?a=1",
                    "https://drop-x.newlevel.media/s/t/..",
                    "https://drop-x.newlevel.media/s/t/a%2Fb"):
            with self.assertRaises(cf.FetchError, msg=bad):
                cf.validate_share_url(bad)
        self.assertEqual(cf.validate_share_url(URL), "report v2.zip")

    def test_refused_url_never_reads_token_or_calls_network(self):
        os.chmod(self.creds, 0)
        with self.assertRaises(cf.FetchError):
            self.fetch("https://evil.example/s/t/f", urlopen=self.opener())
        self.assertEqual(self.requests, [])


class TestDownload(Base):
    def test_streams_to_uploads_0600_with_access_headers(self):
        out = self.fetch(urlopen=self.opener(FakeResp(b"payload-bytes")))
        self.assertEqual(out, self.uploads / "report v2.zip")
        self.assertEqual(out.read_bytes(), b"payload-bytes")
        self.assertEqual(stat.S_IMODE(out.stat().st_mode), 0o600)
        req = self.requests[0]
        self.assertEqual(req.get_header("Cf-access-client-id"), CID)
        self.assertEqual(req.get_header("Cf-access-client-secret"), CSEC)
        self.assertEqual(req.full_url, URL)

    def test_explicit_dest_dir_and_file(self):
        d = self.tmp / "d"
        d.mkdir()
        out = self.fetch(dest=str(d), urlopen=self.opener(FakeResp(b"a")))
        self.assertEqual(out, d / "report v2.zip")
        f = self.tmp / "named.bin"
        out = self.fetch(dest=str(f), urlopen=self.opener(FakeResp(b"b")))
        self.assertEqual(out, f)

    def test_refuses_to_overwrite(self):
        self.uploads.mkdir()
        existing = self.uploads / "report v2.zip"
        existing.write_bytes(b"keep")
        with self.assertRaises(cf.FetchError) as cm:
            self.fetch(urlopen=self.opener(FakeResp(b"new")))
        self.assertIn("exists", str(cm.exception))
        self.assertEqual(existing.read_bytes(), b"keep")
        self.assertEqual(self.requests, [])

    def test_size_mismatch_removes_partial_file(self):
        with self.assertRaises(cf.FetchError) as cm:
            self.fetch(urlopen=self.opener(FakeResp(b"short", length=999)))
        self.assertIn("size", str(cm.exception))
        self.assertFalse((self.uploads / "report v2.zip").exists())

    def test_http_errors_are_explained(self):
        for code, word in ((403, "token"), (302, "service-token policy"),
                           (404, "expired")):
            with self.assertRaises(cf.FetchError) as cm:
                self.fetch(urlopen=self.opener(exc=_http_error(code)))
            self.assertIn(word, str(cm.exception))
            self.assertFalse((self.uploads / "report v2.zip").exists())

    def test_redirect_is_never_followed_by_default_opener(self):
        handler_names = [type(h).__name__ for h in cf._default_opener().handlers]
        self.assertIn("_NoRedirect", handler_names)


class TestCredentials(Base):
    def test_missing_or_malformed_file_is_a_clear_error(self):
        self.creds.unlink()
        with self.assertRaises(cf.FetchError) as cm:
            self.fetch(urlopen=self.opener(FakeResp(b"")))
        self.assertIn("cf-fleet-fetch", str(cm.exception))
        self.creds.write_text("{not json")
        with self.assertRaises(cf.FetchError):
            self.fetch(urlopen=self.opener(FakeResp(b"")))
        self.creds.write_text(json.dumps({"client_id": CID}))
        with self.assertRaises(cf.FetchError):
            self.fetch(urlopen=self.opener(FakeResp(b"")))

    def test_secret_is_never_printed(self):
        out, err = io.StringIO(), io.StringIO()
        args = argparse.Namespace(url=URL, dest=None)
        with mock.patch.object(cf, "FETCH_CREDS_PATH", self.creds), \
                mock.patch.object(cf, "UPLOADS_DIR", self.uploads), \
                mock.patch.object(cf, "_default_urlopen",
                                  lambda: self.opener(exc=_http_error(403))), \
                mock.patch("sys.stdout", out), mock.patch("sys.stderr", err):
            rc = cf.cmd_fetch(args)
        self.assertEqual(rc, 1)
        self.assertNotIn(CSEC, out.getvalue() + err.getvalue())
        self.assertIn("403", err.getvalue())


class TestCliWiring(unittest.TestCase):
    def test_registered_as_airuleset_subcommand(self):
        import airuleset
        self.assertIs(airuleset.SUBCOMMANDS["fetch"], cf.cmd_fetch)
        p = argparse.ArgumentParser()
        cf.register_parser(p.add_subparsers(dest="command"))
        a = p.parse_args(["fetch", URL, "/tmp/x"])
        self.assertEqual((a.url, a.dest), (URL, "/tmp/x"))
        self.assertIsNone(p.parse_args(["fetch", URL]).dest)


class TestDoctrinePointer(unittest.TestCase):
    def test_owner_is_never_the_courier(self):
        root = Path(__file__).resolve().parent.parent
        text = (root / "modules/core/receive-files-via-upload-url.md").read_text()
        line = next((ln for ln in text.splitlines() if "#1299" in ln), "")
        self.assertIn("airuleset.py fetch", line)
        self.assertIn("share", line)
        self.assertIn("never", line.lower())


if __name__ == "__main__":
    unittest.main()


class TestReviewRound1(Base):
    """Main-session review of #1299 (5.12.)."""

    def test_the_token_segment_is_a_plain_token(self):
        for bad in ("https://drop-dev1.newlevel.media/s/../x.zip",
                    "https://drop-dev1.newlevel.media/s/a%2F..%2Fb/x.zip",
                    "https://drop-dev1.newlevel.media/s/a.b/x.zip"):
            with self.assertRaises(cf.FetchError, msg=bad):
                cf.validate_share_url(bad)

    def test_a_download_without_length_is_capped(self):
        with mock.patch.object(cf, "MAX_BYTES", 10):
            with self.assertRaises(cf.FetchError):
                self.fetch(urlopen=self.opener(FakeResp(b"x" * 50, length=None)))
        self.assertFalse((self.uploads / "report v2.zip").exists())

    def test_an_os_error_is_a_fetch_error(self):
        with self.assertRaises(cf.FetchError):
            self.fetch(dest=str(self.tmp / "missing-dir" / "x"),
                       urlopen=self.opener(FakeResp(b"abc")))

    def test_a_loose_token_file_is_refused(self):
        os.chmod(self.creds, 0o644)
        with self.assertRaises(cf.FetchError):
            cf.load_fetch_credentials(self.creds)
