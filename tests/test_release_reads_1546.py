"""#1546: an account that installs another private project's library reads that
repository's releases (`gh release download -R zbynekdrlik/nstack`): the token it
gets for that repository carries `contents: read` beside the issues, never write."""
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import cli_account_bootstrap as bootstrap  # noqa: E402
import cli_account_policy as policy  # noqa: E402
import cli_peer_channel as cpc  # noqa: E402
import cli_project_gh_token as tok  # noqa: E402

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
        self.assertEqual(rows, {"vstack": ["zbynekdrlik/nstack"], "camera-box": ["zbynekdrlik/nstack"]})
        self.assertEqual(bootstrap.validate_all(), {})

    def test_only_repositories_of_the_same_owner_and_never_airuleset_or_itself(self):
        spec = {"repo": "zbynekdrlik/a", "github_app": True}
        self.assertEqual(policy.validate_release_reads(dict(spec, release_reads=[LIB])), [])
        for bad in ("zbynekdrlik/lib", ["lib"], ["other/lib"], ["zbynekdrlik/a"], ["zbynekdrlik/airuleset"],
                    [LIB, "zbynekdrlik/LIB"], [None]):
            self.assertTrue(policy.validate_release_reads(dict(spec, release_reads=bad)), bad)

    def test_it_never_doubles_a_repository_the_account_writes(self):
        spec = {"repo": "zbynekdrlik/a", "github_app": True, "extra_repos": [LIB], "release_reads": [LIB]}
        self.assertTrue(policy.validate_release_reads(spec))

    def test_the_table_check_runs_it(self):
        spec = dict(bootstrap.SERVICE_ACCOUNTS["vstack"], release_reads=["other/lib"])
        self.assertIn("release_reads", "; ".join(bootstrap.validate_account("vstack", spec)))


if __name__ == "__main__":
    unittest.main()
