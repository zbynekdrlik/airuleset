"""#1593: a project's own server gets the repo-scoped token like a project account, and
#1187: a renamed repository's token answers to its former name too."""
import io
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path[:0] = [str(Path(__file__).resolve().parents[1])]

import cli_account_bootstrap as bootstrap  # noqa: E402
import cli_account_policy as policy  # noqa: E402
import cli_accounts  # noqa: E402
import cli_fleet  # noqa: E402
import cli_peer_channel as cpc  # noqa: E402
import cli_project_gh_token as tok  # noqa: E402
import cli_project_gh_token_retry as retry  # noqa: E402
import cli_project_gh_token_servers as servers  # noqa: E402

OK = {"token": "ghs_" + "a" * 30, "expires_at": "2030-01-01T00:00:00Z"}


def _quiet(fn, *a, **kw):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        rc = fn(*a, **kw)
    return rc, out.getvalue(), err.getvalue()


class TestServers(unittest.TestCase):

    def _mint(self, name):
        minted, delivered = [], []

        def mint(installation, repo, jwt, *, permissions=None, extra=(), urlopen=None):
            minted.append((repo, tuple(extra), permissions))
            return OK

        def deliver(remote, repo, token, expires, *, run=None, primary=True):
            delivered.append((remote["name"], repo, primary))
        with tempfile.TemporaryDirectory() as d, mock.patch.object(tok, "build_jwt", return_value="j"), \
                mock.patch.object(tok, "find_installation", return_value=1), \
                mock.patch.object(tok, "mint_token", mint), mock.patch.object(tok, "deliver", deliver):
            rc, out, err = _quiet(tok.mint_account, name, now=0, state_dir=d)
            state = tok.read_state(name, d)
        self.assertEqual(rc, 0, err)
        return minted, delivered, state

    def test_a_server_gets_the_token_of_its_repositories_and_the_airuleset_issues(self):
        minted, delivered, state = self._mint("admin@forestshop-dev")
        self.assertEqual(minted, [
            ("zbynekdrlik/forestshop-app", ("zbynekdrlik/parovanie-produktov",), tok.PROJECT_PERMISSIONS),
            (tok.AIRULESET_REPO, (), tok.AIRULESET_PERMISSIONS)])
        self.assertEqual(delivered, [("admin@forestshop-dev", "zbynekdrlik/forestshop-app", True),
                                     ("admin@forestshop-dev", tok.AIRULESET_REPO, False)])
        self.assertTrue(state["ok"])
        self.assertEqual(self._mint("spinbike-vps")[1][0], ("spinbike-vps", "zbynekdrlik/spinbike", True))

    def test_the_timer_the_retry_and_the_status_know_them(self):
        seen = []
        with mock.patch.object(tok, "mint_account", side_effect=lambda a, **kw: seen.append(a) or 0), \
                mock.patch("cli_project_ci_sync.run_after_mint", return_value=0):
            _quiet(tok.cmd_project_gh_token, SimpleNamespace(action="mint", all=True, account=None))
        due = []
        with tempfile.TemporaryDirectory() as d:
            _quiet(retry.run, now=0, directory=d, mint=lambda a, **kw: due.append(a) or 0)
        with tempfile.TemporaryDirectory() as d, mock.patch.object(tok, "state_dir", return_value=Path(d)):
            _rc, out, _err = _quiet(cli_accounts.cmd_accounts, SimpleNamespace(action="status"))
        for name in servers.SERVERS:
            self.assertIn(name, seen)
            self.assertIn(name, due)
            self.assertIn("  %s " % name, out)
        self.assertEqual(out.count("gh-token: never minted"), len(tok.minted_names()))

    def test_a_paused_server_is_not_contacted(self):
        row = dict(servers.target("spinbike-vps"), paused=True)
        with mock.patch.object(cli_fleet, "REMOTE_HOSTS", [row]):
            with self.assertRaises(tok.MintError):
                tok.account_target("spinbike-vps")
            with tempfile.TemporaryDirectory() as d:
                self.assertNotIn("spinbike-vps", retry.due_accounts(["spinbike-vps"], now=0, directory=d))
            seen = []
            with mock.patch.object(tok, "mint_account", side_effect=lambda a, **kw: seen.append(a) or 0), \
                    mock.patch.object(tok, "github_app_accounts", return_value=[]), \
                    mock.patch("cli_project_ci_sync.run_after_mint", return_value=0):
                _quiet(tok.cmd_project_gh_token, SimpleNamespace(action="mint", all=True, account=None))
            self.assertNotIn("spinbike-vps", seen)

    def test_every_row_is_a_fleet_entry_and_no_project_account(self):
        fleet = {h["name"] for h in cli_fleet.REMOTE_HOSTS}
        taken = {str(s.get("repo")).lower() for s in bootstrap.SERVICE_ACCOUNTS.values()}
        for name, row in servers.SERVERS.items():
            self.assertIn(name, fleet)
            self.assertNotIn(name, bootstrap.SERVICE_ACCOUNTS)
            self.assertNotIn(row["repo"], taken)
        self.assertNotIn("simap1@subdev", servers.SERVERS)

    def test_a_name_that_is_neither_is_still_refused(self):
        self.assertEqual(_quiet(tok.mint_account, "dev1", now=0)[0], 1)

    def test_verify_wants_the_servers_repositories(self):
        probe = "GH=/home/admin/.local/bin/gh\n"
        with mock.patch.object(tok, "_probe_sections", return_value=("/home/admin/.local/bin/gh", {
                "primary": (["zbynekdrlik/forestshop-app", "zbynekdrlik/parovanie-produktov"], "0")})), \
                mock.patch.object(tok, "airuleset_write_verdict", return_value=(True, "write proven")):
            run = lambda *a, **kw: SimpleNamespace(returncode=0, stdout=probe, stderr="")  # noqa: E731
            rc, out, err = _quiet(tok.verify_account, "admin@forestshop-dev", run=run)
        self.assertEqual(rc, 0, err)
        self.assertIn("exactly zbynekdrlik/forestshop-app, zbynekdrlik/parovanie-produktov", out)


class TestFormerName(unittest.TestCase):

    def _deliver(self, home, repo, expires, former=()):
        cmd = tok.render_delivery_command(repo, expires, primary=False, former=former)
        subprocess.run(["bash", "-c", cmd], input=OK["token"] + "\n", text=True, check=True,
                       env={"HOME": home, "PATH": os.environ["PATH"]}, stdout=subprocess.DEVNULL)

    def _shim_token(self, home, *args):
        shim, real = Path(home, "shim"), Path(home, ".local", "bin", "gh-upstream")
        shim.write_text(tok.render_gh_app_shim())
        real.parent.mkdir(parents=True, exist_ok=True)
        real.write_bytes(b"\x7fELF")       # never run: the shim is asked for its choice only
        real.chmod(0o755)
        text = shim.read_text().replace('exec "$_real" "$@"', 'printf "%s\\n" "$_tok"')
        return subprocess.run(["bash", "-c", text, "gh", *args], text=True, capture_output=True,
                              env={"HOME": home, "PATH": "/usr/bin:/bin"}).stdout.strip()

    def test_the_old_name_answers_with_the_new_token_also_over_an_expired_file(self):
        with tempfile.TemporaryDirectory() as home:
            d = Path(home, ".config", "gh-app-tokens")
            self._deliver(home, "zbynekdrlik/camera-box", "2020-01-01T00:00:00Z")      # before the rename
            self.assertEqual(self._shim_token(home, "issue", "comment", "1", "-R", "zbynekdrlik/camera-box"), "primary")
            for _ in range(2):      # every 30 minutes again
                self._deliver(home, "zbynekdrlik/mediabox", "2030-01-01T00:00:00Z", ["zbynekdrlik/camera-box"])
            self.assertEqual((d / "zbynekdrlik__camera-box").resolve(), (d / "zbynekdrlik__mediabox").resolve())
            self.assertEqual((d / "zbynekdrlik__camera-box").read_text().strip(), OK["token"])
            self.assertFalse((d / "zbynekdrlik__camera-box.expires").exists())
            self.assertEqual(self._shim_token(home, "issue", "comment", "1", "-R", "zbynekdrlik/camera-box"),
                             "zbynekdrlik__camera-box")
            self.assertEqual(sorted(p.name for p in d.iterdir() if ".tmp." in p.name), [])
            # the declaration goes: so does the link, which would never expire; `primary` stays
            (d / "primary").symlink_to(d / "zbynekdrlik__mediabox")
            self._deliver(home, "zbynekdrlik/mediabox", "2030-01-01T00:00:00Z")
            self.assertEqual(sorted(p.name for p in d.iterdir() if p.is_symlink()), ["primary"])

    def test_a_linked_project_gets_the_declared_former_names(self):
        sent = []

        def send(hosts, value, command, noun, run, **kw):
            sent.append("zbynekdrlik__camera-box" in command)
            return []
        with mock.patch.object(tok, "mint_token", return_value=OK), \
                mock.patch("cli_remote._deliver_secret_to_hosts", send), \
                mock.patch.object(cpc, "peer_repos", return_value=["zbynekdrlik/mediabox", "zbynekdrlik/obs"]):
            (rc, records), _out, _err = _quiet(tok.mint_peer_tokens, "a", "zbynekdrlik/a", 1, "jwt", {"name": "a@dev1"}, 0)
        self.assertEqual((rc, list(records)), (0, ["zbynekdrlik/mediabox", "zbynekdrlik/obs"]))
        self.assertEqual(sent, [True, False])

    def test_the_declaration(self):
        self.assertEqual(bootstrap.validate_all(), {})
        spec = {"repo": "zbynekdrlik/a", "github_app": True}
        self.assertEqual(policy.validate_former_repos(dict(spec, former_repos=["zbynekdrlik/old"])), [])
        for bad in (["zbynekdrlik/a"], ["zbynekdrlik/airuleset"], ["other/old"], ["zbynekdrlik/Old"], "zbynekdrlik/old",
                    ["zbynekdrlik/old", "zbynekdrlik/old"]):
            self.assertTrue(policy.validate_former_repos(dict(spec, former_repos=bad)), bad)
        # a name in use again would send its tokens to the wrong repository
        for used in ("obs", "network", "spinbike", "presenter", "nstack"):    # an account's, an extra, a server's, a project's
            row = dict(bootstrap.SERVICE_ACCOUNTS["mediabox"], former_repos=["zbynekdrlik/" + used])
            self.assertIn("former_repos", "; ".join(bootstrap.validate_account("mediabox", row)), used)
        twice = {a: dict(bootstrap.SERVICE_ACCOUNTS[a], former_repos=["zbynekdrlik/camera-box"]) for a in ("mediabox", "obs")}
        with mock.patch.dict(bootstrap.SERVICE_ACCOUNTS, twice):
            self.assertIn("former_repos", "; ".join(bootstrap.validate_account("obs", twice["obs"])))


if __name__ == "__main__":
    unittest.main()
