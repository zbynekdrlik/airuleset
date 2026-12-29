"""#1546: an account that installs another private project's library reads that
repository's releases (`gh release download -R zbynekdrlik/nstack`): the token it
gets for that repository carries `contents: read` beside the issues, never write."""
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path[:0] = [str(Path(__file__).resolve().parents[1]), str(Path(__file__).resolve().parent)]

import cli_account_bootstrap as bootstrap  # noqa: E402
import cli_account_policy as policy  # noqa: E402
import cli_account_verify_reach as reach  # noqa: E402
import cli_peer_channel as cpc  # noqa: E402
import cli_project_gh_token as tok  # noqa: E402
from test_accounts_verify_1201 import _Base  # noqa: E402

LIB = "zbynekdrlik/lib"
READS = {"contents": "read", "issues": "write", "metadata": "read"}


class TestMint(unittest.TestCase):

    def _mint(self, peers, **kw):
        minted, delivered = [], []

        def mint(installation, repo, jwt, *, permissions=None, extra=(), urlopen=None):
            minted.append((repo, permissions))
            return {"token": "t", "expires_at": "2030-01-01T00:00:00Z"}

        def deliver(remote, repo, token, expires, *, run=None, primary=True):
            delivered.append((repo, primary))
        with mock.patch.object(tok, "mint_token", mint), mock.patch.object(tok, "deliver", deliver), \
                mock.patch.object(cpc, "peer_repos", return_value=list(peers)):
            rc, records = tok.mint_peer_tokens("a", "zbynekdrlik/a", 1, "jwt", {"name": "a@dev1"}, 0, **kw)
        self.assertEqual(rc, 0)
        self.assertEqual([r for r, _ in minted], list(records))
        self.assertEqual(delivered, [(r, False) for r in records])    # never as `primary`
        return dict(minted)

    def test_a_linked_project_with_the_library_is_readable_the_others_are_not(self):
        got = self._mint(["zbynekdrlik/b", LIB], release_reads=[LIB])
        self.assertEqual(got, {"zbynekdrlik/b": tok.AIRULESET_PERMISSIONS, LIB: READS})
        self.assertNotIn("contents", tok.AIRULESET_PERMISSIONS)

    def test_no_link_is_needed(self):
        self.assertEqual(self._mint([], release_reads=[LIB]), {LIB: READS})

    def test_a_broken_link_file_does_not_take_the_library_away(self):
        minted = []
        with mock.patch.object(cpc, "peer_repos", side_effect=ValueError("bad json")), mock.patch.object(tok, "deliver"), \
                mock.patch.object(tok, "mint_token", side_effect=lambda i, repo, j, **kw: minted.append((repo, kw["permissions"])) or
                                  {"token": "t", "expires_at": "2030-01-01T00:00:00Z"}):
            rc, records = tok.mint_peer_tokens("a", "zbynekdrlik/a", 1, "jwt", {"name": "a@dev1"}, 0, release_reads=[LIB])
        self.assertEqual(rc, 1)                      # still loud
        self.assertEqual((minted, list(records)), ([(LIB, READS)], [LIB]))

    def test_without_the_row_nothing_changes(self):
        self.assertEqual(self._mint([LIB]), {LIB: tok.AIRULESET_PERMISSIONS})

    def test_the_account_mint_passes_its_row(self):
        seen = {}

        def peers(*a, **kw):
            seen.update(kw)
            return 0, {}
        ok = {"token": "t", "expires_at": "2030-01-01T00:00:00Z"}
        with mock.patch.object(tok, "build_jwt", return_value="j"), mock.patch.object(tok, "find_installation", return_value=1), \
                mock.patch.object(tok, "mint_token", return_value=ok), mock.patch.object(tok, "deliver"), \
                mock.patch.object(tok, "mint_issues_token", return_value=(0, {"ok": True})), \
                mock.patch.object(tok, "mint_peer_tokens", peers), mock.patch.object(tok, "_write_state"):
            self.assertEqual(tok.mint_account("vstack", now=0), 0)
        self.assertEqual(list(seen["release_reads"]), ["zbynekdrlik/nstack"])


class TestDeclaration(unittest.TestCase):

    def test_who_installs_the_library(self):
        rows = {a: s["release_reads"] for a, s in bootstrap.SERVICE_ACCOUNTS.items() if s.get("release_reads")}
        users = ("vstack", "mediabox", "shading", "vswitcher", "songplayer", "wall-songs",
                 "wall-bridge", "streamer")     # #1546, #1554, #1555, #1565, #1622
        self.assertEqual(rows, {a: ["zbynekdrlik/nstack"] for a in users})
        self.assertEqual(bootstrap.validate_all(), {})

    def test_only_repositories_of_the_same_owner_and_never_airuleset_or_itself(self):
        spec = {"repo": "zbynekdrlik/a", "github_app": True}
        self.assertEqual(policy.validate_release_reads(dict(spec, release_reads=[LIB])), [])
        for bad in ("zbynekdrlik/lib", ["lib"], ["other/lib"], ["zbynekdrlik/a"], ["zbynekdrlik/airuleset"],
                    ["zbynekdrlik/Airuleset"], ["zbynekdrlik/Lib"], ["Zbynekdrlik/lib"],   # gh-app-shim looks for lower case
                    [LIB, LIB], [None]):
            self.assertTrue(policy.validate_release_reads(dict(spec, release_reads=bad)), bad)

    def test_it_never_doubles_a_repository_the_account_writes(self):
        spec = {"repo": "zbynekdrlik/a", "github_app": True, "extra_repos": [LIB], "release_reads": [LIB]}
        self.assertTrue(policy.validate_release_reads(spec))

    def test_it_needs_the_app(self):
        self.assertTrue(policy.validate_release_reads({"repo": "zbynekdrlik/a", "release_reads": [LIB]}))

    def test_the_table_check_runs_it(self):
        spec = dict(bootstrap.SERVICE_ACCOUNTS["vstack"], release_reads=["other/lib"])
        self.assertIn("release_reads", "; ".join(bootstrap.validate_account("vstack", spec)))


class TestGoLive(unittest.TestCase):
    """`accounts verify` proves the reading as the account, also with no linked project."""

    def _check(self, linked, rows, reads):
        with mock.patch.object(reach, "linked_repos", return_value=linked):
            return reach.check_peer_issues("a", {"peerissues": rows}, reads)

    def test_a_library_it_cannot_read_fails(self):
        for rows in ({}, {"reads": [LIB + " no"]}):
            ok, why = self._check([], rows, [LIB])
            self.assertFalse(ok)
            self.assertIn("releases of " + LIB, why)
        ok, why = self._check(["zbynekdrlik/b"], {"status": ["zbynekdrlik/b 422"], "reads": [LIB + " no"]}, [LIB])
        self.assertFalse(ok)

    def test_a_library_it_reads_passes_and_is_named(self):
        ok, why = self._check([], {"reads": [LIB + " yes"]}, [LIB])
        self.assertTrue(ok)
        self.assertIn(LIB, why)

    def test_a_failed_ticket_probe_is_not_hidden_by_the_library(self):
        self.assertFalse(self._check(["zbynekdrlik/b"], {"status": ["zbynekdrlik/b 404"], "reads": [LIB + " yes"]}, [LIB])[0])

    def test_the_probe_asks_for_the_releases(self):
        text = reach.render_probe([], "devel/a", [LIB])
        with tempfile.TemporaryDirectory() as d:
            gh = Path(d, "gh")
            gh.write_text('#!/bin/bash\n[ "$1 $2" = "api repos/zbynekdrlik/lib/releases?per_page=1" ]\n')
            gh.chmod(0o755)
            env = {"HOME": d, "PATH": d + ":/usr/bin:/bin"}
            out = subprocess.run(["bash", "-c", text], env=env, capture_output=True, text=True).stdout
            self.assertIn("reads=%s yes\n" % LIB, out)
            gh.write_text("#!/bin/bash\nexit 1\n")
            out = subprocess.run(["bash", "-c", text], env=env, capture_output=True, text=True).stdout
            self.assertIn("reads=%s no \n" % LIB, out)

    def test_the_reason_of_a_failure_is_named(self):
        self.assertIn("HTTP 403", self._check([], {"reads": [LIB + " no 403"]}, [LIB])[1])
        self.assertIn("no answer", self._check([], {"reads": [LIB + " no"]}, [LIB])[1])


class TestThroughTheWholeGate(_Base):
    """A row that ``verify_account`` does not hand on proves nothing."""

    def _verify(self):
        spec = dict(bootstrap.SERVICE_ACCOUNTS["fohmixer"], release_reads=[LIB])
        with mock.patch.dict(bootstrap.SERVICE_ACCOUNTS, {"fohmixer": spec}):
            return self.verify()

    def test_a_library_the_account_reads(self):
        self.assertEqual(self._verify(), 0, self.err)
        self.assertIn("reads the releases of " + LIB, self.line("peer-issues"))

    def test_a_library_it_cannot_read_fails_the_account(self):
        self.w.knobs["RELEASES_HTTP"] = "404"
        self.assertEqual(self._verify(), 1)
        self.assertIn("FAIL", self.line("peer-issues"))
        self.assertIn("HTTP 404", self.line("peer-issues"))


if __name__ == "__main__":
    unittest.main()
